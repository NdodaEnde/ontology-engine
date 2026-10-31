"""Declarative views — screens as registry rows.

Two claims under test. DECLARATION: a bad view is one loud sentence at declare
time (unknown type, unknown property, a board without its lane column), never
a broken screen at the client. GOVERNANCE BY CONSTRUCTION: the view endpoints
serve metadata only, so nothing a view declares can widen what its viewer may
see — the masked column arrives annotated as pii, and the data itself still
flows through the role-scoped object reads.
"""

import pytest
from fastapi.testclient import TestClient

from ontology_engine import views
from ontology_engine.runtime.app import app

client = TestClient(app)


@pytest.fixture
def registry(gen):
    """One object type with a pii column, one action to bind."""
    ot = gen.execute("INSERT INTO object_type (api_name, backing_table) "
                     "VALUES ('case','gadget') RETURNING id").fetchone()["id"]
    for name, dtype, pii in (("case_no", "text", False), ("opened_at", "timestamp", False),
                             ("ward", "text", False), ("diagnosis", "text", True)):
        gen.execute("INSERT INTO property (object_type_id, api_name, data_type, pii_flag) "
                    "VALUES (%s,%s,%s,%s)", (ot, name, dtype, pii))
    # DO UPDATE, not DO NOTHING: an action row named the same in another test
    # file must not hand this fixture a stale governance posture.
    gen.execute("INSERT INTO action_type (api_name, params_schema, function_ref, "
                "requires_approval, side_effect) VALUES ('close_case','{}','close_case',"
                "false,'test') ON CONFLICT (api_name) DO UPDATE SET "
                "requires_approval=false, approver_role=NULL, "
                "params_schema=EXCLUDED.params_schema")
    return gen


PANEL = {"object_type": "case", "columns": ["case_no", "ward", "diagnosis"],
         "filters": {"ward": None}, "actions": [("close_case", "Close")]}


def test_declare_read_round_trip_with_pii_annotation(registry, gen):
    views.declare_view(gen, "cases", "Open cases", "queue", [dict(PANEL)])
    v = views.get_view(gen, "cases")
    assert v["layout"] == "queue"
    (panel,) = v["panels"]
    assert [c["property"] for c in panel["columns"]] == ["case_no", "ward", "diagnosis"]
    by_prop = {c["property"]: c for c in panel["columns"]}
    assert by_prop["diagnosis"]["pii"] is True, \
        "the console must know a column is masked POLICY, not absent data"
    assert by_prop["case_no"]["pii"] is False
    assert panel["actions"] == [{"action_api_name": "close_case", "label": "Close"}]


def test_redeclaring_replaces_wholesale(registry, gen):
    views.declare_view(gen, "cases", "Open cases", "queue", [dict(PANEL)])
    slim = {"object_type": "case", "columns": ["case_no"]}
    views.declare_view(gen, "cases", "Cases", "queue", [slim])
    v = views.get_view(gen, "cases")
    assert v["title"] == "Cases"
    assert [c["property"] for c in v["panels"][0]["columns"]] == ["case_no"]
    assert v["panels"][0]["actions"] == []


@pytest.mark.parametrize("mutation, complaint", [
    ({"object_type": "no_such_type"}, "not in the registry"),
    ({"columns": ["case_no", "typo"]}, "not a property"),
    ({"columns": []}, "no columns"),
    ({"filters": {"typo": None}}, "not a property"),
    ({"actions": ["no_such_action"]}, "not in the registry"),
])
def test_a_bad_declaration_is_one_loud_sentence(registry, gen, mutation, complaint):
    panel = {**PANEL, **mutation}
    with pytest.raises(views.InvalidView, match=complaint):
        views.declare_view(gen, "bad", "Bad", "queue", [panel])


def test_a_layout_missing_its_rendering_column_is_refused(registry, gen):
    with pytest.raises(views.InvalidView, match="group_by"):
        views.declare_view(gen, "b", "B", "board", [dict(PANEL)])
    with pytest.raises(views.InvalidView, match="time_column"):
        views.declare_view(gen, "t", "T", "timeline", [dict(PANEL)])
    # and with the column declared, both are legal
    views.declare_view(gen, "b", "B", "board",
                       [{**PANEL, "group_by": "ward"}])
    views.declare_view(gen, "t", "T", "timeline",
                       [{**PANEL, "time_column": "opened_at"}])


