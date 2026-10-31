"""Step 6c: the patient risk twin's first model, WHO 2019 CVD risk.

Two halves. The arithmetic is checked against values computed independently
from the WHO working group's own calibration file
(tests/fixtures/who_cvd_reference.csv: the Stata program's
whocvdrisk_t10_calparms_gbd_sens0.dta, 2017 region rows, read live, not our
transcribed table). The patient half runs on SurgiScan's real FHIR export
(Thandi: female, born 1984, hypertensive on amlodipine) with smoking, BMI and
more BP readings added through the same ingest."""

import csv
import datetime as dt
import json
import pathlib

import pytest
from fastapi.testclient import TestClient

from ontology_engine.generator import apply_plan, build_plan
from ontology_engine.ingest.push import push
from ontology_engine.runtime.app import app
from packs.healthcare import clinical, cvd_risk, pack, patient_risk

from .test_case_finding_engine import _days_ago, _recent_bundle

client = TestClient(app)
REFERENCE = pathlib.Path(__file__).parent / "fixtures" / "who_cvd_reference.csv"
PATIENT = "Patient/11111111-1111-4111-8111-111111111111"
NOW = dt.datetime.now(dt.timezone.utc)


# ── the arithmetic ───────────────────────────────────────────────────────────
@pytest.mark.parametrize("row", list(csv.DictReader(REFERENCE.open())))
def test_matches_the_who_calibration_file(row):
    common = dict(sex=row["sex"], age=float(row["age"]), sbp=float(row["sbp"]),
                  smoker=row["smoker"] == "1", region=row["region"])
    lab, model = cvd_risk.ten_year_risk(**common, total_cholesterol=float(row["cholesterol"]),
                                        diabetes=row["diabetes"] == "1")
    assert model == "lab" and lab == pytest.approx(float(row["ref_lab"]), abs=1e-8)
    nonlab, model = cvd_risk.ten_year_risk(**common, bmi=float(row["bmi"]))
    assert model == "nonlab" and nonlab == pytest.approx(float(row["ref_nonlab"]), abs=1e-8)


def test_bands_follow_the_chart():
    assert [cvd_risk.band(p) for p in (4.9, 5, 9.9, 10, 19.9, 20, 29.9, 30)] == [
        "<5%", "5% to <10%", "5% to <10%", "10% to <20%", "10% to <20%",
        "20% to <30%", "20% to <30%", "≥30%"]


def test_risk_rises_with_each_factor():
    base = dict(sex="male", age=55, sbp=130, smoker=False, region="southern_ssa", bmi=25)
    r = lambda **k: cvd_risk.ten_year_risk(**{**base, **k})[0]       # noqa: E731
    assert r(sbp=160) > r() and r(smoker=True) > r() and r(age=65) > r() and r(bmi=35) > r()


# ── the patient ──────────────────────────────────────────────────────────────
def _obs(rid, days, code, display, **value):
    return {"resource": {"resourceType": "Observation", "id": rid, "status": "final",
                         "subject": {"reference": PATIENT}, "effectiveDateTime": _days_ago(days),
                         "category": [{"coding": [{"code": value.pop("category", "vital-signs")}]}],
                         "code": {"coding": [{"system": "http://loinc.org", "code": code}],
                                  "text": display}, **value},
            "request": {"method": "PUT", "url": f"Observation/{rid}"}}


def _bp(rid, days, systolic):
    return {"resource": {"resourceType": "Observation", "id": rid, "status": "final",
                         "subject": {"reference": PATIENT}, "effectiveDateTime": _days_ago(days),
                         "category": [{"coding": [{"code": "vital-signs"}]}],
                         "code": {"coding": [{"system": "http://loinc.org", "code": "85354-9"}]},
                         "component": [
                             {"code": {"coding": [{"system": "http://loinc.org", "code": "8480-6"}]},
                              "valueQuantity": {"value": systolic, "unit": "mm[Hg]"}},
                             {"code": {"coding": [{"system": "http://loinc.org", "code": "8462-4"}]},
                              "valueQuantity": {"value": 90, "unit": "mm[Hg]"}}]},
            "request": {"method": "PUT", "url": f"Observation/{rid}"}}


def _smoking(days, snomed, rid="smk-1"):
    return _obs(rid, days, "72166-2", "Tobacco smoking status", category="social-history",
                valueCodeableConcept={"coding": [{"system": "http://snomed.info/sct", "code": snomed}]})


def _push(conn, *entries):
    doc = _recent_bundle()                    # Thandi's chart, BP 150/95 twenty days ago
    doc["entry"] += list(entries)
    push(conn, "surgiscan", json.dumps(doc))


@pytest.fixture
def practice(gen):
    pack.load(gen)
    apply_plan(gen, build_plan(gen))
    gen.execute("TRUNCATE source_mapping, source_system CASCADE")
    clinical.install_fhir_source(gen, "surgiscan", {})
    yield gen
    gen.execute("TRUNCATE source_mapping, source_system CASCADE")


def _pid(conn):
    return str(conn.execute("SELECT id FROM patient WHERE source_ref IS NOT NULL").fetchone()["id"])


