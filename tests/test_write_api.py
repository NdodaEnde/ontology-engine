"""Adversarial tests for the write-through API and action-level authorization.

Two headline invariants:

  1. A gated action reached over HTTP mutates NOTHING. It produces a proposal and
     stops. This is the property that makes the platform safe to put in front of
     a clinician or an LLM — the surface cannot be tricked into writing.

  2. Every governance rule enforced in core still holds when the caller is HTTP
     rather than Python: proposer authorization, approver role, separation of
     duties, exactly-once. The API must be a thin skin over the gate, never a
     second implementation of it.
"""

import pytest
from fastapi.testclient import TestClient

from ontology_engine import auth
from ontology_engine.runtime.app import app

client = TestClient(app)


def _hdr(username):
    """Identity only. Authority is whatever user_role grants that name — which
    is why granting a role mid-test takes effect on the very next call."""
    return {"Authorization": "Bearer " + auth.issue_token(username)}

# Identities as the API now sees them: a signed token, not a claimed header.
# The roles here mirror what conftest granted in the database, because a token
# is only ever minted from real grants at login.
ALICE = _hdr("alice")                 # proposer; no roles
BOB = _hdr("bob")                     # conftest grants it 'approver'
CAROL = _hdr("carol")                 # no roles at all


def _post(path, body=None, headers=None):
    return client.post(path, json=body if body is not None else {}, headers=headers or {})


def _po(conn, po_number="PO1"):
    return conn.execute(
        "SELECT * FROM purchase_order WHERE po_number = %s", (po_number,)
    ).fetchone()


# ── the ungated path ─────────────────────────────────────────────────────────
def test_ungated_action_executes_and_audits(conn):
    r = _post("/actions/create_po", {"po_number": "PO1", "total_amount": 100}, ALICE)
    assert r.status_code == 202
    invocation_id = r.json()["data"]["invocation_id"]

    assert _po(conn)["total_amount"] == 100
    rows = conn.execute(
        "SELECT * FROM audit_log WHERE invocation_id = %s", (invocation_id,)
    ).fetchall()
    assert len(rows) == 1
    assert rows[0]["actor"] == "alice" and rows[0]["before_state"] is None


# ── the gated path: the headline invariant ───────────────────────────────────
def test_gated_action_over_http_mutates_nothing(conn):
    _post("/actions/create_po", {"po_number": "PO1"}, ALICE)
    po = _po(conn)

    r = _post("/actions/set_po_status", {"po_id": str(po["id"]), "new_status": "cancelled"}, ALICE)
    assert r.status_code == 202
    body = r.json()["data"]
    assert "proposal_id" in body and "invocation_id" not in body

    # nothing moved, and nothing was logged as having moved
    assert _po(conn)["status"] == po["status"]
    assert conn.execute("SELECT count(*) AS n FROM audit_log").fetchone()["n"] == 1  # only create_po


def test_approve_executes_and_links_audit_to_proposal(conn):
    _post("/actions/create_po", {"po_number": "PO1"}, ALICE)
    po = _po(conn)
    pid = _post("/actions/set_po_status",
                {"po_id": str(po["id"]), "new_status": "reconciled"}, ALICE).json()["data"]["proposal_id"]

    r = _post(f"/proposals/{pid}/approve", None, BOB)
    assert r.status_code == 200
    invocation_id = r.json()["data"]["invocation_id"]

    assert _po(conn)["status"] == "reconciled"
    prop = conn.execute("SELECT * FROM proposal WHERE id = %s", (pid,)).fetchone()
    assert prop["status"] == "approved" and prop["decided_by"] == "bob"
    assert str(prop["resulting_invocation_id"]) == invocation_id
    # the mutation is attributed to the APPROVER, who authorised it
    audit = conn.execute(
        "SELECT * FROM audit_log WHERE invocation_id = %s", (invocation_id,)
    ).fetchone()
    assert audit["actor"] == "bob"


# ── governance rules survive the HTTP boundary ───────────────────────────────
def test_proposer_cannot_approve_own_proposal(conn):
    _post("/actions/create_po", {"po_number": "PO1"}, ALICE)
    po = _po(conn)
    pid = _post("/actions/set_po_status",
                {"po_id": str(po["id"]), "new_status": "cancelled"}, ALICE).json()["data"]["proposal_id"]

    assert _post(f"/proposals/{pid}/approve", None, ALICE).status_code == 403
    assert _po(conn)["status"] != "cancelled"


def test_approver_without_the_declared_role_is_forbidden(conn):
    _post("/actions/create_po", {"po_number": "PO1"}, ALICE)
    po = _po(conn)
    pid = _post("/actions/set_po_status",
                {"po_id": str(po["id"]), "new_status": "cancelled"}, ALICE).json()["data"]["proposal_id"]

    # carol is not the proposer, but holds no 'approver' role
    assert _post(f"/proposals/{pid}/approve", None, CAROL).status_code == 403
    assert _po(conn)["status"] != "cancelled"