def test_http_surface_requires_auth_and_serves_the_definition(registry, gen, bearer):
    views.declare_view(gen, "cases", "Open cases", "queue", [dict(PANEL)])

    assert client.get("/views").status_code == 401, "metadata is still tenant data"

    listed = client.get("/views", headers=bearer("alice")).json()["data"]
    assert [v["api_name"] for v in listed] == ["cases"]

    v = client.get("/views/cases", headers=bearer("alice")).json()["data"]
    assert v["panels"][0]["object_type"] == "case"

    assert client.get("/views/nope", headers=bearer("alice")).status_code == 404


def test_healthcare_pack_ships_its_screens(gen):
    """The Phase 2 exit-gate seed: loading the pack declares working screens —
    nobody builds an app first."""
    from packs.healthcare import pack
    pack.load(gen)
    declared = {v["api_name"]: v for v in views.list_views(gen)}
    assert {"admissions", "service_board"} <= set(declared)

    admissions = views.get_view(gen, "admissions")
    assert admissions["layout"] == "timeline"
    assert admissions["panels"][0]["time_column"] == "admitted_at"
    board = views.get_view(gen, "service_board")
    assert board["panels"][0]["group_by"] == "discipline"
    # the POPIA posture, visible: nothing on either screen is personal
    for view in (admissions, board):
        assert all(not c["pii"] for p in view["panels"] for c in p["columns"])


def test_a_bound_actions_button_path_end_to_end(registry, gen, bearer):
    """2b minus the browser: the console renders a button from view_action,
    generates the form from /actions' params_schema, and POSTs. Prove the
    server side of that path — the catalogue carries the schema and posture
    the form is generated from, and the POST lands in the approval gate."""
    gen.execute("UPDATE action_type SET requires_approval = true, "
                "approver_role = 'approver', params_schema = %s "
                "WHERE api_name = 'close_case'",
                ('{"type":"object","properties":{"case_no":{"type":"string"}},'
                 '"required":["case_no"],"additionalProperties":false}',))
    views.declare_view(gen, "cases", "Open cases", "queue", [dict(PANEL)])

    # the definition names the binding…
    v = client.get("/views/cases", headers=bearer("alice")).json()["data"]
    assert v["panels"][0]["actions"][0]["action_api_name"] == "close_case"

    # …the catalogue carries what the form is generated FROM…
    catalogue = {a["api_name"]: a for a in
                 client.get("/actions", headers=bearer("alice")).json()["data"]}
    assert catalogue["close_case"]["params_schema"]["required"] == ["case_no"]
    assert catalogue["close_case"]["requires_approval"] is True

    # …and the button's POST lands in the gate, mutating nothing yet.
    r = client.post("/actions/close_case", json={"case_no": "C9"},
                    headers=bearer("alice"))
    assert r.status_code == 202
    assert "proposal_id" in r.json()["data"]
    assert "invocation_id" not in r.json()["data"]


# ── 2c: saved views — ownership and visibility ───────────────────────────────
def test_a_user_saves_a_private_view_and_only_they_see_it(registry, gen, bearer):
    body = {"api_name": "my_cases", "title": "My cases", "layout": "queue",
            "panels": [{"object_type": "case", "columns": ["case_no"]}]}
    r = client.post("/views", json=body, headers=bearer("alice"))
    assert r.status_code == 201
    assert r.json()["data"]["visibility"] == "private"

    mine = [v["api_name"] for v in
            client.get("/views", headers=bearer("alice")).json()["data"]]
    assert "my_cases" in mine
    theirs = [v["api_name"] for v in
              client.get("/views", headers=bearer("bob")).json()["data"]]
    assert "my_cases" not in theirs
    # and fetching it directly answers exactly like a view that does not exist
    assert client.get("/views/my_cases", headers=bearer("bob")).status_code == 404


def test_sharing_a_view_shares_the_screen_not_a_privilege(registry, gen, bearer):
    body = {"api_name": "my_team_cases", "title": "Team cases", "layout": "queue",
            "visibility": "shared",
            "panels": [{"object_type": "case", "columns": ["case_no", "diagnosis"]}]}
    client.post("/views", json=body, headers=bearer("alice"))
    v = client.get("/views/my_team_cases", headers=bearer("bob")).json()["data"]
    assert v["owner"] == "alice"
    # bob receives the DECLARATION; the pii column arrives flagged, and the
    # data behind it still flows through bob's own role-scoped reads
    assert any(c["pii"] for c in v["panels"][0]["columns"])


