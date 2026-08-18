"""Credential lifecycle: refresh tokens, revocation-by-version, the strength
rule, rotation policy, and the self-service reset flow.

The claims under test:
  * a refresh token is good for exactly one thing — it cannot pose as a bearer
    credential, and an access token cannot pose as it;
  * changing a password ends EVERY session the old password guarded, access
    and refresh alike, immediately — token_version is the lever, and there is
    no blacklist to operate;
  * the reset endpoint discloses nothing: unknown user, disabled account and
    missing e-mail all look identical from outside;
  * a reset link is single-use, expiring, and dies when a newer one is minted.
"""

import datetime

import pytest
from fastapi.testclient import TestClient

from ontology_engine import auth, notify
from ontology_engine.runtime.app import app

client = TestClient(app)

STRONG = "orbit-battery-staple-9"
STRONGER = "correct-horse-magnet-7"


@pytest.fixture
def mailbox():
    """Capture outbound mail; restore the real transport after."""
    box = notify.Collector()
    notify.set_transport(box)
    yield box
    notify.set_transport(None)


def _login(username, password):
    return client.post("/auth/token", json={"username": username, "password": password})


# ── the strength rule ────────────────────────────────────────────────────────
def test_weak_passwords_are_refused_with_actionable_reasons(conn):
    with pytest.raises(auth.WeakPassword, match="12 characters"):
        auth.set_password(conn, "alice", "short")
    with pytest.raises(auth.WeakPassword, match="username"):
        auth.set_password(conn, "alice", "xx-Alice-password-xx")
    with pytest.raises(auth.WeakPassword, match="repetition"):
        auth.set_password(conn, "alice", "aaaaabbbbbaaaaabbbbb")
    # and nothing was stored by the refused attempts
    row = conn.execute("SELECT password_hash FROM app_user WHERE username='alice'").fetchone()
    assert row is None or row["password_hash"] is None


# ── refresh tokens ───────────────────────────────────────────────────────────
def test_login_issues_a_refresh_token_that_refreshes(conn, passwords):
    body = _login("alice", passwords["alice"]).json()["data"]
    assert body["refresh_token"]

    refreshed = client.post("/auth/refresh",
                            json={"refresh_token": body["refresh_token"]})
    assert refreshed.status_code == 200
    access = refreshed.json()["data"]["access_token"]
    me = client.get("/auth/me", headers={"Authorization": f"Bearer {access}"})
    assert me.json()["data"]["username"] == "alice"


def test_a_token_cannot_choose_what_kind_of_token_it_is(conn, passwords):
    """typ is pinned like the algorithm, and for the same reason."""
    body = _login("alice", passwords["alice"]).json()["data"]

    # refresh token presented as a bearer credential: refused
    r = client.get("/auth/me",
                   headers={"Authorization": f"Bearer {body['refresh_token']}"})
    assert r.status_code == 401

    # access token presented at the refresh exchange: refused
    r = client.post("/auth/refresh", json={"refresh_token": body["access_token"]})
    assert r.status_code == 401


def test_refresh_carries_current_authority_not_a_snapshot(conn, passwords):
    """Roles are re-read at refresh: a revocation between login and refresh is
    already in force on the refreshed token."""
    conn.execute("INSERT INTO user_role (username, role) VALUES ('alice', %s)",
                 (auth.PII_ROLE,))
    body = _login("alice", passwords["alice"]).json()["data"]
    assert body["db_role"] == auth.PII_DB_ROLE

    conn.execute("DELETE FROM user_role WHERE username='alice' AND role=%s",
                 (auth.PII_ROLE,))
    refreshed = client.post("/auth/refresh",
                            json={"refresh_token": body["refresh_token"]})
    assert refreshed.json()["data"]["db_role"] == auth.GENERAL_DB_ROLE


def test_a_disabled_account_cannot_refresh(conn, passwords):
    body = _login("alice", passwords["alice"]).json()["data"]
    conn.execute("UPDATE app_user SET disabled = true WHERE username='alice'")
    r = client.post("/auth/refresh", json={"refresh_token": body["refresh_token"]})
    assert r.status_code == 401


# ── revocation by version ────────────────────────────────────────────────────
def test_a_password_change_ends_every_outstanding_session(conn, passwords):
    """The strong claim: both the access token AND the refresh token minted
    before the change are dead immediately after it — no expiry wait, no
    blacklist."""
    body = _login("alice", passwords["alice"]).json()["data"]
    old_access, old_refresh = body["access_token"], body["refresh_token"]

    auth.set_password(conn, "alice", STRONGER)

    r = client.get("/auth/me", headers={"Authorization": f"Bearer {old_access}"})
    assert r.status_code == 401, "old ACCESS token must die with the password"
    r = client.post("/auth/refresh", json={"refresh_token": old_refresh})
    assert r.status_code == 401, "old REFRESH token must die with the password"

    # and the new credential works
    assert _login("alice", STRONGER).status_code == 200


