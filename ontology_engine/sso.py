"""Sign in with SurgiScan: accept a SurgiScan (Supabase Auth) access token.

ADR-004 decision 2, as amended 2026-10-31. A clinician signed in to SurgiScan
calls the engine with the same token, and is not asked to sign in twice. Three
rules keep that from widening anything:

  * IDENTITY ONLY. The token says who is calling. What they may do is still
    read from user_role on every request (auth.resolve_claims), so the
    SurgiScan role in the token buys nothing here. A SurgiScan user acts in
    the engine only once an admin has linked their account to an engine user
    (link_subject); an unlinked token is refused.
  * ONE PRACTICE. The token's app_metadata.tenant_id, stamped by SurgiScan's
    access-token hook, must equal OE_SURGISCAN_TENANT_ID: the tenant this
    engine database serves. A valid token from another practice is refused.
    So is a patient-portal token, which carries a tenant_id too.
  * ASYMMETRIC KEYS ONLY. Tokens are checked against the project's published
    keys (JWKS), and only ES256 or RS256 is accepted. The engine holds no
    secret that could mint a SurgiScan token, and an HS256 token can never be
    verified against a public key it chose (algorithm confusion).

Engine-issued tokens are unchanged; this is a second way in, enabled only when
OE_SURGISCAN_URL is set.
"""

import os

import jwt

from .auth import AuthError

SURGISCAN_URL = os.environ.get("OE_SURGISCAN_URL", "").rstrip("/")
TENANT_ID = os.environ.get("OE_SURGISCAN_TENANT_ID", "")
AUDIENCE = "authenticated"
ALLOWED_ALGORITHMS = ("ES256", "RS256")
# SurgiScan roles that are not staff: a patient-portal account, or a user with
# no membership. Refused even if someone links one by mistake.
NON_STAFF_ROLES = {"patient", "none"}

_jwks = None


def enabled() -> bool:
    return bool(SURGISCAN_URL)


def issuer() -> str:
    return f"{SURGISCAN_URL}/auth/v1"


def _jwks_client():
    """Keys are fetched once and cached; a token signed with a key id the cache
    does not hold triggers one refetch (PyJWKClient's behaviour), so a key
    rotation on the SurgiScan side needs no restart here."""
    global _jwks
    if _jwks is None:
        _jwks = jwt.PyJWKClient(f"{issuer()}/.well-known/jwks.json", cache_keys=True)
    return _jwks


def is_surgiscan_token(token: str) -> bool:
    """Route by the unverified header only to choose WHICH verifier runs; each
    verifier then pins its own algorithms and keys. Engine tokens are HS256
    with no key id; SurgiScan tokens carry a kid."""
    try:
        header = jwt.get_unverified_header(token)
    except jwt.InvalidTokenError:
        return False
    return enabled() and "kid" in header


def verify(token: str) -> str:
    """Validate a SurgiScan access token; return its subject (the Supabase user
    id)."""
    if not enabled():
        raise AuthError("SurgiScan sign-in is not enabled")
    if not TENANT_ID:
        raise AuthError("SurgiScan sign-in has no tenant configured")
    try:
        jwk = _jwks_client().get_signing_key_from_jwt(token)
        # The algorithm comes from the published KEY, never from the token.
        if jwk.algorithm_name not in ALLOWED_ALGORITHMS:
            raise AuthError("invalid token")
        payload = jwt.decode(
            token, jwk.key, algorithms=[jwk.algorithm_name], audience=AUDIENCE, issuer=issuer(),
            options={"require": ["exp", "iat", "sub", "iss", "aud"]})
    except jwt.ExpiredSignatureError as e:
        raise AuthError("token expired") from e
    except (jwt.InvalidTokenError, jwt.PyJWKClientError) as e:
        raise AuthError("invalid token") from e

    meta = payload.get("app_metadata") or {}
    if str(meta.get("tenant_id") or "") != TENANT_ID:
        raise AuthError("token is for another practice")
    if meta.get("app_role") in NON_STAFF_ROLES:
        raise AuthError("only practice staff may sign in")
    return payload["sub"]


def username_for(conn, subject: str) -> str:
    """The engine user an admin linked to this SurgiScan account."""
    row = conn.execute(
        "SELECT username FROM app_user WHERE surgiscan_subject = %s", (subject,)).fetchone()
    if row is None:
        raise AuthError("this SurgiScan account is not linked to an engine user")
    return row["username"]


def link_subject(conn, username: str, subject: str) -> None:
    """Link an engine user to a SurgiScan account (its Supabase user id).
    Linking is identity only: grant roles separately, in user_role."""
    updated = conn.execute(
        "UPDATE app_user SET surgiscan_subject = %s WHERE username = %s",
        (subject, username)).rowcount
    if not updated:
        raise AuthError(f"no engine user {username!r}")


def config_problems() -> list:
    """Startup checks, in the shape ops.config_problems uses."""
    if not enabled():
        return []
    problems = []
    if not TENANT_ID:
        problems.append(
            "OE_SURGISCAN_URL is set but OE_SURGISCAN_TENANT_ID is not: every "
            "SurgiScan token would be refused, since none can match an empty tenant")
    if not SURGISCAN_URL.startswith("https://"):
        problems.append("OE_SURGISCAN_URL is not https: signing keys would be "
                        "fetched over plaintext")
    return problems
