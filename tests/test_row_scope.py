"""Row-level scoping: a ward manager sees their ward because the DATABASE says
so, not because an API remembered a WHERE clause.

The declaration is `object_type.row_scope_column`; the authority is
`row_scope_grant` (username, object_type, scope_value), with '*' as the
declared everything-grant. The generated policy admits a row to the app roles
only where the acting user — carried as the transaction-local app.actor GUC —
holds a grant covering that row's scope value. Everything here tries to see
rows it was not granted.
"""

import json

import pytest
from fastapi.testclient import TestClient
from psycopg.rows import dict_row

from ontology_engine.generator import apply_plan, build_plan
from ontology_engine.generator.errors import InvalidScopeColumn
from ontology_engine.runtime.app import app

client = TestClient(app)


def _grant(conn, username, object_type, scope_value):
    conn.execute(
        "INSERT INTO row_scope_grant (username, object_type, scope_value) "
        "VALUES (%s,%s,%s) ON CONFLICT DO NOTHING",
        (username, object_type, scope_value))


@pytest.fixture
def wards(gen):
    """Two wards of cases, scoped by ward_code; and an UNSCOPED type beside
    them proving scoping is opt-in per declaration, not a global mode."""
    gen.execute(
        "INSERT INTO object_type (api_name, backing_table, row_scope_column) "
        "VALUES ('case','gadget','ward_code')")
    ot = gen.execute("SELECT id FROM object_type WHERE api_name='case'").fetchone()["id"]
    for name, dtype, pii in (("case_no", "text", False), ("ward_code", "text", False),
                             ("diagnosis", "text", True)):
        gen.execute("INSERT INTO property (object_type_id, api_name, data_type, pii_flag) "
                    "VALUES (%s,%s,%s,%s)", (ot, name, dtype, pii))
    gen.execute(
        "INSERT INTO object_type (api_name, backing_table) VALUES ('notice','widget')")
    nt = gen.execute("SELECT id FROM object_type WHERE api_name='notice'").fetchone()["id"]
    gen.execute("INSERT INTO property (object_type_id, api_name, data_type) "
                "VALUES (%s,'title','text')", (nt,))
    apply_plan(gen, build_plan(gen))

    for case_no, ward in (("C1", "W1"), ("C2", "W1"), ("C3", "W2")):
        gen.execute("INSERT INTO gadget (case_no, ward_code, diagnosis) "
                    "VALUES (%s,%s,'flu')", (case_no, ward))
    gen.execute("INSERT INTO widget (title) VALUES ('open day')")
    return gen


def _select_as(conn, role, actor, query):
    with conn.transaction():
        cur = conn.cursor(row_factory=dict_row)
        if actor is not None:
            cur.execute("SELECT set_config('app.actor', %s, true)", (actor,))
        cur.execute(f"SET LOCAL ROLE {role}")
        cur.execute(query)
        return cur.fetchall()


# ── the policy, straight against the database ────────────────────────────────
def test_a_granted_actor_sees_only_their_ward(wards, conn):
    _grant(conn, "alice", "case", "W1")
    rows = _select_as(conn, "app_read", "alice", "SELECT case_no FROM gadget")
    assert {r["case_no"] for r in rows} == {"C1", "C2"}


def test_no_grant_means_no_rows(wards, conn):
    """carol exists and is authenticated — and holds nothing. Scoping fails
    closed: an empty grant set is an empty ward round, not the whole hospital."""
    rows = _select_as(conn, "app_read", "carol", "SELECT case_no FROM gadget")
    assert rows == []


def test_no_actor_context_means_no_rows(wards, conn):
    """A read path that forgot to set app.actor gets NOTHING from a scoped
    table — the failure mode of forgetting is invisibility, never a leak."""
    rows = _select_as(conn, "app_read", None, "SELECT case_no FROM gadget")
    assert rows == []


