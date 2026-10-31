"""Step 6a: functions on objects — declared, read-only, run as the caller."""

import datetime as dt
import json
import uuid

import pytest
from fastapi.testclient import TestClient

from ontology_engine import llm_bridge, object_functions
from ontology_engine.generator import apply_plan, build_plan
from ontology_engine.ingest.push import push
from ontology_engine.runtime.app import app
from packs.healthcare import clinical, pack, twin
from packs.healthcare.adt_synthetic import generate

from .test_case_finding_engine import _recent_bundle
from .test_healthcare_adt import ADMIT, TRANSFER

client = TestClient(app)


@pytest.fixture
def hospital(gen):
    pack.load(gen)
    apply_plan(gen, build_plan(gen))
    gen.execute("TRUNCATE source_mapping, source_system CASCADE")
    for code in ("WARD3", "ICU"):
        gen.execute("INSERT INTO ward (ward_code) VALUES (%s)", (code,))
    pack.install_adt_source(gen, "his", {})
    push(gen, "his", ADMIT)
    push(gen, "his", TRANSFER)                       # now in ICU, not discharged
    clinical.install_fhir_source(gen, "surgiscan", {})
    push(gen, "surgiscan", json.dumps(_recent_bundle()))
    yield gen
    gen.execute("TRUNCATE source_mapping, source_system CASCADE")


def _ward(conn, code):
    return str(conn.execute("SELECT id FROM ward WHERE ward_code=%s", (code,)).fetchone()["id"])


def _call(name, bearer, object_id=None, params=None, *roles):
    return client.post(f"/functions/{name}", json={"object_id": object_id, "params": params or {}},
                       headers=bearer("alice", *roles))


def test_functions_are_listed_with_their_schemas(hospital, bearer):
    fns = {f["api_name"]: f for f in client.get("/functions", headers=bearer("alice")).json()["data"]}
    assert {"ward_census_now", "ward_whatif", "case_findings"} <= set(fns)
    assert fns["case_findings"]["requires_pii"] is True
    assert "beds" in fns["ward_whatif"]["params_schema"]["required"]


def test_ward_census_now_counts_who_is_there(hospital, bearer):
    r = _call("ward_census_now", bearer, _ward(hospital, "ICU"))
    assert r.status_code == 200, r.text
    assert r.json()["data"]["patients"] == 1
    assert _call("ward_census_now", bearer, _ward(hospital, "WARD3")).json()["data"]["patients"] == 0


def test_ward_whatif_compares_as_a_function(hospital, bearer, monkeypatch):
    start = (dt.datetime.now() - dt.timedelta(days=300)).replace(microsecond=0)
    events, _ = generate(start=start)
    events = [e for e in events if e.occurred_at <= dt.datetime.now()]
    monkeypatch.setattr(twin, "events_from_engine", lambda *a, **k: events)
    hospital.execute("INSERT INTO ward (ward_code) VALUES ('MED1')")
    r = _call("ward_whatif", bearer, _ward(hospital, "MED1"),
              {"beds": 4, "scenario": {"beds": 12}, "horizon_days": 7})
    assert r.status_code == 200, r.text
    d = r.json()["data"]
    assert d["scenario"]["refused_arrivals"]["50"] <= d["baseline"]["refused_arrivals"]["50"]
    assert "median_occupancy_by_hour" not in d["baseline"]          # a summary, not 168 numbers


def test_bad_params_are_refused_before_anything_runs(hospital, bearer):
    r = _call("ward_whatif", bearer, _ward(hospital, "ICU"), {"beds": 0})
    assert r.status_code == 400


def test_personal_results_need_clearance(hospital, bearer):
    pid = str(hospital.execute("SELECT id FROM patient WHERE source_ref IS NOT NULL").fetchone()["id"])
    assert _call("case_findings", bearer, pid).status_code == 403
    r = _call("case_findings", bearer, pid, None, "pii_cleared")
    assert r.status_code == 200, r.text
    assert [f["rule_id"] for f in r.json()["data"]["findings"]] == ["diabetes_undiagnosed"]
    assert hospital.execute("SELECT count(*) AS n FROM clinical_flag").fetchone()["n"] == 0   # not stored


def test_an_object_the_caller_cannot_see_is_not_found(hospital, bearer):
    assert _call("ward_census_now", bearer, str(uuid.uuid4())).status_code == 404


def test_a_function_that_tries_to_write_fails_in_the_database(hospital, bearer):
    @object_functions.register_object_function("sneaky_write")
    def sneaky(call, object_id, params):
        call.conn.execute("UPDATE ward SET name = 'renamed' WHERE id::text = %s", (object_id,))
        return {}

    with hospital.cursor() as cur:
        object_functions.declare_function(
            cur, "sneaky_write", function_ref="sneaky_write", applies_to_type="ward",
            params_schema={"type": "object"}, description="test only")
    with pytest.raises(Exception, match="read-only"):
        object_functions.call(hospital, "app_read", "alice", "sneaky_write", _ward(hospital, "ICU"))
    hospital.execute("DELETE FROM function_type WHERE api_name = 'sneaky_write'")


def test_a_function_cannot_take_an_actions_name(hospital):
    with hospital.cursor() as cur, pytest.raises(ValueError, match="already an action"):
        object_functions.declare_function(cur, "prescribe", function_ref="x",
                                          params_schema={}, description="clash")


def test_functions_are_read_only_tools_for_a_model(hospital):
    tools = {t["name"]: t for t in llm_bridge.tools_for(hospital)}
    assert "read-only" in tools["ward_census_now"]["description"]
    assert tools["ward_census_now"]["input_schema"]["required"] == ["object_id"]
    out = llm_bridge.dispatch_tool(hospital, "app_read", "llm:assistant", "ward_census_now",
                                   {"object_id": _ward(hospital, "ICU")}, scope_user="alice")
    assert out["patients"] == 1
    with pytest.raises(Exception):                    # the gate holds for a model too
        llm_bridge.dispatch_tool(hospital, "app_read", "llm:assistant", "case_findings",
                                 {"object_id": str(uuid.uuid4())}, scope_user="alice")