def test_double_approve_is_conflict_not_double_execution(conn):
    _post("/actions/create_po", {"po_number": "PO1"}, ALICE)
    po = _po(conn)
    pid = _post("/actions/set_po_status",
                {"po_id": str(po["id"]), "new_status": "reconciled"}, ALICE).json()["data"]["proposal_id"]

    assert _post(f"/proposals/{pid}/approve", None, BOB).status_code == 200
    assert _post(f"/proposals/{pid}/approve", None, BOB).status_code == 409
    # exactly one mutation, not two
    n = conn.execute(
        "SELECT count(*) AS n FROM audit_log WHERE action_api_name = 'set_po_status'"
    ).fetchone()["n"]
    assert n == 1


# ── rejection: a real decision with no mutation ──────────────────────────────
def test_reject_requires_a_note(conn):
    _post("/actions/create_po", {"po_number": "PO1"}, ALICE)
    po = _po(conn)
    pid = _post("/actions/set_po_status",
                {"po_id": str(po["id"]), "new_status": "cancelled"}, ALICE).json()["data"]["proposal_id"]
    assert _post(f"/proposals/{pid}/reject", {}, BOB).status_code == 400


def test_reject_records_the_decision_with_no_audit_row(conn):
    _post("/actions/create_po", {"po_number": "PO1"}, ALICE)
    po = _po(conn)
    pid = _post("/actions/set_po_status",
                {"po_id": str(po["id"]), "new_status": "cancelled"}, ALICE).json()["data"]["proposal_id"]

    assert _post(f"/proposals/{pid}/reject", {"note": "not clinically indicated"}, BOB).status_code == 200
    prop = conn.execute("SELECT * FROM proposal WHERE id = %s", (pid,)).fetchone()
    assert prop["status"] == "rejected" and prop["decision_note"] == "not clinically indicated"
    # "no audit row" != "nothing happened" — the decision lives in the proposal store
    assert conn.execute(
        "SELECT count(*) AS n FROM audit_log WHERE action_api_name = 'set_po_status'"
    ).fetchone()["n"] == 0


# ── action-level proposer authorization (slice 4) ────────────────────────────
def test_proposer_role_gates_who_may_even_ask(conn):
    conn.execute("UPDATE action_type SET proposer_role = 'clinician' WHERE api_name = 'set_po_status'")
    _post("/actions/create_po", {"po_number": "PO1"}, ALICE)
    po = _po(conn)
    body = {"po_id": str(po["id"]), "new_status": "cancelled"}

    # alice holds no 'clinician' role -> cannot even create the proposal
    assert _post("/actions/set_po_status", body, ALICE).status_code == 403
    assert conn.execute("SELECT count(*) AS n FROM proposal").fetchone()["n"] == 0

    conn.execute("INSERT INTO user_role (username, role) VALUES ('alice','clinician')")
    assert _post("/actions/set_po_status", body, ALICE).status_code == 202


def test_proposer_role_also_gates_direct_execution(conn):
    """An ungated action is still an initiation — it must not be a side door
    around proposer_role just because it skips the approval step."""
    conn.execute("UPDATE action_type SET proposer_role = 'clinician' WHERE api_name = 'create_po'")
    assert _post("/actions/create_po", {"po_number": "PO1"}, ALICE).status_code == 403
    assert conn.execute("SELECT count(*) AS n FROM purchase_order").fetchone()["n"] == 0

    conn.execute("INSERT INTO user_role (username, role) VALUES ('alice','clinician')")
    assert _post("/actions/create_po", {"po_number": "PO1"}, ALICE).status_code == 202


# ── the boring guards that keep the surface honest ───────────────────────────
def test_writes_require_an_actor(conn):
    assert _post("/actions/create_po", {"po_number": "PO1"}).status_code == 401
    assert conn.execute("SELECT count(*) AS n FROM purchase_order").fetchone()["n"] == 0


def test_unknown_action_is_404_and_bad_params_are_400(conn):
    assert _post("/actions/no_such_action", {}, ALICE).status_code == 404
    # po_number is required by the schema
    assert _post("/actions/create_po", {"total_amount": 5}, ALICE).status_code == 400
    # additionalProperties: false
    assert _post("/actions/create_po", {"po_number": "P", "nope": 1}, ALICE).status_code == 400


def test_revalidation_failure_on_approve_is_409_and_leaves_proposal_pending(conn):
    _post("/actions/create_po", {"po_number": "PO1"}, ALICE)
    po = _po(conn)
    pid = _post("/actions/set_po_status",
                {"po_id": str(po["id"]), "new_status": "reconciled"}, ALICE).json()["data"]["proposal_id"]

    # the world moves between propose and approve
    conn.execute("UPDATE purchase_order SET status = 'cancelled' WHERE id = %s", (po["id"],))

    assert _post(f"/proposals/{pid}/approve", None, BOB).status_code == 409
    # the flip rolled back with the execution — still actionable
    assert conn.execute(
        "SELECT status FROM proposal WHERE id = %s", (pid,)
    ).fetchone()["status"] == "pending"


