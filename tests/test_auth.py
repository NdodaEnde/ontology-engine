"""Adversarial tests for authentication.

This slice closed a specific hole: the surface used to take the caller's word for
who they were. `X-Role: app_pii` was a request header, so every control behind it
— RLS, PII masking, approver roles, separation of duties — was sound and
trivially bypassable by lying.

So the tests that matter here are the ones that try to lie.
"""

import datetime
import time

import jwt
import pytest
from fastapi.testclient import TestClient

from ontology_engine import auth
from ontology_engine.generator import apply_plan, build_plan
from ontology_engine.runtime.app import app

client = TestClient(app)


def _login(username, password):
    return client.post("/auth/token", json={"username": username, "password": password})


def _patient_with_pii(conn):
    ot = conn.execute(
        "INSERT INTO object_type (api_name, backing_table) VALUES ('patient','patient') RETURNING id"
    ).fetchone()["id"]
    for name, pii in (("mrn", False), ("full_name", True)):
        conn.execute("INSERT INTO property (object_type_id, api_name, data_type, pii_flag) "
                     "VALUES (%s,%s,'text',%s)", (ot, name, pii))
    apply_plan(conn, build_plan(conn))
    conn.execute("INSERT INTO patient (mrn, full_name) VALUES ('M1','Jane')")


# ── passwords ────────────────────────────────────────────────────────────────
def test_password_hashing_is_salted_and_verifiable():
    a, b = auth.hash_password("correct horse"), auth.hash_password("correct horse")
    assert a != b, "same password must not produce the same hash — salt is missing"
    assert a.startswith("scrypt$")
    assert auth.verify_password("correct horse", a)
    assert not auth.verify_password("Correct Horse", a)
    assert not auth.verify_password("", a)


def test_corrupt_stored_hash_denies_rather_than_crashes():
    """A mangled row must fail closed. Raising here would take the login path
    down; returning True would be catastrophic."""
    for junk in ("", "not-a-hash", "scrypt$bad", "bcrypt$1$2$3$4$5", "scrypt$x$y$z$q$r"):
        assert auth.verify_password("anything", junk) is False


def test_login_succeeds_and_returns_a_usable_token(conn, passwords):
    r = _login("alice", passwords["alice"])
    assert r.status_code == 200
    body = r.json()["data"]
    assert body["token_type"] == "bearer" and body["username"] == "alice"

    me = client.get("/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"})
    assert me.status_code == 200 and me.json()["data"]["username"] == "alice"


def test_wrong_password_and_unknown_user_are_indistinguishable(conn, passwords):
    """Different messages would turn the login endpoint into a list of who has
    an account."""
    wrong = _login("alice", "not-alice-password")
    missing = _login("nobody-at-all", "whatever")
    assert wrong.status_code == missing.status_code == 401
    assert wrong.json()["detail"] == missing.json()["detail"]


def test_disabled_account_cannot_log_in(conn, passwords):
    conn.execute("UPDATE app_user SET disabled = true WHERE username = 'alice'")
    assert _login("alice", passwords["alice"]).status_code == 401


def test_user_without_a_password_cannot_log_in(conn):
    """A row created by a role grant is not an account. NULL password_hash must
    never be treated as 'no password required'."""
    conn.execute("INSERT INTO app_user (username) VALUES ('service-row')")
    assert _login("service-row", "").status_code == 400
    assert _login("service-row", "anything").status_code == 401


def test_login_requires_both_fields(conn):
    assert client.post("/auth/token", json={"username": "alice"}).status_code == 400
    assert client.post("/auth/token", json={}).status_code == 400


# ── tokens ───────────────────────────────────────────────────────────────────
def test_expired_token_is_rejected(conn):
    token = auth.issue_token("alice", ttl_seconds=1)
    time.sleep(1.1)
    r = client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401 and "expired" in r.json()["detail"]


def test_token_signed_with_another_secret_is_rejected(conn):
    forged = jwt.encode(
        {"sub": "alice",
         "exp": datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=1)},
        "not-the-real-secret", algorithm="HS256")
    assert client.get("/auth/me",
                      headers={"Authorization": f"Bearer {forged}"}).status_code == 401


