"""Tests for the production concerns: pooling, login throttling, structured
logging, and startup configuration checks.

The one with teeth is the logging test. An access log that records a query
VALUE — `?sa_id=7503145012087` — copies protected data into the log aggregator,
where none of the engine's controls reach it. That is a POPIA incident caused by
an observability feature, and it is easy to ship by accident.
"""

import json
import logging
import time

import pytest
from fastapi.testclient import TestClient

from ontology_engine.generator import apply_plan, build_plan
from ontology_engine.runtime import db, ops
from ontology_engine.runtime.app import app

client = TestClient(app)


@pytest.fixture(autouse=True)
def fresh_throttle():
    """The throttle is process-global; without this one test's failures leak
    into the next one's budget."""
    ops.throttle.reset()
    yield
    ops.throttle.reset()


def _patient(conn):
    ot = conn.execute(
        "INSERT INTO object_type (api_name, backing_table) VALUES ('patient','patient') RETURNING id"
    ).fetchone()["id"]
    for name, pii in (("mrn", False), ("sa_id", True)):
        conn.execute("INSERT INTO property (object_type_id, api_name, data_type, pii_flag) "
                     "VALUES (%s,%s,'text',%s)", (ot, name, pii))
    apply_plan(conn, build_plan(conn))
    conn.execute("INSERT INTO patient (mrn, sa_id) VALUES ('M1','7503145012087')")


# ── login throttling ─────────────────────────────────────────────────────────
def test_throttle_blocks_only_after_the_limit():
    t = ops.LoginThrottle(max_failures=3, window_seconds=60)
    for _ in range(2):
        t.record_failure("user:alice")
    assert not t.blocked("user:alice")
    t.record_failure("user:alice")
    assert t.blocked("user:alice")


def test_throttle_keys_are_independent():
    """Per-username alone lets one host spray many accounts; per-address alone
    lets a botnet grind one account. Both keys, checked independently."""
    t = ops.LoginThrottle(max_failures=2, window_seconds=60)
    t.record_failure("user:alice", "addr:1.2.3.4")
    t.record_failure("user:alice", "addr:1.2.3.4")
    assert t.blocked("user:alice", "addr:9.9.9.9")     # blocked by username
    assert t.blocked("user:bob", "addr:1.2.3.4")       # blocked by address
    assert not t.blocked("user:bob", "addr:9.9.9.9")   # neither


def test_success_forgives_earlier_failures():
    """Someone who mistyped their password four times must not stay locked out
    after getting it right."""
    t = ops.LoginThrottle(max_failures=3, window_seconds=60)
    t.record_failure("user:alice")
    t.record_failure("user:alice")
    t.clear("user:alice")
    t.record_failure("user:alice")
    assert not t.blocked("user:alice")


def test_throttle_window_expires():
    t = ops.LoginThrottle(max_failures=1, window_seconds=1)
    t.record_failure("user:alice")
    assert t.blocked("user:alice")
    time.sleep(1.05)
    assert not t.blocked("user:alice")


def test_repeated_bad_logins_get_429(conn, passwords, monkeypatch):
    monkeypatch.setattr(ops.throttle, "max_failures", 3)
    for _ in range(3):
        assert client.post("/auth/token",
                           json={"username": "alice", "password": "wrong"}).status_code == 401

    r = client.post("/auth/token", json={"username": "alice", "password": "wrong"})
    assert r.status_code == 429 and "Retry-After" in r.headers

    # and the CORRECT password is refused too — otherwise throttling a guessed
    # password would still let the guess through on the attempt that found it
    assert client.post("/auth/token",
                       json={"username": "alice",
                             "password": passwords["alice"]}).status_code == 429


# ── structured logging ───────────────────────────────────────────────────────
def _record(**context):
    rec = logging.LogRecord("t", logging.INFO, "f", 1, "message", None, None)
    rec.context = context
    return json.loads(ops.JsonFormatter().format(rec))


def test_log_lines_are_json_with_context():
    out = _record(request_id="abc123", actor="dr.pillay", status=200)
    assert out["message"] == "message" and out["level"] == "INFO"
    assert out["request_id"] == "abc123" and out["actor"] == "dr.pillay"
    assert out["ts"].endswith("Z")


def test_sensitive_context_keys_are_dropped():
    out = _record(password="hunter2", token="ey...", authorization="Bearer x", actor="alice")
    for key in ("password", "token", "authorization"):
        assert key not in out
    assert out["actor"] == "alice"


