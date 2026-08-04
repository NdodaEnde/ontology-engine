import os
import pathlib

import psycopg
import pytest
from psycopg.rows import dict_row

# Importing the pack registers its domain functions by name.
import packs.demo.functions  # noqa: F401
from ontology_engine import engine

ROOT = pathlib.Path(__file__).resolve().parents[1]
DB_URL = os.environ.get(
    "DATABASE_URL", "postgresql://postgres:postgres@127.0.0.1:54322/postgres"
)


def _run_sql_file(conn, relpath):
    conn.execute((ROOT / relpath).read_text())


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
        c.execute("TRUNCATE app_user, user_role CASCADE")
        # Governance posture is mutable state too — a test that tightens an
        # action's proposer_role must not leak that into the next test.
        c.execute("UPDATE action_type SET proposer_role = NULL")
        c.execute("TRUNCATE ingest_record, ingest_reject, ingest_run, "
                  "source_mapping, source_system CASCADE")
        for u in ("alice", "bob", "carol"):
            c.execute("INSERT INTO app_user (username) VALUES (%s)", (u,))
        # bob is the only approver; alice proposes; carol has no role.
        c.execute("INSERT INTO user_role (username, role) VALUES ('bob', 'approver')")
    yield


@pytest.fixture
def conn():
    c = psycopg.connect(DB_URL, autocommit=True, row_factory=dict_row)
    yield c
    c.close()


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