def test_unsigned_token_is_rejected(conn):
    """The alg=none attack: a token asserting it needs no signature."""
    unsigned = jwt.encode({"sub": "alice"}, key="", algorithm="none")
    assert client.get("/auth/me",
                      headers={"Authorization": f"Bearer {unsigned}"}).status_code == 401


def test_malformed_authorization_headers_are_rejected(conn):
    for header in (None, "", "Bearer", "Bearer ", "Basic YWxpY2U6cHc=",
                   "Bearer not.a.jwt", "token abc"):
        headers = {} if header is None else {"Authorization": header}
        assert client.get("/auth/me", headers=headers).status_code == 401


# ── the hole this slice closed ───────────────────────────────────────────────
def test_the_old_header_stand_ins_no_longer_grant_anything(gen, bearer):
    """The exact bypass that used to work: claim the role you want."""
    _patient_with_pii(gen)
    assert client.get("/objects/patient",
                      headers={"X-Role": "app_pii", "X-Actor": "mallory"}).status_code == 401

    # even alongside a valid token, the header is simply not consulted
    rows = client.get("/objects/patient",
                      headers={**bearer("alice"), "X-Role": "app_pii"}).json()["data"]
    assert "full_name" not in rows[0]


def test_clearance_comes_from_granted_roles_only(gen, bearer, conn):
    _patient_with_pii(gen)
    general = client.get("/objects/patient", headers=bearer("dr.who")).json()["data"]
    assert "full_name" not in general[0]

    conn.execute("INSERT INTO user_role (username, role) VALUES ('dr.who', %s)",
                 (auth.PII_ROLE,))
    cleared = client.get("/objects/patient", headers=bearer("dr.who")).json()["data"]
    assert cleared[0]["full_name"] == "Jane"


def test_revoking_clearance_takes_effect_immediately(gen, bearer, conn):
    """The reason authority is not baked into the token. "We revoked it, but not
    for another twelve hours" is not an answer a hospital accepts."""
    _patient_with_pii(gen)
    headers = bearer("dr.who", auth.PII_ROLE)
    assert "full_name" in client.get("/objects/patient", headers=headers).json()["data"][0]

    conn.execute("DELETE FROM user_role WHERE username='dr.who' AND role=%s", (auth.PII_ROLE,))
    # SAME token, no re-login
    assert "full_name" not in client.get("/objects/patient", headers=headers).json()["data"][0]


def test_disabling_an_account_invalidates_live_tokens(gen, bearer, conn):
    headers = bearer("dr.who")
    assert client.get("/auth/me", headers=headers).status_code == 200
    conn.execute("UPDATE app_user SET disabled = true WHERE username = 'dr.who'")
    assert client.get("/auth/me", headers=headers).status_code == 401


def test_deleted_account_invalidates_live_tokens(conn):
    headers = {"Authorization": "Bearer " + auth.issue_token("ghost")}
    assert client.get("/auth/me", headers=headers).status_code == 401


# ── writes are attributed to the token, not to a claim ───────────────────────
def test_audit_actor_comes_from_the_token(conn, bearer):
    r = client.post("/actions/create_po", json={"po_number": "PO1"},
                    headers={**bearer("dr.who"), "X-Actor": "someone-else"})
    assert r.status_code == 202
    actor = conn.execute("SELECT actor FROM audit_log").fetchone()["actor"]
    assert actor == "dr.who"


def test_every_data_endpoint_requires_a_token(gen, bearer):
    _patient_with_pii(gen)
    for method, path in (
        ("get", "/types"), ("get", "/objects/patient"), ("get", "/actions"),
        ("get", "/proposals"), ("get", "/audit"), ("get", "/health/detail"),
        ("post", "/actions/create_po"),
    ):
        r = getattr(client, method)(path) if method == "get" else client.post(path, json={})
        assert r.status_code == 401, f"{method.upper()} {path} was reachable unauthenticated"


def test_liveness_and_console_stay_public(gen):
    """The load balancer cannot hold a token, and the login page has to render."""
    assert client.get("/health").status_code == 200
    assert client.get("/console").status_code == 200
