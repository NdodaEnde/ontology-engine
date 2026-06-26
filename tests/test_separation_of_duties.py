"""Invariant 4: proposer != approver, and the approver must hold the role.

This is the separation that makes the PA-or-pharmacist validation model
legitimate rather than theatre. Enforced generically in core."""

import pytest

from ontology_engine import proposals
from ontology_engine.errors import NotAuthorized, SeparationOfDuties


def _propose(conn, po):
    return proposals.propose(
        conn, "set_po_status",
        {"po_id": str(po["id"]), "new_status": "reconciled"}, "alice",
    )


def test_proposer_cannot_approve_own_proposal(conn, make_po):
    # bob proposes AND holds the approver role, so the ONLY thing that can block
    # bob approving is separation of duties — not a missing role. This isolates
    # the invariant: a green here cannot be a false pass from NotAuthorized.
    po = make_po()
    pid = proposals.propose(
        conn, "set_po_status",
        {"po_id": str(po["id"]), "new_status": "reconciled"}, "bob",
    )
    with pytest.raises(SeparationOfDuties):
        proposals.approve(conn, pid, "bob")       # bob proposed it, bob holds 'approver'
    assert conn.execute(
        "SELECT status FROM proposal WHERE id = %s", (pid,)
    ).fetchone()["status"] == "pending"


def test_approver_must_hold_required_role(conn, make_po):
    po = make_po()
    pid = _propose(conn, po)
    with pytest.raises(NotAuthorized):
        proposals.approve(conn, pid, "carol")     # carol has no approver role
    assert conn.execute(
        "SELECT status FROM proposal WHERE id = %s", (pid,)
    ).fetchone()["status"] == "pending"


def test_authorized_distinct_approver_succeeds(conn, make_po):
    po = make_po()
    pid = _propose(conn, po)
    inv = proposals.approve(conn, pid, "bob")      # bob != alice, holds approver
    assert inv is not None
    assert conn.execute(
        "SELECT status FROM purchase_order WHERE id = %s", (po["id"],)
    ).fetchone()["status"] == "reconciled"


def test_rejection_is_recorded_with_no_audit_row(conn, make_po):
    po = make_po()
    pid = _propose(conn, po)
    proposals.reject(conn, pid, "bob", "not warranted")

    pr = conn.execute(
        "SELECT status, decision_note, resulting_invocation_id FROM proposal WHERE id = %s",
        (pid,),
    ).fetchone()
    assert pr["status"] == "rejected"
    assert pr["decision_note"] == "not warranted"
    assert pr["resulting_invocation_id"] is None

    # The decision happened, but no mutation did: no audit row for the rejected
    # action (create_po's setup row is legitimate), PO untouched.
    assert conn.execute(
        "SELECT count(*) AS n FROM audit_log WHERE action_api_name = 'set_po_status'"
    ).fetchone()["n"] == 0
    assert conn.execute(
        "SELECT status FROM purchase_order WHERE id = %s", (po["id"],)
    ).fetchone()["status"] == "open"
