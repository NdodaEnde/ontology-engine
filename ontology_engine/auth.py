"""Authentication: password verification and bearer tokens.

This module exists to close a specific hole. Before it, the HTTP surface took
the caller's word for who they were — `X-Role: app_pii` was a request header, so
anyone could ask for PII clearance and get it. Every governance control behind
that (RLS, PII masking, approver roles, separation of duties) was sound and
trivially bypassable by lying about identity.

THE CENTRAL RULE: a caller never chooses their own database role. Clearance is a
property of the USER, resolved from `user_role` at token-issue time and carried
in a signed claim. There is no code path where a request influences it.

WHY ONE ROLE MODEL: `user_role` already drives approver checks and now also
drives PII clearance, so a person's authority is described in exactly one place.
Granting someone the ability to approve prescriptions and the ability to read
identity numbers are two rows in one table, auditable together.

DEPENDENCIES: PyJWT rather than hand-rolled token parsing — algorithm-confusion
and unverified-signature bugs are a well-trodden way to get this catastrophically
wrong. Password hashing is stdlib `hashlib.scrypt` (memory-hard, no third-party
dependency); the parameters live in PASSWORD_PARAMS below.
"""

import base64
import datetime
import hashlib
import hmac
import os
import secrets
from dataclasses import dataclass, field

import jwt

# Role names the engine itself understands. Everything else in user_role is a
# pack's or a deployment's business (clinician, pharmacist, approver, ...) and
# core never interprets it.
PII_ROLE = "pii_cleared"          # holding this resolves the DB role to app_pii
GENERAL_DB_ROLE = "app_read"
PII_DB_ROLE = "app_pii"

ALGORITHM = "HS256"
TOKEN_TTL_SECONDS = int(os.environ.get("OE_TOKEN_TTL", "43200"))   # 12h default

# scrypt cost. n=2**15 keeps verification around a hundred milliseconds on
# commodity hardware — slow enough to make offline cracking expensive, fast
# enough for an interactive login.
PASSWORD_PARAMS = {"n": 2 ** 15, "r": 8, "p": 1, "dklen": 32}


def _maxmem(n: int, r: int, p: int) -> int:
    """scrypt needs 128*n*r bytes, but OpenSSL caps allocation at 32 MiB unless
    told otherwise — and these parameters land exactly on that line, so the
    default refuses with an opaque "memory limit exceeded". State the budget
    explicitly rather than tuning the cost down to fit a default."""
    return 128 * n * r * p * 2


def _load_secret() -> str:
    """The signing secret, from OE_JWT_SECRET.

    If unset we generate a random one for this process rather than falling back
    to a constant. A hardcoded development default is the single most reliable
    way to end up with a production deployment signing tokens with a secret that
    is published in the repository. The cost of this choice is that tokens do
    not survive a restart when the variable is unset — which is correct
    behaviour for a deployment that forgot to configure a secret.
    """
    configured = os.environ.get("OE_JWT_SECRET")
    return configured if configured else secrets.token_urlsafe(48)


SECRET = _load_secret()
SECRET_IS_EPHEMERAL = not os.environ.get("OE_JWT_SECRET")


class AuthError(Exception):
    """Credentials or token rejected. Deliberately one type: the HTTP layer must
    not tell a caller WHICH part failed, or it becomes an account oracle."""


@dataclass
class Claims:
    username: str
    roles: list = field(default_factory=list)
    db_role: str = GENERAL_DB_ROLE

    def has(self, role: str) -> bool:
        return role in self.roles


# --- passwords ---------------------------------------------------------------
def hash_password(password: str) -> str:
    """scrypt with a per-user random salt. Format: scrypt$n$r$p$salt$hash."""
    salt = secrets.token_bytes(16)
    p = PASSWORD_PARAMS
    digest = hashlib.scrypt(password.encode(), salt=salt,
                            maxmem=_maxmem(p["n"], p["r"], p["p"]), **p)
    return "$".join(["scrypt", str(p["n"]), str(p["r"]), str(p["p"]),
                     base64.b64encode(salt).decode(), base64.b64encode(digest).decode()])


def verify_password(password: str, stored: str) -> bool:
    """Constant-time comparison. Returns False rather than raising on a malformed
    stored value, so a corrupted row denies access instead of crashing the login
    path (and instead of accidentally granting it)."""
    try:
        scheme, n, r, p, salt_b64, hash_b64 = stored.split("$")
        if scheme != "scrypt":
            return False
        n, r, p = int(n), int(r), int(p)
        digest = hashlib.scrypt(
            password.encode(), salt=base64.b64decode(salt_b64),
            n=n, r=r, p=p, maxmem=_maxmem(n, r, p),
            dklen=len(base64.b64decode(hash_b64)))
    except Exception:
        return False
    return hmac.compare_digest(digest, base64.b64decode(hash_b64))


