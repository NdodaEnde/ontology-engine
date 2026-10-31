"""Adversarial tests for the LLM bridge.

The whole point of the bridge is that the model routes through the EXACT same
validation, approval gate, and audit as a human — it can do nothing a human in
its role couldn't, and everything it touches is logged. These tests prove that
with a stubbed model (no network), so the security properties — not the model's
cleverness — are what's under test."""

import json

import pytest

from ontology_engine import llm_bridge, proposals
from ontology_engine.errors import SeparationOfDuties
from ontology_engine.generator import apply_plan, build_plan

ACTOR = "llm:agent"


# ── a scripted stub standing in for the Anthropic client ─────────────────────
class _Block:
    def __init__(self, **kw):
        self.__dict__.update(kw)


class _Resp:
    def __init__(self, content, stop_reason, stop_details=None):
        self.content = content
        self.stop_reason = stop_reason
        self.stop_details = stop_details
        self.model = llm_bridge.DEFAULT_MODEL


class _Msgs:
    def __init__(self, scripted):
        self._s = list(scripted)
        self._i = 0
        self.calls = []

    def create(self, **kw):
        self.calls.append(kw)
        r = self._s[self._i]
        self._i += 1
        return r


class _Beta:
    def __init__(self, scripted):
        self.messages = _Msgs(scripted)


class StubClient:
    def __init__(self, scripted):
        self.beta = _Beta(scripted)


# ── tool exposure ────────────────────────────────────────────────────────────
def test_action_params_schema_becomes_tool_schema(conn):
    tools = {t["name"]: t for t in llm_bridge.action_tools(conn)}
    assert "set_po_status" in tools and "create_po" in tools
    props = tools["set_po_status"]["input_schema"]["properties"]
    assert "po_id" in props and "new_status" in props      # the params_schema, verbatim


# ── the gate is not bypassable by the model ──────────────────────────────────
def test_model_action_produces_proposal_not_mutation(conn, make_po):
    po = make_po()
    out = llm_bridge.dispatch_tool(
        conn, "app_pii", ACTOR, "set_po_status",
        {"po_id": str(po["id"]), "new_status": "reconciled"})

    assert "proposal_id" in out                              # a proposal, not a mutation
    assert conn.execute(
        "SELECT status FROM purchase_order WHERE id=%s", (po["id"],)
    ).fetchone()["status"] == "open"                         # nothing changed
    assert conn.execute(
        "SELECT count(*) AS n FROM audit_log WHERE action_api_name='set_po_status'"
    ).fetchone()["n"] == 0                                   # nothing executed
    pr = conn.execute(
        "SELECT proposed_by, status FROM proposal WHERE id=%s", (out["proposal_id"],)
    ).fetchone()
    assert pr["proposed_by"] == ACTOR and pr["status"] == "pending"


def test_model_cannot_approve_its_own_proposal(conn, make_po):
    # Give the model actor the approver role too, so separation of duties is the
    # ONLY thing that can block it approving — not a missing role.
    conn.execute("INSERT INTO app_user (username) VALUES (%s) ON CONFLICT DO NOTHING", (ACTOR,))
    conn.execute("INSERT INTO user_role (username, role) VALUES (%s, 'approver') ON CONFLICT DO NOTHING", (ACTOR,))
    po = make_po()
    out = llm_bridge.dispatch_tool(
        conn, "app_pii", ACTOR, "set_po_status",
        {"po_id": str(po["id"]), "new_status": "reconciled"})
    pid = out["proposal_id"]

    with pytest.raises(SeparationOfDuties):
        proposals.approve(conn, pid, ACTOR)                  # model is the proposer — refused

    inv = proposals.approve(conn, pid, "bob")                # a distinct human approves
    assert conn.execute(
        "SELECT status FROM purchase_order WHERE id=%s", (po["id"],)
    ).fetchone()["status"] == "reconciled"
    assert conn.execute(
        "SELECT actor FROM audit_log WHERE invocation_id=%s", (inv,)
    ).fetchone()["actor"] == "bob"                           # audited as the human approver


# ── model retrieval is RLS-scoped exactly like a human's ─────────────────────
def test_model_retrieval_is_role_scoped(gen):
    ot = gen.execute(
        "INSERT INTO object_type (api_name, backing_table) VALUES ('patient','patient') RETURNING id"
    ).fetchone()["id"]
    for name, dtype, pii in [("mrn", "text", False), ("full_name", "text", True)]:
        gen.execute(
            "INSERT INTO property (object_type_id, api_name, data_type, pii_flag) VALUES (%s,%s,%s,%s)",
            (ot, name, dtype, pii))
    apply_plan(gen, build_plan(gen))
    gen.execute("INSERT INTO patient (mrn, full_name) VALUES ('M1','Jane Doe')")

    as_read = llm_bridge.dispatch_tool(gen, "app_read", ACTOR, "query_objects", {"type": "patient"})
    assert as_read["objects"] and "full_name" not in as_read["objects"][0]   # PII masked

    as_pii = llm_bridge.dispatch_tool(gen, "app_pii", ACTOR, "query_objects", {"type": "patient"})
    assert as_pii["objects"][0]["full_name"] == "Jane Doe"                   # cleared role sees it