# ── governance reads ─────────────────────────────────────────────────────────
def test_proposal_inbox_filters_by_status(conn):
    _post("/actions/create_po", {"po_number": "PO1"}, ALICE)
    po = _po(conn)
    pid = _post("/actions/set_po_status",
                {"po_id": str(po["id"]), "new_status": "reconciled"}, ALICE).json()["data"]["proposal_id"]

    pending = client.get("/proposals", params={"status": "pending"}, headers=ALICE).json()["data"]
    assert [str(p["id"]) for p in pending] == [pid]

    _post(f"/proposals/{pid}/approve", None, BOB)
    assert client.get("/proposals", params={"status": "pending"}, headers=ALICE).json()["data"] == []
    assert len(client.get("/proposals", params={"status": "approved"}, headers=ALICE).json()["data"]) == 1
    assert client.get("/proposals", params={"status": "bogus"}, headers=ALICE).status_code == 400


def test_audit_trail_answers_what_ever_touched_this_object(conn):
    """The subject-access-request query: everything that happened to one row."""
    _post("/actions/create_po", {"po_number": "PO1"}, ALICE)
    po = _po(conn)
    pid = _post("/actions/set_po_status",
                {"po_id": str(po["id"]), "new_status": "reconciled"}, ALICE).json()["data"]["proposal_id"]
    _post(f"/proposals/{pid}/approve", None, BOB)

    r = client.get("/audit", params={"target_type": "purchase_order", "target_id": str(po["id"])}, headers=ALICE)
    assert r.status_code == 200
    trail = r.json()["data"]
    assert {row["action_api_name"] for row in trail} == {"create_po", "set_po_status"}
    assert {row["actor"] for row in trail} == {"alice", "bob"}
    # partial target filter is rejected rather than silently ignored
    assert client.get("/audit", params={"target_type": "purchase_order"}, headers=ALICE).status_code == 400


def test_multi_object_action_reassembles_under_one_invocation(conn, make_po, make_delivery):
    po = make_po("PO9", 100)
    delivery = make_delivery(po["id"], 100)
    pid = _post("/actions/reconcile_delivery_vs_po",
                {"po_id": str(po["id"]), "delivery_id": str(delivery["id"])},
                ALICE).json()["data"]["proposal_id"]
    invocation_id = _post(f"/proposals/{pid}/approve", None, BOB).json()["data"]["invocation_id"]

    rows = client.get(f"/audit/{invocation_id}", headers=ALICE).json()["data"]
    assert len(rows) == 2
    assert {r["target_type"] for r in rows} == {"purchase_order", "delivery"}


def test_action_catalogue_exposes_governance_posture():
    catalogue = {a["api_name"]: a for a in client.get("/actions", headers=ALICE).json()["data"]}
    assert catalogue["set_po_status"]["requires_approval"] is True
    assert catalogue["set_po_status"]["approver_role"] == "approver"
    assert catalogue["create_po"]["requires_approval"] is False


def test_liveness_is_public_but_says_nothing_about_the_deployment():
    """The load balancer cannot hold a token, so /health is public — and
    therefore must not enumerate what this deployment contains."""
    body = client.get("/health").json()
    assert body == {"status": "ok"}


def test_deployment_inventory_is_behind_auth():
    assert client.get("/health/detail").status_code == 401
    body = client.get("/health/detail", headers=ALICE).json()["data"]
    assert body["status"] == "ok"
    assert "packs" in body and "functions" in body and "warnings" in body


# ── pack loading: found by RUNNING the server, not by the suite ──────────────
# The tests import packs directly via conftest, so every one of them passed
# while the real server had no way to load a pack at all: it accepted and stored
# a proposal, then 500'd at approval time. The mutation half of every gated
# action was dead in production and green in CI.
def test_load_packs_registers_domain_functions():
    from ontology_engine.functions import _REGISTRY
    from ontology_engine.runtime.app import load_packs

    assert load_packs("") == []
    assert load_packs("packs.healthcare.functions") == ["packs.healthcare.functions"]
    assert "prescribe" in _REGISTRY


def test_misconfigured_pack_fails_at_boot_not_at_approval_time():
    """A deployment configured for a pack it cannot import is broken. It must
    refuse to start rather than serve a surface that 500s on the one call that
    matters."""
    from ontology_engine.runtime.app import load_packs
    with pytest.raises(ModuleNotFoundError):
        load_packs("packs.does_not_exist.functions")


def test_unregistered_function_says_the_pack_is_probably_not_imported(conn):
    """The bare name 'prescribe' sends people hunting in the database, where the
    row is present and correct. The message must point at the process."""
    from ontology_engine.errors import UnknownFunction
    from ontology_engine.functions import get_function

    with pytest.raises(UnknownFunction, match="is its pack imported"):
        get_function("no_such_function_anywhere")