def _assess(conn, **kw):
    return patient_risk.assess(conn, _pid(conn), now=NOW, **kw)


def test_without_smoking_status_nothing_is_guessed(practice):
    _push(practice)
    out = _assess(practice)
    assert "risk" not in out
    assert "smoking status" in out["missing"]


def test_the_risk_shows_every_input_and_matches_the_model(practice):
    _push(practice, _bp("bp-2", 60, 140), _smoking(90, "77176002"),
          _obs("bmi-1", 30, "39156-5", "BMI", valueQuantity={"value": 31.2, "unit": "kg/m2"}))
    out = _assess(practice)
    used = out["used"]
    assert used["sbp"]["value"] == 145.0 and len(used["sbp"]["readings"]) == 2   # mean of 150 and 140
    assert used["smoker"]["value"] is True and used["bmi"]["value"] == 31.2
    expected, _ = cvd_risk.ten_year_risk(sex="female", age=used["age"]["value"], sbp=145,
                                         smoker=True, bmi=31.2, region="southern_ssa")
    assert out["risk"]["percent"] == round(expected * 100, 1)
    assert out["risk"]["model"] == "WHO 2019 non-laboratory"
    assert practice.execute("SELECT value_code FROM observation WHERE source_ref = 'smk-1'"
                            ).fetchone()["value_code"] == "77176002"        # coded answer ingested


def test_former_smoker_counts_as_not_smoking(practice):
    _push(practice, _smoking(10, "8517006"),
          _obs("bmi-1", 30, "39156-5", "BMI", valueQuantity={"value": 27, "unit": "kg/m2"}))
    assert _assess(practice)["used"]["smoker"]["value"] is False


def test_what_if_bp_controlled_and_stopped_smoking(practice):
    _push(practice, _smoking(10, "77176002"),
          _obs("bmi-1", 30, "39156-5", "BMI", valueQuantity={"value": 31, "unit": "kg/m2"}))
    out = _assess(practice, what_if={"sbp": 130, "smoker": False})
    assert out["what_if"]["risk"]["percent"] < out["risk"]["percent"]
    assert out["what_if"]["absolute_change"] < 0


def test_cholesterol_switches_to_the_laboratory_model(practice):
    _push(practice, _smoking(10, "266919005"),
          _obs("chol-1", 40, "14647-2", "Cholesterol [Moles/volume] in Serum or Plasma",
               category="laboratory", valueQuantity={"value": 6.4, "unit": "mmol/L"}))
    out = _assess(practice, what_if={"total_cholesterol": 4.5})
    assert out["risk"]["model"] == "WHO 2019 laboratory"
    assert out["used"]["total_cholesterol"]["value"] == 6.4
    assert out["used"]["diabetes"]["value"] is False       # HbA1c 8.1 but no diagnosis: not assumed
    assert out["what_if"]["risk"]["percent"] < out["risk"]["percent"]


def test_established_cvd_is_not_charted(practice):
    _push(practice, {"resource": {
        "resourceType": "Condition", "id": "mi-1", "subject": {"reference": PATIENT},
        "clinicalStatus": {"coding": [{"code": "active"}]},
        "code": {"coding": [{"system": "http://hl7.org/fhir/sid/icd-10", "code": "I21.9"}],
                 "text": "Acute myocardial infarction"}, "recordedDate": _days_ago(400)},
        "request": {"method": "PUT", "url": "Condition/mi-1"}})
    out = _assess(practice)
    assert out["applicable"] is False and "established" in out["reason"] and "risk" not in out


def test_outside_the_charts_ages_nothing_is_computed(practice):
    _push(practice)
    practice.execute("UPDATE patient SET date_of_birth = '1940-01-01'")
    assert _assess(practice)["applicable"] is False


def test_history_rebuilds_the_risk_at_earlier_readings(practice):
    _push(practice, _bp("bp-2", 200, 170), _bp("bp-3", 380, 172), _smoking(500, "77176002"),
          _obs("bmi-1", 450, "39156-5", "BMI", valueQuantity={"value": 30, "unit": "kg/m2"}))
    out = _assess(practice, history=True)
    hist = out["history"]
    assert [h["at"][:10] for h in hist] == [_days_ago(200)[:10], _days_ago(380)[:10]]
    assert hist[0]["percent"] > out["risk"]["percent"]       # BP was higher then (171 vs 160)


def test_the_function_needs_clearance(practice, bearer):
    _push(practice, _smoking(10, "77176002"),
          _obs("bmi-1", 30, "39156-5", "BMI", valueQuantity={"value": 31, "unit": "kg/m2"}))
    body = {"object_id": _pid(practice), "params": {"what_if": {"smoker": False}}}
    assert client.post("/functions/patient_cvd_risk", json=body,
                       headers=bearer("alice")).status_code == 403
    r = client.post("/functions/patient_cvd_risk", json=body,
                    headers=bearer("alice", "pii_cleared"))
    assert r.status_code == 200, r.text
    assert r.json()["data"]["what_if"]["absolute_change"] < 0