def test_the_wildcard_is_the_declared_everything_grant(wards, conn):
    _grant(conn, "bob", "case", "*")
    rows = _select_as(conn, "app_read", "bob", "SELECT case_no FROM gadget")
    assert len(rows) == 3


def test_pii_clearance_does_not_widen_rows(wards, conn):
    """Column clearance and row scope are orthogonal: app_pii with a W1 grant
    reads the masked column, and still only W1's rows."""
    _grant(conn, "alice", "case", "W1")
    rows = _select_as(conn, "app_pii", "alice",
                      "SELECT case_no, diagnosis FROM gadget")
    assert {r["case_no"] for r in rows} == {"C1", "C2"}
    assert rows[0]["diagnosis"] == "flu"


def test_unscoped_types_are_untouched(wards, conn):
    rows = _select_as(conn, "app_read", "carol", "SELECT title FROM widget")
    assert [r["title"] for r in rows] == ["open day"]


# ── through the HTTP surface ─────────────────────────────────────────────────
def test_http_reads_carry_the_callers_scope(wards, conn, bearer):
    _grant(conn, "alice", "case", "W1")
    _grant(conn, "bob", "case", "*")

    mine = client.get("/objects/case", headers=bearer("alice")).json()["data"]
    assert {r["case_no"] for r in mine} == {"C1", "C2"}

    theirs = client.get("/objects/case", headers=bearer("bob")).json()["data"]
    assert len(theirs) == 3

    nothing = client.get("/objects/case", headers=bearer("carol")).json()["data"]
    assert nothing == []


# ── the generator round-trip ─────────────────────────────────────────────────
def test_flipping_the_declaration_is_an_ordinary_rerun(wards, gen):
    """Scope off: one re-run replaces the scoped policy with the open one and
    everyone sees everything again. Scope back on: the reverse. No manual
    migration, and a settled state re-plans to nothing."""
    assert build_plan(gen).changes == []          # settled

    gen.execute("UPDATE object_type SET row_scope_column = NULL WHERE api_name='case'")
    plan = build_plan(gen)
    kinds = [c.kind for c in plan.changes]
    assert kinds == ["drop_policy", "create_policy"]

    # UN-scoping widens every user's row visibility — a disclosure change, so
    # it rides the destructive gate: a routine apply refuses it.
    from ontology_engine.generator.errors import DestructiveChangeBlocked
    with pytest.raises(DestructiveChangeBlocked):
        apply_plan(gen, plan)
    apply_plan(gen, plan, allow_destructive=True)
    rows = _select_as(gen, "app_read", "carol", "SELECT case_no FROM gadget")
    assert len(rows) == 3                         # open again

    gen.execute("UPDATE object_type SET row_scope_column = 'ward_code' "
                "WHERE api_name='case'")
    apply_plan(gen, build_plan(gen))
    assert _select_as(gen, "app_read", "carol", "SELECT case_no FROM gadget") == []
    assert build_plan(gen).changes == []          # settled again


def test_a_scope_column_that_does_not_exist_is_refused_at_planning(gen):
    gen.execute(
        "INSERT INTO object_type (api_name, backing_table, row_scope_column) "
        "VALUES ('oops','gizmo','no_such_column')")
    with pytest.raises(InvalidScopeColumn, match="no_such_column"):
        build_plan(gen)


