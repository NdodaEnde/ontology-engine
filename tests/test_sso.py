"""Sign in with SurgiScan (ADR-004 decision 2, as amended).

Tokens are signed here with a throwaway EC key that stands in for the SurgiScan
project's published key, so every rule is tested against a real signature:
the right practice and a linked account get in, with the engine's roles; any
other practice, a patient-portal token, an unlinked account, a forged or
HS256 token, or a disabled user does not."""

import datetime
import uuid

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient

from ontology_engine import auth, sso
from ontology_engine.runtime import ops
from ontology_engine.runtime.app import app

client = TestClient(app)

URL = "https://example-project.supabase.co"
TENANT = str(uuid.uuid4())
KID = "test-key-1"
SUBJECT = str(uuid.uuid4())

_KEY = ec.generate_private_key(ec.SECP256R1())


class _StubJwks:
    """What PyJWKClient returns for a known key id."""

    def __init__(self, public_key):
        self._public = public_key

    def get_signing_key_from_jwt(self, token):
        if jwt.get_unverified_header(token).get("kid") != KID:
            raise jwt.PyJWKClientError("unknown key id")
        return jwt.PyJWK.from_dict({**jwt.algorithms.ECAlgorithm.to_jwk(
            self._public, as_dict=True), "kid": KID, "alg": "ES256", "use": "sig"})


@pytest.fixture(autouse=True)
def surgiscan(monkeypatch):
    monkeypatch.setattr(sso, "SURGISCAN_URL", URL)
    monkeypatch.setattr(sso, "TENANT_ID", TENANT)
    monkeypatch.setattr(sso, "_jwks", _StubJwks(_KEY.public_key()))


def _token(key=_KEY, alg="ES256", kid=KID, **overrides):
    now = datetime.datetime.now(datetime.timezone.utc)
    claims = {
        "sub": SUBJECT, "aud": "authenticated", "iss": f"{URL}/auth/v1",
        "iat": now, "exp": now + datetime.timedelta(hours=1),
        "app_metadata": {"tenant_id": TENANT, "app_role": "doctor"},
    }
    claims.update(overrides)
    return jwt.encode(claims, key, algorithm=alg, headers={"kid": kid})


def _me(token):
    return client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})


@pytest.fixture
def linked(conn):
    conn.execute("INSERT INTO app_user (username) VALUES ('dr_naidoo') ON CONFLICT DO NOTHING")
    conn.execute("INSERT INTO user_role (username, role) VALUES ('dr_naidoo', 'approver')")
    sso.link_subject(conn, "dr_naidoo", SUBJECT)
    return "dr_naidoo"


def test_a_linked_staff_member_signs_in_with_the_engines_roles(linked):
    r = _me(_token(app_metadata={"tenant_id": TENANT, "app_role": "owner",
                                 "capabilities": ["everything"]}))
    assert r.status_code == 200
    me = r.json()["data"]
    assert me["username"] == linked
    # The SurgiScan role and capabilities in the token bought nothing here.
    assert me["roles"] == ["approver"]


def test_a_role_revoked_in_the_engine_is_gone_on_the_next_call(conn, linked):
    conn.execute("DELETE FROM user_role WHERE username = %s", (linked,))
    assert _me(_token()).json()["data"]["roles"] == []


def test_a_disabled_engine_user_is_refused(conn, linked):
    conn.execute("UPDATE app_user SET disabled = true WHERE username = %s", (linked,))
    assert _me(_token()).status_code == 401


def test_an_unlinked_surgiscan_account_is_refused():
    r = _me(_token())
    assert r.status_code == 401 and "not linked" in r.json()["detail"]


def test_a_token_from_another_practice_is_refused(linked):
    r = _me(_token(app_metadata={"tenant_id": str(uuid.uuid4()), "app_role": "doctor"}))
    assert r.status_code == 401 and "another practice" in r.json()["detail"]


@pytest.mark.parametrize("role", ["patient", "none"])
def test_portal_and_memberless_tokens_are_refused(linked, role):
    assert _me(_token(app_metadata={"tenant_id": TENANT, "app_role": role})).status_code == 401


def test_a_token_signed_with_another_key_is_refused(linked):
    assert _me(_token(key=ec.generate_private_key(ec.SECP256R1()))).status_code == 401


def test_an_unknown_key_id_is_refused(linked):
    assert _me(_token(kid="someone-elses-key")).status_code == 401


def test_an_hs256_token_carrying_a_known_key_id_is_refused(linked):
    """Algorithm confusion: the algorithm comes from the published key, so a
    token cannot pick HS256 and get verified against something it controls."""
    assert _me(_token(key="any-shared-secret-of-32-bytes!!", alg="HS256")).status_code == 401


@pytest.mark.parametrize("claim,value", [
    ("aud", "anon"),
    ("iss", "https://evil.example/auth/v1"),
    ("exp", datetime.datetime(2020, 1, 1, tzinfo=datetime.timezone.utc)),
])
def test_wrong_audience_issuer_or_expiry_is_refused(linked, claim, value):
    assert _me(_token(**{claim: value})).status_code == 401


def test_engine_tokens_still_work_alongside(linked):
    assert _me(auth.issue_token(linked)).json()["data"]["username"] == linked


def test_surgiscan_tokens_are_refused_when_sign_in_is_off(monkeypatch, linked):
    monkeypatch.setattr(sso, "SURGISCAN_URL", "")
    assert _me(_token()).status_code == 401


def test_one_surgiscan_account_links_to_one_engine_user(conn, linked):
    conn.execute("INSERT INTO app_user (username) VALUES ('someone_else')")
    with pytest.raises(Exception):
        sso.link_subject(conn, "someone_else", SUBJECT)


def test_production_refuses_sign_in_without_a_tenant(monkeypatch):
    monkeypatch.setattr(sso, "TENANT_ID", "")
    assert any("OE_SURGISCAN_TENANT_ID" in p for p in ops.config_problems())
