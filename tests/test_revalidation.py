"""Invariant 3: params are re-validated against CURRENT state at approval time.

A proposal is valid when made, but the world moves before it is approved. The
approve path re-validates under the lock and refuses if state changed — and
because approval and execution share one transaction, the proposal stays
pending (retryable), with nothing mutated and no audit row."""

import pytest

from ontology_engine import proposals
from ontology_engine.errors import RevalidationError


def test_revalidation_blocks_stale_approval(conn, make_po):
    po = make_po()
    pid = proposals.propose(
        conn, "set_po_status",
        {"po_id": str(po["id"]), "new_status": "reconciled"}, "alice",
    )

    # The world moves: the PO is cancelled after the proposal was made.
    conn.execute("UPDATE purchase_order SET status = 'cancelled' WHERE id = %s", (po["id"],))

    with pytest.raises(RevalidationError):
        proposals.approve(conn, pid, "bob")

    # Proposal stays pending (the approval flip rolled back with the failed run).
    pr = conn.execute(
        "SELECT status, decided_by FROM proposal WHERE id = %s", (pid,)
    ).fetchone()
    assert pr["status"] == "pending"
    assert pr["decided_by"] is None

    # The failed approval mutated and audited nothing. Scope to the action under
    # test: the create_po that set up the PO legitimately has its own audit row.
    assert conn.execute(
        "SELECT count(*) AS n FROM audit_log WHERE action_api_name = 'set_po_status'"
    ).fetchone()["n"] == 0
    assert conn.execute(
        "SELECT status FROM purchase_order WHERE id = %s", (po["id"],)
    ).fetchone()["status"] == "cancelled"