# ── the write path is not an app role ────────────────────────────────────────
def test_the_engine_still_mutates_scoped_rows(wards, conn):
    """The action engine runs as the connection user, not an app role — a
    scoped SELECT policy for app roles must not break locking or mutation."""
    from ontology_engine import engine
    from ontology_engine.functions import Mutation, register_function

    # This test's whole point is the ENGINE path, so the action must be
    # ungated regardless of what any other test left on the shared name.
    conn.execute(
        "INSERT INTO action_type (api_name, params_schema, function_ref, "
        "requires_approval, side_effect) VALUES ('close_case', "
        "'{\"type\":\"object\"}', 'close_case', false, 'test') "
        "ON CONFLICT (api_name) DO UPDATE SET requires_approval=false, "
        "approver_role=NULL, params_schema=EXCLUDED.params_schema")

    @register_function("close_case")
    class CloseCase:
        def lock_targets(self, params):
            return [("gadget", "case_no", "C3")]

        def apply(self, cur, locked, params, invocation_id=None, actor=None):
            before = locked[("gadget", "C3")]
            cur.execute("UPDATE gadget SET diagnosis='resolved' "
                        "WHERE case_no='C3' RETURNING *")
            return [Mutation("case", "C3", before=before,
                             after=dict(cur.fetchone()))]

    _grant(conn, "dr.a", "case", "W2")       # C3 is in W2: dr.a must hold it
    engine.execute(conn, "close_case", {}, "dr.a")
    row = conn.execute("SELECT diagnosis FROM gadget WHERE case_no='C3'").fetchone()
    assert row["diagnosis"] == "resolved"


# ── subject access refuses to be quietly incomplete ──────────────────────────
def test_subject_access_refuses_an_actor_who_cannot_see_everything(wards, conn, bearer):
    """Rows RLS hides would simply be MISSING from a report presented as
    complete — so an officer without the universal grant on every scoped type
    is refused loudly, with the blocking types named."""
    from ontology_engine import auth

    case = conn.execute("SELECT id FROM gadget WHERE case_no='C1'").fetchone()["id"]
    r = client.get(f"/privacy/subject/case/{case}",
                   headers=bearer("dr.x", auth.PII_ROLE))
    assert r.status_code == 403
    assert "case" in r.json()["detail"]

    _grant(conn, "dr.x", "case", "*")
    r = client.get(f"/privacy/subject/case/{case}",
                   headers=bearer("dr.x", auth.PII_ROLE))
    assert r.status_code == 200
    assert r.json()["data"]["subject"]["record"]["case_no"] == "C1"


def test_scoping_an_unrelated_type_does_not_block_subject_access(wards, conn, bearer):
    """The completeness guard covers what the report can traverse — the
    subject's type and its linked types — never the whole registry: scoping a
    telemetry table must not 403 patient requests it could never touch."""
    from ontology_engine import auth
    conn.execute("INSERT INTO object_type (api_name, backing_table, row_scope_column) "
                 "VALUES ('sensor','gizmo','ward_code')")
    case = conn.execute("SELECT id FROM gadget WHERE case_no='C1'").fetchone()["id"]
    _grant(conn, "dr.x", "case", "*")           # only the reachable scoped type
    r = client.get(f"/privacy/subject/case/{case}",
                   headers=bearer("dr.x", auth.PII_ROLE))
    assert r.status_code == 200


# ── the governance trail: audit and proposals follow the same scope ──────────
# Found 2026-10-31: the redacting views masked COLUMNS but not ROWS, so a W1
# user could read a W2 case's audit trail and proposals — and a PII-cleared W1
# user read its diagnosis in full from the base table.
def _trail_for(conn, case_no):
    import uuid
    cid = str(conn.execute("SELECT id FROM gadget WHERE case_no=%s", (case_no,)).fetchone()["id"])
    state = json.dumps({"case_no": case_no, "diagnosis": "secret"})
    conn.execute(
        "INSERT INTO audit_log (invocation_id, action_api_name, actor, target_type, "
        "target_id, before_state, after_state, params) "
        "VALUES (%s,'set_po_status','bob','case',%s,%s,%s,'{}')",
        (uuid.uuid4(), cid, state, state))
    conn.execute(
        "INSERT INTO proposal (action_api_name, target_type, target_id, proposed_params, "
        "proposed_by) VALUES ('set_po_status','case',%s,'{}','bob')", (cid,))
    return cid