# A precomputed hash of an unguessable value. Verifying against this when the
# username does not exist keeps the failure path the same cost as a real one, so
# response timing cannot be used to enumerate who has an account.
_DUMMY_HASH = hash_password(secrets.token_urlsafe(32))


def waste_time_like_a_real_check() -> None:
    verify_password("does not matter", _DUMMY_HASH)


# --- roles -> database role --------------------------------------------------
def db_role_for(roles) -> str:
    """The ONE place clearance is decided, and it reads only from granted roles.

    Note what is absent: any parameter derived from the request. A caller cannot
    ask for app_pii; they can only BE someone who holds PII_ROLE."""
    return PII_DB_ROLE if PII_ROLE in roles else GENERAL_DB_ROLE


# --- tokens ------------------------------------------------------------------
# THE TOKEN CARRIES IDENTITY ONLY — deliberately no roles, no clearance.
#
# Baking authority into the token would make it a 12-hour snapshot: revoking
# someone's PII clearance, removing their approver role, or disabling the account
# outright would not take effect until their token happened to expire. For a
# system whose whole claim is that access is governed, "we revoked it, but not
# for another twelve hours" is not a defensible answer to a hospital.
#
# So authority is resolved LIVE from user_role on every request (see
# resolve_claims). That costs one query against a connection the request already
# opens, and buys immediate revocation.
def issue_token(username: str, ttl_seconds: int = TOKEN_TTL_SECONDS) -> str:
    now = datetime.datetime.now(datetime.timezone.utc)
    return jwt.encode(
        {
            "sub": username,
            "iat": now,
            "exp": now + datetime.timedelta(seconds=ttl_seconds),
        },
        SECRET, algorithm=ALGORITHM)


def verify_token(token: str) -> str:
    """Validate the token and return the username it identifies.

    `algorithms` is pinned to a single value: accepting a list that the token
    itself gets to choose from is how algorithm-confusion attacks work."""
    try:
        payload = jwt.decode(token, SECRET, algorithms=[ALGORITHM])
    except jwt.ExpiredSignatureError as e:
        raise AuthError("token expired") from e
    except jwt.InvalidTokenError as e:
        raise AuthError("invalid token") from e

    username = payload.get("sub")
    if not username:
        raise AuthError("invalid token")
    return username


def resolve_claims(conn, username: str) -> Claims:
    """Turn a verified identity into current authority.

    Re-checks `disabled` on every request, so revoking an account takes effect
    on the next call rather than whenever the token happens to expire."""
    row = conn.execute(
        "SELECT username, disabled FROM app_user WHERE username = %s", (username,)).fetchone()
    if row is None or row["disabled"]:
        raise AuthError("account is not active")

    roles = [r["role"] for r in conn.execute(
        "SELECT role FROM user_role WHERE username = %s ORDER BY role",
        (username,)).fetchall()]
    return Claims(username=username, roles=roles, db_role=db_role_for(roles))


# --- the login path ----------------------------------------------------------
def authenticate(conn, username: str, password: str) -> Claims:
    """Verify credentials against the database and resolve the caller's roles.

    Every failure raises the same AuthError with the same message: distinguishing
    "no such user" from "wrong password" hands an attacker a list of valid
    accounts."""
    row = conn.execute(
        "SELECT username, password_hash, disabled FROM app_user WHERE username = %s",
        (username,)).fetchone()

    if row is None or not row["password_hash"]:
        waste_time_like_a_real_check()
        raise AuthError("invalid username or password")
    if not verify_password(password, row["password_hash"]):
        raise AuthError("invalid username or password")
    if row["disabled"]:
        # Checked AFTER the password so a disabled account is indistinguishable
        # from a wrong password to someone who does not already know the secret.
        raise AuthError("invalid username or password")

    return resolve_claims(conn, username)


def set_password(conn, username: str, password: str) -> None:
    """Set or replace a user's password. Creates the user row if absent."""
    conn.execute("INSERT INTO app_user (username) VALUES (%s) ON CONFLICT DO NOTHING",
                 (username,))
    conn.execute("UPDATE app_user SET password_hash = %s WHERE username = %s",
                 (hash_password(password), username))
