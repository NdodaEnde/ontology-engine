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
REFRESH_TTL_SECONDS = int(os.environ.get("OE_REFRESH_TTL", str(30 * 86400)))  # 30d
RESET_TTL_SECONDS = int(os.environ.get("OE_RESET_TTL", "3600"))    # reset link: 1h
# 0 disables expiry. Rotation cadence is a deployment's policy, not the
# engine's opinion — but when set, an expired password refuses login and points
# at the reset flow, which is only safe to do because that flow exists.
PASSWORD_MAX_AGE_DAYS = int(os.environ.get("OE_PASSWORD_MAX_AGE_DAYS", "0"))
MIN_PASSWORD_LENGTH = int(os.environ.get("OE_MIN_PASSWORD_LENGTH", "12"))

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


class WeakPassword(Exception):
    """A password that fails the strength rule. A SEPARATE type from AuthError
    on purpose: it is raised only on the paths where the caller has already
    proven who they are (or holds a valid reset link), so an actionable message
    is feedback to a legitimate user, not an oracle for an attacker."""


class PasswordExpired(AuthError):
    """Valid credentials whose password has outlived the deployment's rotation
    policy. Subclasses AuthError so an unaware caller still fails closed; the
    HTTP layer distinguishes it ONLY because the password was correct — an
    attacker learns nothing they did not already prove they knew."""


@dataclass
class Claims:
    username: str
    roles: list = field(default_factory=list)
    db_role: str = GENERAL_DB_ROLE

    def has(self, role: str) -> bool:
        return role in self.roles


# --- passwords ---------------------------------------------------------------
def check_password_strength(username: str, password: str) -> None:
    """NIST-shaped: length is the rule, composition classes are not. Refusing
    'not enough symbol classes' trains people into P@ssword1!; refusing short
    and self-referential passwords removes the actually weak ones."""
    if len(password or "") < MIN_PASSWORD_LENGTH:
        raise WeakPassword(
            f"password must be at least {MIN_PASSWORD_LENGTH} characters")
    if username and username.lower() in password.lower():
        raise WeakPassword("password must not contain the username")
    if len(set(password)) < 4:
        raise WeakPassword("password must not be a repetition of a few characters")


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
def _issue(username: str, typ: str, ttl_seconds: int, version: int) -> str:
    now = datetime.datetime.now(datetime.timezone.utc)
    return jwt.encode(
        {
            "sub": username,
            "typ": typ,
            "ver": version,
            "iat": now,
            "exp": now + datetime.timedelta(seconds=ttl_seconds),
        },
        SECRET, algorithm=ALGORITHM)


def issue_token(username: str, ttl_seconds: int = TOKEN_TTL_SECONDS,
                version: int = 1) -> str:
    return _issue(username, "access", ttl_seconds, version)


def issue_refresh_token(username: str, version: int = 1,
                        ttl_seconds: int = REFRESH_TTL_SECONDS) -> str:
    """Long-lived, single-purpose: it can be exchanged for an access token at
    /auth/refresh and is good for NOTHING else — `typ` is checked everywhere,
    so a leaked refresh token cannot be replayed as a bearer credential."""
    return _issue(username, "refresh", ttl_seconds, version)


def _verify(token: str, expect_typ: str) -> tuple:
    """Validate a token of one declared purpose; return (username, version).

    `algorithms` is pinned to a single value: accepting a list that the token
    itself gets to choose from is how algorithm-confusion attacks work. `typ`
    is pinned the same way and for the same reason — a token must not get to
    choose what kind of token it is."""
    try:
        payload = jwt.decode(token, SECRET, algorithms=[ALGORITHM])
    except jwt.ExpiredSignatureError as e:
        raise AuthError("token expired") from e
    except jwt.InvalidTokenError as e:
        raise AuthError("invalid token") from e

    username = payload.get("sub")
    if not username or payload.get("typ") != expect_typ:
        raise AuthError("invalid token")
    return username, int(payload.get("ver") or 0)


def verify_token(token: str) -> tuple:
    """Validate an ACCESS token; return (username, version)."""
    return _verify(token, "access")


def verify_refresh_token(token: str) -> tuple:
    return _verify(token, "refresh")