def test_a_name_someone_else_owns_is_refused(registry, gen, bearer):
    body = {"api_name": "my_first", "title": "Mine", "layout": "queue",
            "panels": [{"object_type": "case", "columns": ["case_no"]}]}
    assert client.post("/views", json=body,
                       headers=bearer("alice")).status_code == 201
    body["title"] = "No, mine"
    r = client.post("/views", json=body, headers=bearer("bob"))
    assert r.status_code == 403
    assert "alice" not in r.json()["detail"], \
        "a refusal must not disclose a private view's owner"

    # the pack namespace cannot even be aimed at: a user name outside my_ is
    # refused before ownership is a question, so a squatted name can never
    # abort a future pack.load()
    views.declare_view(gen, "packview", "Pack view", "queue",
                       [{"object_type": "case", "columns": ["case_no"]}])
    body["api_name"] = "packview"
    r = client.post("/views", json=body, headers=bearer("bob"))
    assert r.status_code == 400 and "my_" in r.json()["detail"]
    assert client.delete("/views/packview",
                         headers=bearer("alice")).status_code == 403


def test_delete_is_owner_only_and_a_missing_view_is_404(registry, gen, bearer):
    body = {"api_name": "my_ephemeral", "title": "E", "layout": "queue",
            "panels": [{"object_type": "case", "columns": ["case_no"]}]}
    client.post("/views", json=body, headers=bearer("alice"))
    # bob probing alice's PRIVATE view gets 404, not 403 — a delete probe is
    # not owed the existence any more than a GET is
    assert client.delete("/views/my_ephemeral",
                         headers=bearer("bob")).status_code == 404
    assert client.delete("/views/my_ephemeral",
                         headers=bearer("alice")).status_code == 204
    assert client.delete("/views/my_ephemeral",
                         headers=bearer("alice")).status_code == 404


def test_a_saved_view_is_validated_like_a_packs(registry, gen, bearer):
    """The same declare-time validation guards the API path — a user cannot
    save a screen that could not draw itself."""
    body = {"api_name": "my_broken", "title": "B", "layout": "board",
            "panels": [{"object_type": "case", "columns": ["case_no"]}]}
    r = client.post("/views", json=body, headers=bearer("alice"))
    assert r.status_code == 400 and "group_by" in r.json()["detail"]


# ── 2d: declared charts — the aggregate is governed like the rows ────────────
@pytest.fixture
def charted(registry, gen):
    from ontology_engine.generator import apply_plan, build_plan
    apply_plan(gen, build_plan(gen))
    for case_no, ward, diagnosis in (("C1", "W1", "flu"), ("C2", "W1", "flu"),
                                     ("C3", "W2", "burns")):
        gen.execute("INSERT INTO gadget (case_no, ward, diagnosis, opened_at) "
                    "VALUES (%s,%s,%s, now())", (case_no, ward, diagnosis))
    return gen


def test_aggregate_counts_by_dimension(charted, bearer):
    r = client.get("/objects/case/aggregate?group_by=ward",
                   headers=bearer("alice")).json()["data"]
    assert {(p["key"], p["value"]) for p in r} == {("W1", 2), ("W2", 1)}


def test_aggregating_on_a_masked_column_is_a_refusal_not_a_leak(charted, bearer):
    """Per-value counts of a masked column are a disclosure — 'how many of
    each diagnosis' reveals the diagnoses. The database refuses; the cleared
    role gets its answer."""
    from ontology_engine import auth
    r = client.get("/objects/case/aggregate?group_by=diagnosis",
                   headers=bearer("alice"))
    assert r.status_code == 403

    cleared = client.get("/objects/case/aggregate?group_by=diagnosis",
                         headers=bearer("dr.x", auth.PII_ROLE)).json()["data"]
    assert {(p["key"], p["value"]) for p in cleared} == {("flu", 2), ("burns", 1)}


def test_a_chart_counts_only_the_rows_its_viewer_may_see(charted, gen, bearer):
    """Row scoping applies to aggregates exactly as to rows: scope the type,
    and alice's chart of HER ward shows one lane of the hospital, not all."""
    gen.execute("UPDATE object_type SET row_scope_column='ward' WHERE api_name='case'")
    from ontology_engine.generator import apply_plan, build_plan
    apply_plan(gen, build_plan(gen))
    gen.execute("INSERT INTO row_scope_grant (username, object_type, scope_value) "
                "VALUES ('alice','case','W1')")

    r = client.get("/objects/case/aggregate?group_by=ward",
                   headers=bearer("alice")).json()["data"]
    assert {(p["key"], p["value"]) for p in r} == {("W1", 2)}, \
        "W2 must not appear — not even as a count"