@pytest.mark.parametrize("roles", [(), ("pii_cleared",)])
def test_the_audit_trail_shows_only_rows_in_the_callers_scope(wards, conn, bearer, roles):
    _grant(conn, "alice", "case", "W1")
    mine, theirs = _trail_for(conn, "C1"), _trail_for(conn, "C3")
    h = bearer("alice", *roles)
    seen = {r["target_id"] for r in client.get("/audit", headers=h).json()["data"]}
    assert mine in seen and theirs not in seen
    r = client.get(f"/audit?target_type=case&target_id={theirs}", headers=h)
    assert r.json()["data"] == []


@pytest.mark.parametrize("roles", [(), ("pii_cleared",)])
def test_proposals_show_only_rows_in_the_callers_scope(wards, conn, bearer, roles):
    _grant(conn, "alice", "case", "W1")
    mine, theirs = _trail_for(conn, "C1"), _trail_for(conn, "C3")
    h = bearer("alice", *roles)
    rows = client.get("/proposals", headers=h).json()["data"]
    assert {r["target_id"] for r in rows if r["target_type"] == "case"} == {mine}
    hidden = conn.execute("SELECT id FROM proposal WHERE target_id=%s", (theirs,)).fetchone()["id"]
    assert client.get(f"/proposals/{hidden}", headers=h).status_code == 404


def test_the_star_grant_sees_the_whole_trail(wards, conn, bearer):
    _grant(conn, "alice", "case", "*")
    ids = {_trail_for(conn, "C1"), _trail_for(conn, "C3")}
    rows = client.get("/audit", headers=bearer("alice", "pii_cleared")).json()["data"]
    assert ids <= {r["target_id"] for r in rows}
    assert any(r["before_state"]["diagnosis"] == "secret" for r in rows)


def test_no_app_role_reads_the_base_governance_tables(wards, conn):
    for role in ("app_read", "app_pii"):
        for table in ("audit_log", "proposal"):
            with pytest.raises(Exception, match="permission denied"):
                _select_as(conn, role, "alice", f"SELECT 1 FROM {table}")


# ── writes follow the scope too (security review, 2026-10-31) ────────────────
# Row scope bound reads only: a W1 user holding an action's role could change a
# W2 case. Every target is now checked AS the actor, under the lock.
def _action(conn, name, gated=False):
    conn.execute(
        "INSERT INTO action_type (api_name, params_schema, function_ref, requires_approval, "
        "approver_role, side_effect) VALUES (%s, '{\"type\":\"object\"}', %s, %s, %s, 'test') "
        "ON CONFLICT (api_name) DO UPDATE SET requires_approval=EXCLUDED.requires_approval, "
        "approver_role=EXCLUDED.approver_role, proposer_role=NULL",
        (name, name, gated, "approver" if gated else None))


def _register_scope_functions():
    from ontology_engine.functions import Mutation, register_function

    @register_function("scope_close")
    class Close:
        def lock_targets(self, params):
            return [("gadget", "case_no", params["case_no"])]

        def apply(self, cur, locked, params, invocation_id=None, actor=None):
            before = locked[("gadget", params["case_no"])]
            cur.execute("UPDATE gadget SET diagnosis='closed' WHERE case_no=%s RETURNING *",
                        (params["case_no"],))
            after = dict(cur.fetchone())
            return [Mutation("case", after["id"], before=before, after=after)]

    @register_function("scope_admit")
    class Admit:
        def lock_targets(self, params):
            return []

        def apply(self, cur, locked, params, invocation_id=None, actor=None):
            cur.execute("INSERT INTO gadget (case_no, ward_code, diagnosis) "
                        "VALUES (%s, %s, 'new') RETURNING *",
                        (params["case_no"], params["ward"]))
            row = dict(cur.fetchone())
            return [Mutation("case", row["id"], before=None, after=row)]

    @register_function("scope_transfer")
    class Transfer:
        def lock_targets(self, params):
            return [("gadget", "case_no", params["case_no"])]

        def apply(self, cur, locked, params, invocation_id=None, actor=None):
            before = locked[("gadget", params["case_no"])]
            cur.execute("UPDATE gadget SET ward_code=%s WHERE case_no=%s RETURNING *",
                        (params["ward"], params["case_no"]))
            after = dict(cur.fetchone())
            return [Mutation("case", after["id"], before=before, after=after)]