def resolve_claims(conn, username: str, token_version: int = None) -> Claims:
    """Turn a verified identity into current authority.

    Re-checks `disabled` on every request, so revoking an account takes effect
    on the next call rather than whenever the token happens to expire. When the
    caller passes the token's `ver`, it must match the account's CURRENT
    token_version — which is what makes a password change end every session the
    old password guarded, access and refresh alike, with no blacklist."""
    row = conn.execute(
        "SELECT username, disabled, token_version FROM app_user WHERE username = %s",
        (username,)).fetchone()
    if row is None or row["disabled"]:
        raise AuthError("account is not active")
    if token_version is not None and token_version != row["token_version"]:
        raise AuthError("token has been revoked")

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
        "SELECT username, password_hash, disabled, password_changed_at "
        "FROM app_user WHERE username = %s",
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

    # Rotation policy, when the deployment sets one. Only reachable with VALID
    # credentials, so the distinct message is feedback to the account's owner.
    if PASSWORD_MAX_AGE_DAYS and row["password_changed_at"] is not None:
        age = datetime.datetime.now(datetime.timezone.utc) - row["password_changed_at"]
        if age.days >= PASSWORD_MAX_AGE_DAYS:
            raise PasswordExpired(
                "password has expired under this deployment's rotation policy; "
                "use the password reset flow to set a new one")

    return resolve_claims(conn, username)


def set_password(conn, username: str, password: str) -> None:
    """Set or replace a user's password. Creates the user row if absent.

    Changing the secret ends every session it guarded: token_version is bumped,
    so every outstanding access AND refresh token for the account dies on its
    next use. That is the whole revocation story — no blacklist to operate."""
    check_password_strength(username, password)
    conn.execute("INSERT INTO app_user (username) VALUES (%s) ON CONFLICT DO NOTHING",
                 (username,))
    conn.execute(
        "UPDATE app_user SET password_hash = %s, password_changed_at = now(), "
        "token_version = token_version + 1 WHERE username = %s",
        (hash_password(password), username))


# --- self-service reset ------------------------------------------------------
# The executor pattern from the pilot work, turned inward: the link carries the
# authority (HMAC over purpose + username + a stored nonce), bounded exactly as
# signed_links documents — unguessable, purpose-scoped, single-use (the nonce
# is cleared atomically on redeem), and expiring (stored, checked here).
def request_password_reset(conn, username: str, base_url: str = ""):
    """Arm a reset and return the notify.Message to send — or None when there
    is nothing to send (unknown user, disabled account, no e-mail on file).
    The caller MUST behave identically in both cases: the reset endpoint is
    otherwise an account oracle. Sending happens after commit, per notify.py."""
    from . import notify

    row = conn.execute(
        "SELECT username, email, disabled FROM app_user WHERE username = %s",
        (username,)).fetchone()
    if row is None or row["disabled"] or not row["email"]:
        return None

    nonce = secrets.token_urlsafe(16)
    conn.execute(
        "UPDATE app_user SET reset_nonce = %s, reset_expires_at = now() + %s * interval '1 second' "
        "WHERE username = %s", (nonce, RESET_TTL_SECONDS, username))

    from .signed_links import PASSWORD_RESET, mint
    token = mint(PASSWORD_RESET, f"{username}|{nonce}")
    minutes = RESET_TTL_SECONDS // 60
    return notify.Message(
        to=row["email"],
        subject="Password reset",
        body=(f"A password reset was requested for {username!r}.\n\n"
              f"Reset token (valid {minutes} minutes, single use):\n\n"
              f"    {token}\n\n"
              f"{base_url or 'Use the reset endpoint'} — if you did not ask "
              "for this, you can ignore it; nothing has changed."))


def redeem_password_reset(conn, username: str, token: str, new_password: str) -> None:
    """Verify the link and set the new password, single-use and atomically.

    Every rejection is the same AuthError — which half of (token, expiry,
    username) failed is exactly what an attacker probing the endpoint wants to
    know. WeakPassword is the one distinct outcome, because only a holder of a
    VALID link can reach the strength check."""
    from .signed_links import PASSWORD_RESET, verify

    row = conn.execute(
        "SELECT reset_nonce, reset_expires_at, disabled FROM app_user WHERE username = %s",
        (username,)).fetchone()
    ok = (row is not None and not row["disabled"] and row["reset_nonce"]
          and row["reset_expires_at"] is not None
          and row["reset_expires_at"] > datetime.datetime.now(datetime.timezone.utc)
          and verify(token, PASSWORD_RESET, f"{username}|{row['reset_nonce']}"))
    if not ok:
        raise AuthError("invalid or expired reset token")

    check_password_strength(username, new_password)
    # The WHERE on the nonce is the single-use guarantee: two concurrent
    # redeems race to this UPDATE and exactly one matches.
    updated = conn.execute(
        "UPDATE app_user SET password_hash = %s, password_changed_at = now(), "
        "token_version = token_version + 1, reset_nonce = NULL, reset_expires_at = NULL "
        "WHERE username = %s AND reset_nonce = %s",
        (hash_password(new_password), username, row["reset_nonce"]))
    if updated.rowcount != 1:
        raise AuthError("invalid or expired reset token")
