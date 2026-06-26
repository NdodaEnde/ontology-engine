"""Invariant 5: the audit log is append-only, enforced at the DB level."""

import psycopg
import pytest


def test_audit_row_cannot_be_updated(conn, make_po):
    make_po()  # create_po writes one audit row
    row = conn.execute("SELECT id FROM audit_log LIMIT 1").fetchone()
    with pytest.raises(psycopg.errors.RaiseException):
        conn.execute("UPDATE audit_log SET actor = 'tamper' WHERE id = %s", (row["id"],))


def test_audit_row_cannot_be_deleted(conn, make_po):
    make_po()
    row = conn.execute("SELECT id FROM audit_log LIMIT 1").fetchone()
    with pytest.raises(psycopg.errors.RaiseException):
        conn.execute("DELETE FROM audit_log WHERE id = %s", (row["id"],))

    # still there
    assert conn.execute("SELECT count(*) AS n FROM audit_log").fetchone()["n"] == 1


def test_multi_object_action_writes_one_audit_row_per_object(conn, make_po, make_delivery):
    from ontology_engine import proposals

    po = make_po()
    d = make_delivery(po["id"])
    pid = proposals.propose(
        conn, "reconcile_delivery_vs_po",
        {"po_id": str(po["id"]), "delivery_id": str(d["id"])}, "alice",
    )
    inv = proposals.approve(conn, pid, "bob")

    rows = conn.execute(
        "SELECT target_type FROM audit_log WHERE invocation_id = %s ORDER BY target_type", (inv,)
    ).fetchall()
    # one row per affected object, sharing the invocation_id
    assert [r["target_type"] for r in rows] == ["delivery", "purchase_order"]