def test_chart_declaration_is_validated_like_everything_else(registry, gen):
    base = {"object_type": "case", "columns": ["case_no"]}
    with pytest.raises(views.InvalidView, match="kind"):
        views.declare_view(gen, "c1", "C", "queue",
                           [{**base, "chart": {"kind": "pie", "dimension": "ward"}}])
    with pytest.raises(views.InvalidView, match="not a property"):
        views.declare_view(gen, "c2", "C", "queue",
                           [{**base, "chart": {"kind": "bar", "dimension": "typo"}}])
    with pytest.raises(views.InvalidView, match="TIME"):
        views.declare_view(gen, "c3", "C", "queue",
                           [{**base, "chart": {"kind": "line", "dimension": "ward"}}])
    with pytest.raises(views.InvalidView, match="bucket"):
        views.declare_view(gen, "c4", "C", "queue",
                           [{**base, "chart": {"kind": "bar", "dimension": "ward",
                                               "bucket": "day"}}])
    # a chart-only panel needs no columns; the definition round-trips
    views.declare_view(gen, "ok", "OK", "queue",
                       [{"object_type": "case",
                         "chart": {"kind": "line", "dimension": "opened_at",
                                   "agg": "count", "bucket": "day"}}])
    chart = views.get_view(gen, "ok")["panels"][0]["chart"]
    assert chart == {"kind": "line", "dimension": "opened_at", "agg": "count",
                     "value": None, "bucket": "day"}


def test_healthcare_ships_the_volume_chart(gen):
    from packs.healthcare import pack
    pack.load(gen)
    v = views.get_view(gen, "admission_volume")
    assert v["panels"][0]["chart"]["dimension"] == "admitted_at"
    assert v["panels"][0]["chart"]["bucket"] == "day"


# ── the Phase 2 exit gate, as one test ───────────────────────────────────────
def test_the_phase_2_exit_gate(charted, gen, bearer):
    """The roadmap's sentence, verbatim: 'a hospital analyst who has never
    seen the source builds a working ward-occupancy screen — filter, chart,
    action button — and it obeys row-level security and the approval gate
    without anyone writing Python.'

    alice is that analyst: app_read, ward-scoped, armed with nothing but the
    HTTP API the editor drives."""
    from ontology_engine.generator import apply_plan, build_plan

    # the deployment scoped the type; alice holds one ward
    gen.execute("UPDATE object_type SET row_scope_column='ward' WHERE api_name='case'")
    apply_plan(gen, build_plan(gen))
    gen.execute("INSERT INTO row_scope_grant (username, object_type, scope_value) "
                "VALUES ('alice','case','W1')")
    gen.execute("UPDATE action_type SET requires_approval=true, "
                "approver_role='approver' WHERE api_name='close_case'")

    # alice BUILDS the screen — the editor's exact POST, no Python anywhere
    r = client.post("/views", json={
        "api_name": "my_ward", "title": "My ward", "layout": "board",
        "panels": [{
            "object_type": "case", "group_by": "ward",
            "columns": ["case_no", "ward"],
            "filters": {"ward": None},
            "chart": {"kind": "bar", "dimension": "ward", "agg": "count"},
            "actions": [("close_case", "Close")],
        }]}, headers=bearer("alice"))
    assert r.status_code == 201

    # …and USES it: the rows are her ward, not the hospital
    rows = client.get("/objects/case", headers=bearer("alice")).json()["data"]
    assert {row["case_no"] for row in rows} == {"C1", "C2"}

    # the chart is her ward too — other wards absent even as counts
    chart = client.get("/objects/case/aggregate?group_by=ward",
                       headers=bearer("alice")).json()["data"]
    assert {(p["key"], p["value"]) for p in chart} == {("W1", 2)}

    # and the button lands in the approval gate, mutating nothing — on a case
    # in her ward. (Registered here: the function's targets decide the row
    # scope check, so the test must not inherit another file's close_case.)
    from ontology_engine.functions import register_function

    @register_function("close_case")
    class CloseOwnWardCase:
        def lock_targets(self, params):
            return [("gadget", "case_no", "C1")]

        def apply(self, cur, locked, params, invocation_id=None, actor=None):
            return []

    hit = client.post("/actions/close_case", json={},
                      headers=bearer("alice")).json()["data"]
    assert "proposal_id" in hit and "invocation_id" not in hit


def test_a_chart_without_a_dimension_is_one_loud_sentence(registry, gen):
    """require() skips None, so absence needs its own refusal — otherwise the
    INSERT dies on the CHECK constraint as an unmapped 500."""
    with pytest.raises(views.InvalidView, match="dimension"):
        views.declare_view(gen, "my_c", "C", "queue",
                           [{"object_type": "case", "columns": ["case_no"],
                             "chart": {"kind": "bar"}}])
