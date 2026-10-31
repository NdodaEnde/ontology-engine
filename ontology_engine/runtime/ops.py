"""Production concerns: structured logging, request correlation, login throttling,
and startup configuration checks.

These exist because of one question an operator has to answer at 2am — "what
happened to this request?" — and one an attacker asks continuously: "how many
passwords can I try?"

LOGS ARE JSON, and deliberately never contain a password, a token, or a PII
value. An access log that quietly records `sa_id` in a query string turns your
log aggregator into an unaudited copy of the patient database, outside every
control the engine enforces. Query strings are therefore logged as key NAMES
only, never values.
"""

import json
import logging
import os
import sys
import threading
import time
import uuid
from collections import deque

LOG_LEVEL = os.environ.get("OE_LOG_LEVEL", "INFO").upper()
ENV = os.environ.get("OE_ENV", "development").lower()

# Values that must never reach a log line, whatever the key looks like.
SENSITIVE_KEYS = {"password", "token", "access_token", "authorization", "secret"}


class JsonFormatter(logging.Formatter):
    """One JSON object per line — what every log aggregator expects, and what
    makes `request_id` greppable across app and audit records.

    `time` is bound onto the class rather than looked up in module globals:
    during interpreter shutdown those globals are set to None, and libraries
    that log from __del__ (psycopg_pool does) would otherwise produce a
    'NoneType has no attribute strftime' traceback on every clean exit.
    """

    _gmtime = staticmethod(time.gmtime)
    _strftime = staticmethod(time.strftime)
    _dumps = staticmethod(json.dumps)

    def format(self, record: logging.LogRecord) -> str:
        try:
            try:
                stamp = (self._strftime("%Y-%m-%dT%H:%M:%S", self._gmtime(record.created))
                         + f".{int(record.msecs):03d}Z")
            except Exception:                   # pragma: no cover — shutdown only
                stamp = str(record.created)

            payload = {
                "ts": stamp,
                "level": record.levelname,
                "logger": record.name,
                "message": record.getMessage(),
            }
            for key, value in getattr(record, "context", {}).items():
                if key not in SENSITIVE_KEYS:
                    payload[key] = value
            if record.exc_info:
                payload["exception"] = self.formatException(record.exc_info)
            return self._dumps(payload, default=str)
        except Exception:                       # pragma: no cover — shutdown only
            # Never let formatting raise. logging would print its own traceback
            # to stderr, so a cosmetic problem becomes noise in a real incident.
            return f'{{"level": "{record.levelname}", "message": "{record.getMessage()}"}}'


def configure_logging() -> logging.Logger:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(LOG_LEVEL)
    # uvicorn's own access log duplicates ours without the actor or request id,
    # and it logs full query strings — which is exactly what must not happen.
    logging.getLogger("uvicorn.access").disabled = True
    return logging.getLogger("ontology_engine")


log = configure_logging()


def emit(level: str, message: str, **context) -> None:
    getattr(log, level)(message, extra={"context": context})


# --- login throttling --------------------------------------------------------
class LoginThrottle:
    """A fixed-window limiter on failed logins, keyed by username AND by client
    address.

    Both keys matter and neither is sufficient: per-username alone lets one host
    spray a thousand accounts; per-address alone lets a botnet grind a single
    account. Only FAILURES count, so a busy ward station signing in all morning
    is never throttled.

    IN-PROCESS AND THEREFORE PER-REPLICA. Two replicas mean two budgets. This is
    defence in depth, not the primary control — an edge limiter or fail2ban in
    front is what bounds a distributed attack. It is here because a deployment
    without an edge should still not be a free brute-force oracle, which is the
    state "we'll do it at the edge" leaves you in when there is no edge yet.
    """

    def __init__(self, max_failures: int = 8, window_seconds: int = 300):
        self.max_failures = max_failures
        self.window = window_seconds
        self._hits: dict = {}
        self._lock = threading.Lock()

    def _prune(self, key, now):
        bucket = self._hits.get(key)
        if bucket is None:
            return None
        while bucket and now - bucket[0] > self.window:
            bucket.popleft()
        if not bucket:
            self._hits.pop(key, None)
            return None
        return bucket

    def blocked(self, *keys) -> bool:
        now = time.monotonic()
        with self._lock:
            for key in keys:
                bucket = self._prune(key, now)
                if bucket and len(bucket) >= self.max_failures:
                    return True
        return False

    def record_failure(self, *keys) -> None:
        now = time.monotonic()
        with self._lock:
            for key in keys:
                self._hits.setdefault(key, deque()).append(now)

    def clear(self, *keys) -> None:
        """A successful login forgives that identity's failures — someone who
        mistyped their password four times must not be locked out afterwards."""
        with self._lock:
            for key in keys:
                self._hits.pop(key, None)

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


