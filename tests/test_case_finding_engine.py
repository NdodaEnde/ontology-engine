"""Step 4c: SurgiScan's case-finding rules running in the engine, on the
engine's own objects, in shadow mode.

The chart is SurgiScan's real export (tests/fixtures/surgiscan_bundle.json),
re-dated to the last few weeks so it falls inside the rules' look-back:
Thandi has an HbA1c of 8.1 % (one abnormal result, no diabetes diagnosis) and
known, treated hypertension (I10, amlodipine) with one raised reading."""

import datetime as dt
import json
import pathlib

import pytest

from ontology_engine.generator import apply_plan, build_plan
from ontology_engine.ingest.push import push
from packs.healthcare import clinical, pack
from packs.healthcare.rules import flags

BUNDLE = json.loads((pathlib.Path(__file__).parent / "fixtures" / "surgiscan_bundle.json").read_text())
HBA1C = "66666666-6666-4666-8666-666666666661"
NOW = dt.datetime.now(dt.timezone.utc)


def _days_ago(n):
    return (NOW - dt.timedelta(days=n)).replace(microsecond=0).isoformat()


def _recent_bundle(days=20):
    """The export with every clinical date moved to `days` ago."""
    doc = json.loads(json.dumps(BUNDLE))
    for e in doc["entry"]:
        r = e["resource"]
        for key in ("effectiveDateTime", "onsetDateTime", "recordedDate"):
            if key in r:
                r[key] = _days_ago(days)
        if "period" in r:
            r["period"]["start"] = _days_ago(days)
    return doc


def _resource(doc, rid):
    return next(e["resource"] for e in doc["entry"] if e["resource"]["id"] == rid)


@pytest.fixture
def practice(gen):
    pack.load(gen)
    apply_plan(gen, build_plan(gen))
    gen.execute("TRUNCATE source_mapping, source_system CASCADE")
    gen.execute("DELETE FROM evaluation_cursor")
    clinical.install_fhir_source(gen, "surgiscan", {})
    push(gen, "surgiscan", json.dumps(_recent_bundle()))
    yield gen
    gen.execute("TRUNCATE source_mapping, source_system CASCADE")


def _flags(conn, status="open"):
    return {r["rule_id"]: r for r in conn.execute(
        "SELECT * FROM clinical_flag WHERE status = %s", (status,)).fetchall()}


def test_one_abnormal_hba1c_raises_a_repeat_test_flag(practice):
    results = flags.evaluate_changed(practice)
    assert list(results.values()) == [["diabetes_undiagnosed"]]
    flag = _flags(practice)["diabetes_undiagnosed"]
    assert flag["recommended_action"] == "repeat_test"
    assert "8.1" in flag["summary"]
    assert flag["evidence"][0]["table"] == "observation"          # points at the engine's object


def test_known_treated_hypertension_with_one_raised_day_raises_nothing(practice):
    flags.evaluate_changed(practice)
    assert not {k for k in _flags(practice) if k.startswith("hypertension")}


def test_every_flag_is_audited_with_the_rules_as_actor(practice):
    flags.evaluate_changed(practice)
    row = practice.execute(
        "SELECT actor, action_api_name FROM audit_log WHERE target_type = 'clinical_flag'").fetchone()
    assert (row["actor"], row["action_api_name"]) == ("rules:case_finding", "record_case_findings")


def test_only_changed_patients_are_evaluated_again(practice):
    flags.evaluate_changed(practice)
    assert flags.evaluate_changed(practice) == {}


def test_a_normal_repeat_resolves_the_flag(practice):
    flags.evaluate_changed(practice)
    repeat = _resource(_recent_bundle(days=2), HBA1C)
    repeat = {**repeat, "id": "hba1c-repeat", "valueQuantity": {**repeat["valueQuantity"], "value": 5.6},
              "interpretation": None}
    push(practice, "surgiscan", json.dumps(repeat))
    assert flags.evaluate_changed(practice) != {}
    assert "diabetes_undiagnosed" not in _flags(practice)
    assert _flags(practice, "resolved")["diabetes_undiagnosed"]["resolved_at"] is not None


def test_a_second_raised_day_puts_treated_hypertension_above_target(practice):
    flags.evaluate_changed(practice)
    bp = _resource(_recent_bundle(days=5), "55555555-5555-4555-8555-555555555555-bp")
    push(practice, "surgiscan", json.dumps({**bp, "id": "bp-day-two-bp"}))
    flags.evaluate_changed(practice)
    assert "hypertension_above_target" in _flags(practice)


def test_an_unchanged_finding_writes_nothing(practice):
    flags.evaluate_changed(practice)
    before = practice.execute("SELECT count(*) AS n FROM audit_log").fetchone()["n"]
    flags.evaluate_changed(practice, everyone=True)
    assert practice.execute("SELECT count(*) AS n FROM audit_log").fetchone()["n"] == before


def test_an_analyst_counts_flags_without_reading_them(practice):
    flags.evaluate_changed(practice)
    with practice.transaction():
        practice.execute("SET LOCAL ROLE app_read")
        n = practice.execute("SELECT count(*) AS n FROM clinical_flag WHERE rule_id = "
                             "'diabetes_undiagnosed' AND status = 'open'").fetchone()["n"]
        assert n == 1
    with pytest.raises(Exception, match="permission denied"):
        with practice.transaction():
            practice.execute("SET LOCAL ROLE app_read")
            practice.execute("SELECT summary FROM clinical_flag")


def test_results_older_than_the_lookback_are_ignored(gen):
    pack.load(gen)
    apply_plan(gen, build_plan(gen))
    gen.execute("TRUNCATE source_mapping, source_system CASCADE")
    gen.execute("DELETE FROM evaluation_cursor")
    clinical.install_fhir_source(gen, "surgiscan", {})
    push(gen, "surgiscan", json.dumps(BUNDLE))                     # dated 2019
    flags.evaluate_changed(gen)
    assert _flags(gen) == {}
    gen.execute("TRUNCATE source_mapping, source_system CASCADE")
