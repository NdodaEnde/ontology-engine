"""Adversarial RLS / PII-masking tests.

The invariant that matters for POPIA: a non-PII-cleared role physically CANNOT
read a column the registry flags as PII — enforced by generated DDL, not by
application convention. The leak test asserts exactly that."""

import psycopg
import pytest

from ontology_engine.generator import apply_plan, build_plan


def _register_patient(conn):
    ot = conn.execute(
        "INSERT INTO object_type (api_name, backing_table) VALUES ('patient','patient') RETURNING id"
    ).fetchone()["id"]
    for name, dtype, pii in [
        ("mrn", "text", False),          # medical record number — not PII here
        ("full_name", "text", True),     # PII
        ("dob", "date", True),           # PII
    ]:
        conn.execute(
            "INSERT INTO property (object_type_id, api_name, data_type, pii_flag) "
            "VALUES (%s, %s, %s, %s)", (ot, name, dtype, pii),
        )
    return ot


def _as_role(conn, role, sql):
    """Run sql with the session acting as `role` (non-superuser → RLS + column
    privileges apply). Always resets the role afterwards."""
    conn.execute(f"SET ROLE {role}")
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.execute("RESET ROLE")


def test_pii_column_is_unreadable_by_general_role(gen):
    _register_patient(gen)
    apply_plan(gen, build_plan(gen))
    gen.execute("INSERT INTO patient (mrn, full_name, dob) VALUES ('M1','Jane Doe','1990-01-01')")

    # app_read CAN read a non-PII column ...
    rows = _as_role(gen, "app_read", "SELECT mrn FROM patient")
    assert rows and rows[0]["mrn"] == "M1"

    # ... but is physically refused the PII columns.
    for pii_col in ("full_name", "dob"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            _as_role(gen, "app_read", f"SELECT {pii_col} FROM patient")

    # app_pii (PII-cleared) CAN read them.
    rows = _as_role(gen, "app_pii", "SELECT full_name FROM patient")
    assert rows and rows[0]["full_name"] == "Jane Doe"


def test_rls_is_enabled_and_forced(gen):
    _register_patient(gen)
    apply_plan(gen, build_plan(gen))
    row = gen.execute(
        "SELECT relrowsecurity, relforcerowsecurity FROM pg_class "
        "WHERE oid = 'public.patient'::regclass"
    ).fetchone()
    assert row["relrowsecurity"] and row["relforcerowsecurity"]


def test_rls_generation_is_idempotent(gen):
    _register_patient(gen)
    apply_plan(gen, build_plan(gen))
    # the churn guard: re-planning an unchanged registry must produce NOTHING,
    # not a stream of redundant GRANT/POLICY statements.
    assert build_plan(gen).is_noop


def test_flipping_a_column_to_pii_revokes_general_access(gen):
    ot = _register_patient(gen)
    apply_plan(gen, build_plan(gen))
    gen.execute("INSERT INTO patient (mrn, full_name, dob) VALUES ('M2','Bob','1985-05-05')")

    # mrn starts readable by app_read
    assert _as_role(gen, "app_read", "SELECT mrn FROM patient")[0]["mrn"] == "M2"

    # reclassify mrn as PII in the registry
    gen.execute("UPDATE property SET pii_flag = true WHERE object_type_id=%s AND api_name='mrn'", (ot,))
    plan = build_plan(gen)
    assert any(
        c.kind == "revoke_select" and c.detail["role"] == "app_read" and "mrn" in c.detail["columns"]
        for c in plan.changes
    )
    apply_plan(gen, plan)

    # app_read can no longer read mrn
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        _as_role(gen, "app_read", "SELECT mrn FROM patient")
    # but app_pii still can
    assert _as_role(gen, "app_pii", "SELECT mrn FROM patient")[0]["mrn"] == "M2"
