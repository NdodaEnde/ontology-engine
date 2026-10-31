"""The runtime's own login: everything the engine does, nothing more.

Every other test connects as the superuser, which is exactly the posture that
hid the problem (OUTSTANDING.md, 2026-08-18): FORCEd RLS with read-only
policies only works for a superuser. These tests connect as a real runtime
login and prove both halves — the engine still works, and the login cannot do
what a superuser could."""

import urllib.parse
import uuid

import psycopg
import pytest
from psycopg.rows import dict_row

from ontology_engine import engine, proposals, runtime_role
from ontology_engine.generator import apply_plan, build_plan

from .conftest import DB_URL

ROLE = "oe_test_runtime"
PASSWORD = "test-runtime-login-not-for-production"


def _url_as(role, password, database=None):
    parts = urllib.parse.urlsplit(DB_URL)
    host = parts.hostname + (f":{parts.port}" if parts.port else "")
    path = f"/{database}" if database else parts.path
    return urllib.parse.urlunsplit(parts._replace(netloc=f"{role}:{password}@{host}", path=path))


def _drop_role(admin, name):
    if admin.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (name,)).fetchone():
        admin.execute(f'DROP OWNED BY "{name}"')   # grants + default privileges here
        admin.execute(f'DROP ROLE "{name}"')


@pytest.fixture
def runtime(conn):
    """A runtime login, granted BEFORE the generator runs so the default
    privileges are what make generated tables usable — the path a new object
    type takes in a live deployment."""
    runtime_role.ensure_role(conn, ROLE, PASSWORD)
    runtime_role.grant(conn, ROLE)
    rt = psycopg.connect(_url_as(ROLE, PASSWORD), autocommit=True, row_factory=dict_row)
    yield rt
    rt.close()
    _drop_role(conn, ROLE)


def _patient_table(gen):
    ot = gen.execute(
        "INSERT INTO object_type (api_name, backing_table) VALUES ('patient','patient') RETURNING id"
    ).fetchone()["id"]
    for name, pii in (("mrn", False), ("full_name", True)):
        gen.execute("INSERT INTO property (object_type_id, api_name, data_type, pii_flag) "
                    "VALUES (%s, %s, 'text', %s)", (ot, name, pii))
    apply_plan(gen, build_plan(gen))
    gen.execute("INSERT INTO patient (mrn, full_name) VALUES ('M1', 'Jane Doe')")


def test_a_superuser_login_is_named_as_the_problem(conn):
    found = runtime_role.problems(conn)
    assert found and "superuser" in found[0]


def test_the_runtime_login_passes_its_own_check(runtime):
    assert runtime_role.problems(runtime) == []


def test_production_refuses_to_start_as_a_superuser(conn, monkeypatch):
    from ontology_engine.runtime import ops
    monkeypatch.setattr(ops, "ENV", "production")
    with pytest.raises(RuntimeError, match="superuser"):
        ops.enforce(runtime_role.problems(conn))


def test_role_attributes_are_restored_on_every_run(conn, runtime):
    conn.execute(f'ALTER ROLE "{ROLE}" CREATEDB NOBYPASSRLS')
    assert runtime_role.ensure_role(conn, ROLE, PASSWORD) is False   # existed
    row = conn.execute("SELECT rolcreatedb, rolbypassrls FROM pg_roles WHERE rolname = %s",
                       (ROLE,)).fetchone()
    assert row == {"rolcreatedb": False, "rolbypassrls": True}


def test_runtime_locks_and_writes_a_forced_rls_table(gen, runtime):
    """The exact failure the superuser hid: a locking read of a generated table."""
    _patient_table(gen)
    with runtime.transaction():
        row = runtime.execute(
            "SELECT id FROM patient WHERE mrn = 'M1' FOR UPDATE").fetchone()
        assert row is not None
        runtime.execute("UPDATE patient SET mrn = 'M2' WHERE id = %s", (row["id"],))
    assert gen.execute("SELECT mrn FROM patient").fetchone()["mrn"] == "M2"


def test_callers_reads_stay_masked_through_the_runtime_login(gen, runtime):
    """BYPASSRLS belongs to the role in effect: once the runtime switches to a
    caller's read role, that role's column privileges and policies apply."""
    _patient_table(gen)
    runtime.execute("SET ROLE app_read")
    try:
        assert runtime.execute("SELECT mrn FROM patient").fetchone()["mrn"] == "M1"
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            runtime.execute("SELECT full_name FROM patient")
    finally:
        runtime.execute("RESET ROLE")


def test_actions_and_approvals_run_as_the_runtime_login(runtime):
    inv = engine.execute(runtime, "create_po", {"po_number": "RT1", "total_amount": 50}, "alice")
    po_id = runtime.execute("SELECT id FROM purchase_order WHERE po_number = 'RT1'").fetchone()["id"]
    out = engine.invoke(runtime, "set_po_status",
                        {"po_id": str(po_id), "new_status": "reconciled"}, "alice")
    proposals.approve(runtime, out["proposal_id"], "bob")
    assert runtime.execute("SELECT status FROM purchase_order WHERE id = %s",
                           (po_id,)).fetchone()["status"] == "reconciled"
    assert inv is not None
    assert runtime.execute("SELECT count(*) AS n FROM audit_log").fetchone()["n"] >= 2


@pytest.mark.parametrize("statement", [
    "UPDATE audit_log SET actor = 'mallory'",
    "DELETE FROM audit_log",
    "TRUNCATE audit_log",          # no row trigger sees this; only the privilege stops it
])
def test_audit_log_is_insert_only_for_the_runtime(runtime, statement):
    engine.execute(runtime, "create_po", {"po_number": "RT2"}, "alice")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        runtime.execute(statement)


@pytest.mark.parametrize("statement", [
    "CREATE TABLE smuggled (id int)",
    "ALTER TABLE audit_log DISABLE TRIGGER audit_log_no_mutate",
    "DROP TABLE purchase_order",
])
def test_the_runtime_cannot_change_the_schema(runtime, statement):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        runtime.execute(statement)


def test_one_tenants_login_cannot_open_another_tenants_database(conn):
    suffix = uuid.uuid4().hex[:8]
    tenants = [f"oe_rt_a_{suffix}", f"oe_rt_b_{suffix}"]
    with psycopg.connect(DB_URL, autocommit=True) as admin:
        try:
            for db in tenants:
                admin.execute(f'CREATE DATABASE "{db}"')
                runtime_role.ensure_role(admin, runtime_role.role_name(db), PASSWORD)
                runtime_role.restrict_connect(admin, db, runtime_role.role_name(db))
            a, b = tenants
            with psycopg.connect(_url_as(runtime_role.role_name(a), PASSWORD, a)):
                pass                                          # its own database: fine
            with pytest.raises(psycopg.OperationalError, match="permission denied"):
                psycopg.connect(_url_as(runtime_role.role_name(a), PASSWORD, b))
        finally:
            for db in tenants:
                admin.execute(f'DROP DATABASE IF EXISTS "{db}"')
                admin.execute(f'DROP ROLE IF EXISTS "{runtime_role.role_name(db)}"')
