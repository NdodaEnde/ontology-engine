import os
import pathlib

import psycopg
import pytest
from psycopg.rows import dict_row

# Importing the pack registers its domain functions by name.
import packs.demo.functions  # noqa: F401
from ontology_engine import auth, engine

ROOT = pathlib.Path(__file__).resolve().parents[1]
DB_URL = os.environ.get(
    "DATABASE_URL", "postgresql://postgres:postgres@127.0.0.1:54322/postgres"
)


def _run_sql_file(conn, relpath):
    conn.execute((ROOT / relpath).read_text())


@pytest.fixture(scope="session", autouse=True)
def close_pool_at_exit():
    """Tests build TestClient at module scope, so the app's lifespan never runs
    and never closes the pool. Left to the garbage collector, psycopg_pool logs
    a warning from __del__ during interpreter teardown — noise that looks like a
    failure. Close it deterministically instead."""
    yield
    from ontology_engine.runtime import db
    db.close_pool()


@pytest.fixture(scope="session", autouse=True)
def schema():
    """Lay the baseline fixtures, then the demo pack. Idempotent, so safe to
    re-run across sessions."""
    with psycopg.connect(DB_URL, autocommit=True) as conn:
        _run_sql_file(conn, "db/fixtures.sql")          # baseline / version anchor
        _run_sql_file(conn, "packs/demo/objects.sql")   # pack object tables
        _run_sql_file(conn, "packs/demo/seed.sql")      # pack action_type defs
    yield


@pytest.fixture(autouse=True)
def clean(schema):
    """Reset mutable data and reseed users/roles before each test."""
    with psycopg.connect(DB_URL, autocommit=True) as c:
        c.execute("TRUNCATE purchase_order, delivery, proposal, audit_log CASCADE")
        c.execute("TRUNCATE app_user, user_role, row_scope_grant CASCADE")
        # Governance posture is mutable state too — a test that tightens an
        # action's proposer_role must not leak that into the next test.
        c.execute("UPDATE action_type SET proposer_role = NULL")
        c.execute("TRUNCATE ingest_record, ingest_reject, ingest_run, "
                  "source_mapping, source_system CASCADE")
        for u in ("alice", "bob", "carol"):
            c.execute("INSERT INTO app_user (username) VALUES (%s)", (u,))
        # NB: no passwords here. scrypt is deliberately slow, and setting three
        # of them before every test would add that cost to the whole suite for
        # the handful of tests that actually log in — those use the `passwords`
        # fixture instead.
        # bob is the only approver; alice proposes; carol has no role.
        c.execute("INSERT INTO user_role (username, role) VALUES ('bob', 'approver')")
    # The login/reset throttle is process-global mutable state like everything
    # truncated above — without this, one file's reset requests spend another
    # file's address budget and tests fail only in combination.
    from ontology_engine.runtime import ops
    ops.throttle.reset()
    yield


@pytest.fixture
def conn():
    c = psycopg.connect(DB_URL, autocommit=True, row_factory=dict_row)
    yield c
    c.close()


@pytest.fixture
def passwords(conn):
    """Give the standard users a password. Only the login tests need this."""
    # Strong enough for the strength rule, and deliberately NOT containing the
    # username (that shape is now refused).
    pw = {u: f"orbit-battery-{i}-staple" for i, u in enumerate(("alice", "bob", "carol"))}
    for u, p in pw.items():
        auth.set_password(conn, u, p)
    return pw


@pytest.fixture
def dropped_update_mode_constraint(conn):
    """Drop source_mapping's update_mode CHECK for one test, restoring EXACTLY
    what was dropped: the definition is captured from pg_constraint before the
    drop, never transcribed — so it cannot drift from db/fixtures.sql when a
    fourth mode arrives, and the restore cannot quietly downgrade the schema.

    A fixture rather than try/finally on purpose: teardown failures surface as
    a separate ERROR instead of replacing the test's own result, and the
    restore runs even when the test body is interrupted after setup. Teardown
    deletes the rows the test poisoned BEFORE re-adding (the autouse `clean`
    truncates them for the next test anyway), so the validating ADD never
    trips on a value the test wrote."""
    row = conn.execute(
        "SELECT pg_get_constraintdef(oid) AS def FROM pg_constraint "
        "WHERE conrelid = 'source_mapping'::regclass "
        "  AND conname = 'source_mapping_update_mode_ck'").fetchone()
    assert row, "schema is not what fixtures declare — refusing to run without the constraint"
    conn.execute("ALTER TABLE source_mapping DROP CONSTRAINT source_mapping_update_mode_ck")
    yield
    conn.execute("DELETE FROM source_mapping")
    conn.execute(f"ALTER TABLE source_mapping "
                 f"ADD CONSTRAINT source_mapping_update_mode_ck {row['def']}")


@pytest.fixture
def bearer(conn):
    """Auth headers for an API call.

    Mints a token directly rather than going through the login endpoint: these
    tests are about what a caller may DO once identified, and routing every one
    of them through a password check would slow the suite (scrypt is
    deliberately expensive) without testing anything extra. The login path has
    its own tests in test_auth.py.

    Roles passed here are GRANTED in the database, because that is the only
    place authority lives — the token carries identity alone. A test can
    therefore grant a nonsense role and prove it buys nothing."""
    def _bearer(username="alice", *roles):
        conn.execute("INSERT INTO app_user (username) VALUES (%s) ON CONFLICT DO NOTHING",
                     (username,))
        for role in roles:
            conn.execute("INSERT INTO user_role (username, role) VALUES (%s,%s) "
                         "ON CONFLICT DO NOTHING", (username, role))
        return {"Authorization": "Bearer " + auth.issue_token(username)}
    return _bearer


@pytest.fixture
def make_po(conn):
    def _make(po_number="PO1", total_amount=100):
        engine.execute(conn, "create_po",
                       {"po_number": po_number, "total_amount": total_amount}, "alice")
        return conn.execute(
            "SELECT * FROM purchase_order WHERE po_number = %s", (po_number,)
        ).fetchone()
    return _make


@pytest.fixture
def gen(conn):
    """Clean registry + generator state and any generator-owned tables, before
    and after — generator tests create real tables that must not leak."""
    def _clean():
        for r in conn.execute("SELECT backing_table FROM generated_table").fetchall():
            conn.execute(f'DROP TABLE IF EXISTS "{r["backing_table"]}" CASCADE')
        for t in ("widget", "gizmo", "patient", "prescription", "gadget", "enrollment",
                  "employee", "department", "person", "passport", "student", "course"):
            conn.execute(f'DROP TABLE IF EXISTS "{t}" CASCADE')
        conn.execute("TRUNCATE generated_table, schema_migration")
        conn.execute("DELETE FROM view_type")          # panels cascade; before object_type
        conn.execute("DELETE FROM link_type")          # before object_type (FK)
        conn.execute("DELETE FROM property")
        conn.execute("DELETE FROM object_type")
    _clean()
    yield conn
    _clean()


@pytest.fixture
def make_delivery(conn):
    def _make(po_id, amount=100):
        return conn.execute(
            "INSERT INTO delivery (po_id, delivered_amount) VALUES (%s, %s) RETURNING *",
            (po_id, amount),
        ).fetchone()
    return _make