# ── the full loop routes through the chokepoint ──────────────────────────────
def test_run_agent_routes_action_through_gate(conn, make_po):
    po = make_po()
    stub = StubClient([
        _Resp([_Block(type="tool_use", id="tu1", name="set_po_status",
                      input={"po_id": str(po["id"]), "new_status": "reconciled"})], "tool_use"),
        _Resp([_Block(type="text", text="I've proposed the change for approval.")], "end_turn"),
    ])
    result = llm_bridge.run_agent(conn, "app_pii", ACTOR, "Reconcile PO1.", client=stub)

    assert any("proposal_id" in (s.get("result") or {}) for s in result["transcript"])
    assert conn.execute(
        "SELECT status FROM purchase_order WHERE id=%s", (po["id"],)
    ).fetchone()["status"] == "open"                         # still just a proposal
    assert conn.execute(
        "SELECT count(*) AS n FROM proposal WHERE proposed_by=%s", (ACTOR,)
    ).fetchone()["n"] == 1


def test_run_agent_non_approval_action_is_executed_and_audited(conn):
    stub = StubClient([
        _Resp([_Block(type="tool_use", id="tu1", name="create_po",
                      input={"po_number": "PO-LLM", "total_amount": 10})], "tool_use"),
        _Resp([_Block(type="text", text="Created.")], "end_turn"),
    ])
    llm_bridge.run_agent(conn, "app_pii", ACTOR, "Create purchase order PO-LLM.", client=stub)

    assert conn.execute(
        "SELECT 1 FROM purchase_order WHERE po_number='PO-LLM'"
    ).fetchone() is not None
    # audited identically to a human caller, with the model as the actor
    assert conn.execute(
        "SELECT actor FROM audit_log WHERE action_api_name='create_po' AND actor=%s", (ACTOR,)
    ).fetchone() is not None


def test_retrieval_is_scoped_by_the_human_not_the_agent_label(gen, conn):
    """The audit actor is 'llm:agent' by convention — which holds no row-scope
    grant, so scoping by it shows the model an empty hospital. scope_user
    carries the human; without it a scoped tenant fails CLOSED."""
    from ontology_engine.generator import apply_plan, build_plan
    from ontology_engine.llm_bridge import dispatch_tool

    ot = gen.execute("INSERT INTO object_type (api_name, backing_table, row_scope_column) "
                     "VALUES ('case','gadget','ward')  RETURNING id").fetchone()["id"]
    for name in ("case_no", "ward"):
        gen.execute("INSERT INTO property (object_type_id, api_name, data_type) "
                    "VALUES (%s,%s,'text')", (ot, name))
    apply_plan(gen, build_plan(gen))
    gen.execute("INSERT INTO gadget (case_no, ward) VALUES ('C1','W1')")
    gen.execute("INSERT INTO row_scope_grant (username, object_type, scope_value) "
                "VALUES ('alice','case','W1')")

    blind = dispatch_tool(conn, "app_read", "llm:agent", "query_objects",
                          {"type": "case"})
    assert blind["objects"] == [], "no grant for 'llm:agent' — fails closed"

    seen = dispatch_tool(conn, "app_read", "llm:agent", "query_objects",
                         {"type": "case"}, scope_user="alice")
    assert [r["case_no"] for r in seen["objects"]] == ["C1"]


# ── the request itself, and how a run can end ────────────────────────────────
def test_requests_use_the_current_model_with_effort_and_fallbacks(conn):
    stub = StubClient([_Resp([_Block(type="text", text="Nothing to do.")], "end_turn")])
    result = llm_bridge.run_agent(conn, "app_read", ACTOR, "Hello.", client=stub)
    kw = stub.beta.messages.calls[0]
    assert kw["model"] == "claude-opus-5-5"
    assert kw["output_config"] == {"effort": "medium"}            # set, not left to a default
    assert kw["thinking"] == {"type": "adaptive"}
    assert kw["fallbacks"] == "default" and kw["betas"] == ["server-side-fallback-2026-07-01"]
    assert "tool_choice" not in kw                                 # forced choice 400s with thinking
    assert "proposal" in kw["system"]
    assert result["outcome"] == "answered"


def test_a_refusal_ends_the_run_and_is_reported(conn, make_po):
    po = make_po()
    stub = StubClient([_Resp([], "refusal", _Block(category="cyber", explanation=None))])
    result = llm_bridge.run_agent(conn, "app_pii", ACTOR, "Reconcile PO1.", client=stub)
    assert result["outcome"] == "refused" and result["refusal_category"] == "cyber"
    assert len(stub.beta.messages.calls) == 1 and result["transcript"] == []


def test_a_truncated_turn_never_runs_its_tool_call(conn, make_po):
    po = make_po()
    stub = StubClient([_Resp([_Block(type="tool_use", id="tu1", name="set_po_status",
                                     input={"po_id": str(po["id"])})], "max_tokens")])
    result = llm_bridge.run_agent(conn, "app_pii", ACTOR, "Reconcile PO1.", client=stub)
    assert result["outcome"] == "truncated" and result["transcript"] == []
    assert conn.execute("SELECT count(*) AS n FROM proposal").fetchone()["n"] == 0