# ── rotation policy ──────────────────────────────────────────────────────────
def test_an_expired_password_refuses_login_and_names_the_way_back(
        conn, passwords, monkeypatch):
    monkeypatch.setattr(auth, "PASSWORD_MAX_AGE_DAYS", 30)
    conn.execute("UPDATE app_user SET password_changed_at = now() - interval '31 days' "
                 "WHERE username='alice'")
    r = _login("alice", passwords["alice"])
    assert r.status_code == 403
    assert "reset" in r.json()["detail"]

    # a WRONG password on the same expired account stays an ordinary 401 —
    # expiry is disclosed only to someone who proved they know the secret
    r = _login("alice", "not-the-password-at-all")
    assert r.status_code == 401


# ── the reset flow ───────────────────────────────────────────────────────────
def _request_reset(username):
    return client.post("/auth/password-reset/request", json={"username": username})


def _confirm(username, token, new_password):
    return client.post("/auth/password-reset/confirm",
                       json={"username": username, "token": token,
                             "new_password": new_password})


def test_the_reset_endpoint_is_not_an_account_oracle(conn, passwords, mailbox):
    """Unknown user, disabled user, and user without e-mail must be
    indistinguishable from outside: same status, same body, no mail."""
    conn.execute("UPDATE app_user SET disabled = true WHERE username='carol'")
    responses = [_request_reset(u) for u in ("nobody-here", "carol", "alice")]
    assert {r.status_code for r in responses} == {202}
    assert len({r.text for r in responses}) == 1
    assert mailbox.sent == []   # alice has no e-mail on file either


def test_reset_round_trip_and_the_link_is_single_use(conn, passwords, mailbox):
    conn.execute("UPDATE app_user SET email='alice@example.org' WHERE username='alice'")
    old = _login("alice", passwords["alice"]).json()["data"]

    assert _request_reset("alice").status_code == 202
    assert len(mailbox.sent) == 1 and mailbox.sent[0].to == "alice@example.org"
    token = next(line.strip() for line in mailbox.sent[0].body.splitlines()
                 if line.strip() and " " not in line.strip())

    assert _confirm("alice", token, STRONG).status_code == 204
    assert _login("alice", STRONG).status_code == 200
    assert _login("alice", passwords["alice"]).status_code == 401

    # the change revoked every pre-reset session
    r = client.get("/auth/me",
                   headers={"Authorization": f"Bearer {old['access_token']}"})
    assert r.status_code == 401

    # spent: the same link buys nothing a second time
    assert _confirm("alice", token, STRONGER).status_code == 403


def test_a_new_request_kills_the_previous_link(conn, passwords, mailbox):
    conn.execute("UPDATE app_user SET email='a@example.org' WHERE username='alice'")
    _request_reset("alice")
    first = mailbox.sent[0].body
    _request_reset("alice")
    token_first = next(l.strip() for l in first.splitlines()
                       if l.strip() and " " not in l.strip())
    assert _confirm("alice", token_first, STRONG).status_code == 403


def test_an_expired_link_is_refused(conn, passwords, mailbox):
    conn.execute("UPDATE app_user SET email='a@example.org' WHERE username='alice'")
    _request_reset("alice")
    token = next(l.strip() for l in mailbox.sent[0].body.splitlines()
                 if l.strip() and " " not in l.strip())
    conn.execute("UPDATE app_user SET reset_expires_at = now() - interval '1 minute' "
                 "WHERE username='alice'")
    assert _confirm("alice", token, STRONG).status_code == 403


def test_a_valid_link_still_enforces_the_strength_rule(conn, passwords, mailbox):
    """WeakPassword is the ONE distinct reset outcome — only a holder of a
    valid link can reach it, so the actionable message is safe. The link
    survives the refusal: a typo must not burn the reset."""
    conn.execute("UPDATE app_user SET email='a@example.org' WHERE username='alice'")
    _request_reset("alice")
    token = next(l.strip() for l in mailbox.sent[0].body.splitlines()
                 if l.strip() and " " not in l.strip())

    r = _confirm("alice", token, "short")
    assert r.status_code == 400 and "12 characters" in r.json()["detail"]
    assert _confirm("alice", token, STRONG).status_code == 204


def test_a_mail_outage_does_not_become_an_account_oracle(conn, passwords):
    """SMTP down must not split the reset endpoint's responses: a raising
    transport still answers 202 for a real account with an e-mail, identical
    to the unknown-account answer."""
    class Exploding:
        def send(self, message):
            raise OSError("smtp is down")
    notify.set_transport(Exploding())
    try:
        conn.execute("UPDATE app_user SET email='a@example.org' WHERE username='alice'")
        real = _request_reset("alice")
        ghost = _request_reset("nobody-here")
        assert real.status_code == ghost.status_code == 202
        assert real.text == ghost.text
    finally:
        notify.set_transport(None)