throttle = LoginThrottle(
    max_failures=int(os.environ.get("OE_LOGIN_MAX_FAILURES", "8")),
    window_seconds=int(os.environ.get("OE_LOGIN_WINDOW_SECONDS", "300")),
)


# --- request correlation -----------------------------------------------------
def new_request_id() -> str:
    return uuid.uuid4().hex[:12]


def safe_query_keys(request) -> list:
    """Parameter NAMES only. A filter like ?sa_id=7503145012087 must never be
    written to a log line — the value is the very thing RLS exists to protect."""
    return sorted(request.query_params.keys())


# --- startup configuration checks -------------------------------------------
def _truthy(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


def config_problems() -> list:
    """Misconfigurations that matter, worst first.

    In production these are fatal rather than advisory. A deployment that signs
    tokens with a per-process random secret appears to work — right up until a
    second replica rejects the first one's tokens, or a restart signs everyone
    out. Failing at boot makes that a deploy failure instead of an outage.
    """
    from .. import auth

    problems = []
    if auth.SECRET_IS_EPHEMERAL:
        problems.append(
            "OE_JWT_SECRET is not set: tokens are signed with a per-process random "
            "secret, so they break on restart and across replicas — and signed "
            "single-use links share this secret, so every closure link already "
            "sitting in someone's inbox dies silently with it")
    elif len(os.environ.get("OE_JWT_SECRET", "").encode()) < 32:
        # HS256 with a short secret can be brute-forced offline from any one
        # token, and then every identity can be forged.
        problems.append(
            "OE_JWT_SECRET is shorter than 32 bytes: a token signed with it can be "
            "cracked offline. Use `openssl rand -base64 48`")
    if os.environ.get("DATABASE_URL", "").startswith(
            "postgresql://postgres:postgres@127.0.0.1"):
        problems.append("DATABASE_URL points at the local development database")
    # Opt-in, because most deployments send no mail at all and must not be made
    # unbootable by a check they do not need. A deployment whose packs notify
    # people sets OE_REQUIRE_MAIL=1, and then an unconfigured transport is fatal
    # rather than silent: work would be recorded and nobody told about it.
    if _truthy("OE_REQUIRE_MAIL") and not os.environ.get("OE_SMTP_HOST"):
        problems.append(
            "OE_REQUIRE_MAIL is set but OE_SMTP_HOST is not: notifications will "
            "be recorded and never delivered")
    if not os.environ.get("OE_METRICS_TOKEN"):
        problems.append(
            "OE_METRICS_TOKEN is not set: /metrics answers without a token. The "
            "edge blocks the path, but one wall is not two")
    if not os.environ.get("OE_PACKS"):
        problems.append(
            "OE_PACKS is empty: gated actions will be accepted and then fail at "
            "approval time, because no domain functions are registered")
    from .. import sso
    problems.extend(sso.config_problems())
    return problems


def enforce_config() -> list:
    """Called at startup. Returns warnings in development; raises in production."""
    return enforce(config_problems())


def enforce(problems: list) -> list:
    """Fatal in production, warnings in development — for any startup check,
    including the ones that need the database (see runtime_role.problems)."""
    if problems and ENV == "production":
        raise RuntimeError(
            "refusing to start with an unsafe configuration:\n  - "
            + "\n  - ".join(problems))
    for problem in problems:
        emit("warning", "configuration warning", problem=problem, env=ENV)
    return problems
