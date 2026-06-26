"""Invariant 1: the mutation and its audit row commit together or not at all."""

import pytest

from ontology_engine import engine


def _audit_count(conn):
    return conn.execute("SELECT count(*) AS n FROM audit_log").fetchone()["n"]


def test_success_writes_mutation_and_audit_together(conn):
    inv = engine.execute(conn, "create_po", {"po_number": "PO1", "total_amount": 100}, "alice")

    po = conn.execute("SELECT * FROM purchase_order WHERE po_number = 'PO1'").fetchone()
    assert po is not None

    rows = conn.execute(
        "SELECT * FROM audit_log WHERE invocation_id = %s", (inv,)
    ).fetchall()
    assert len(rows) == 1
    a = rows[0]
    assert a["target_type"] == "purchase_order"
    assert a["before_state"] is None                     # a create has no before
    assert a["after_state"]["po_number"] == "PO1"
    assert a["actor"] == "alice"


def test_failure_rolls_back_mutation_and_audit_together(conn, make_po):
    po = make_po()
    before_audit = _audit_count(conn)

    with pytest.raises(RuntimeError):
        engine.execute(conn, "fail_after_mutate", {"po_id": str(po["id"])}, "alice")

    # the in-flight mutation was undone ...
    after = conn.execute(
        "SELECT status FROM purchase_order WHERE id = %s", (po["id"],)
    ).fetchone()
    assert after["status"] == "open"
    # ... and no audit row leaked
    assert _audit_count(conn) == before_audit
