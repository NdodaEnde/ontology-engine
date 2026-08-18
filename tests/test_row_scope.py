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