@pytest.fixture
def scoped_actions(wards, conn):
    _register_scope_functions()
    for name in ("scope_close", "scope_admit", "scope_transfer"):
        _action(conn, name)
    _grant(conn, "alice", "case", "W1")
    return conn


def test_an_action_on_another_wards_case_is_refused(scoped_actions):
    from ontology_engine import engine
    from ontology_engine.errors import NotAuthorized
    conn = scoped_actions
    with pytest.raises(NotAuthorized, match="outside their row scope"):
        engine.execute(conn, "scope_close", {"case_no": "C3"}, "alice")
    assert conn.execute("SELECT diagnosis FROM gadget WHERE case_no='C3'").fetchone()["diagnosis"] == "flu"
    assert conn.execute("SELECT count(*) AS n FROM audit_log").fetchone()["n"] == 0


def test_an_action_on_your_own_wards_case_runs(scoped_actions):
    from ontology_engine import engine
    engine.execute(scoped_actions, "scope_close", {"case_no": "C1"}, "alice")
    assert scoped_actions.execute(
        "SELECT diagnosis FROM gadget WHERE case_no='C1'").fetchone()["diagnosis"] == "closed"


def test_creating_a_case_in_another_ward_is_refused_and_rolled_back(scoped_actions):
    from ontology_engine import engine
    from ontology_engine.errors import NotAuthorized
    conn = scoped_actions
    with pytest.raises(NotAuthorized):
        engine.execute(conn, "scope_admit", {"case_no": "C9", "ward": "W2"}, "alice")
    assert conn.execute("SELECT count(*) AS n FROM gadget WHERE case_no='C9'").fetchone()["n"] == 0
    engine.execute(conn, "scope_admit", {"case_no": "C8", "ward": "W1"}, "alice")


def test_moving_a_case_out_of_your_ward_is_allowed(scoped_actions):
    """Judged on the row as it was: a W1 nurse transfers her patient to W2."""
    from ontology_engine import engine
    engine.execute(scoped_actions, "scope_transfer", {"case_no": "C1", "ward": "W2"}, "alice")
    assert scoped_actions.execute(
        "SELECT ward_code FROM gadget WHERE case_no='C1'").fetchone()["ward_code"] == "W2"


def test_a_proposal_about_another_wards_case_is_refused(scoped_actions, bearer):
    _action(scoped_actions, "scope_close", gated=True)
    r = client.post("/actions/scope_close", json={"case_no": "C3"}, headers=bearer("alice"))
    assert r.status_code == 403
    assert scoped_actions.execute("SELECT count(*) AS n FROM proposal").fetchone()["n"] == 0


def test_an_approver_outside_the_ward_cannot_execute(scoped_actions, bearer):
    """dr.w2 may propose on C3; bob approves but holds only W1, so the
    execution is refused and the proposal stays pending."""
    conn = scoped_actions
    _action(conn, "scope_close", gated=True)
    _grant(conn, "dr.w2", "case", "W2")
    _grant(conn, "bob", "case", "W1")
    pid = client.post("/actions/scope_close", json={"case_no": "C3"},
                      headers=bearer("dr.w2")).json()["data"]["proposal_id"]
    r = client.post(f"/proposals/{pid}/approve", headers=bearer("bob", "approver"))
    assert r.status_code == 403
    assert conn.execute("SELECT status FROM proposal WHERE id=%s", (pid,)).fetchone()["status"] == "pending"
    _grant(conn, "bob", "case", "W2")
    assert client.post(f"/proposals/{pid}/approve",
                       headers=bearer("bob", "approver")).status_code == 200