def test_access_log_records_query_names_not_values(gen, bearer, caplog):
    """The headline: filtering by a PII value must not write that value to logs.

    The records are formatted here rather than read off stdout because pytest's
    logging plugin intercepts handlers — but it is the FORMATTED line that ships
    to the aggregator, so that is what must be checked."""
    _patient(gen)
    with caplog.at_level(logging.INFO, logger="ontology_engine"):
        client.get("/objects/patient", params={"mrn": "M1"}, headers=bearer("clerk"))

    formatter = ops.JsonFormatter()
    logged = "\n".join(formatter.format(r) for r in caplog.records
                       if r.name.startswith("ontology_engine"))
    assert "mrn" in logged                               # the NAME is useful
    assert "M1" not in logged                            # the VALUE is not ours to keep
    assert "7503145012087" not in logged


def test_the_web_servers_own_access_log_is_disabled():
    """Ours redacts query values; uvicorn's does not, and would happily write
    ?sa_id=... to the aggregator. Two access logs is one too many, and the
    unredacted one has to be the one that goes.

    (pytest's TestClient uses httpx, whose logger records full URLs — a test-only
    path, but the same class of leak is why this control is asserted at all.)"""
    assert logging.getLogger("uvicorn.access").disabled is True


def test_request_id_is_returned_to_the_caller(gen, bearer):
    """So a user can quote it in a support call and it can be found in the logs."""
    r = client.get("/health")
    assert len(r.headers["X-Request-Id"]) == 12
    second = client.get("/health").headers["X-Request-Id"]
    assert second != r.headers["X-Request-Id"]


def test_formatter_survives_a_torn_down_interpreter():
    """psycopg_pool logs from __del__ at shutdown, when module globals are None.
    A formatter that raises there prints a traceback on every clean exit."""
    formatter = ops.JsonFormatter()
    rec = logging.LogRecord("t", logging.INFO, "f", 1, "bye", None, None)
    rec.created = None                                   # what teardown looks like
    assert json.loads(formatter.format(rec))["message"] == "bye"


# ── configuration checks ─────────────────────────────────────────────────────
def test_config_problems_names_the_real_risks(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://postgres:postgres@127.0.0.1:54322/postgres")
    monkeypatch.setenv("OE_PACKS", "")
    problems = " ".join(ops.config_problems())
    assert "OE_JWT_SECRET" in problems          # ephemeral in tests
    assert "development database" in problems
    assert "OE_PACKS" in problems


def test_production_refuses_to_start_misconfigured(monkeypatch):
    """A per-process random signing secret looks fine until a second replica
    rejects the first one's tokens. Better a failed deploy than an outage."""
    monkeypatch.setattr(ops, "ENV", "production")
    with pytest.raises(RuntimeError, match="unsafe configuration"):
        ops.enforce_config()


def test_development_only_warns(monkeypatch, caplog):
    monkeypatch.setattr(ops, "ENV", "development")
    with caplog.at_level(logging.WARNING, logger="ontology_engine"):
        assert ops.enforce_config()                      # problems returned, not raised
    assert any("configuration warning" in r.getMessage() for r in caplog.records)


# ── pooling ──────────────────────────────────────────────────────────────────
def test_pool_is_reused_across_requests(gen, bearer):
    """The point of the pool: many requests, not many connections. This used to
    open TWO libpq connections per authenticated request."""
    _patient(gen)
    headers = bearer("clerk")
    before = db.stats()
    for _ in range(25):
        assert client.get("/objects/patient", headers=headers).status_code == 200
    after = db.stats()

    assert after["size"] <= db.POOL_MAX
    assert after["connection_errors"] == before["connection_errors"]


def test_health_detail_reports_pool_telemetry(conn, bearer):
    body = client.get("/health/detail", headers=bearer("alice")).json()["data"]
    assert set(body["pool"]) >= {"size", "available", "waiting", "max"}
    assert body["pool"]["max"] == db.POOL_MAX
    assert body["env"] == ops.ENV


def test_a_short_signing_secret_is_named(monkeypatch):
    from ontology_engine import auth
    monkeypatch.setattr(auth, "SECRET_IS_EPHEMERAL", False)
    monkeypatch.setenv("OE_JWT_SECRET", "changeme")
    assert any("shorter than 32 bytes" in p for p in ops.config_problems())


def test_health_never_tells_the_public_why_the_database_is_down(monkeypatch):
    from ontology_engine.runtime import app as app_module

    def broken():
        raise RuntimeError('connection to server at "10.0.0.5", port 5432 failed: '
                           'password authentication failed for user "clinix_runtime"')
    monkeypatch.setattr(app_module, "_conn", broken)
    r = TestClient(app_module.app).get("/health")
    assert r.status_code == 503
    assert r.json()["detail"] == "database unreachable"
