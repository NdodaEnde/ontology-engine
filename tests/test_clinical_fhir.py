"""SurgiScan's records, through FHIR, into the clinical layer.

The fixture is NOT hand-written: tests/fixtures/surgiscan_bundle.json was
produced by SurgiScan's own exporter (backend/surgiscan/services/fhir.py, at
surgiscan 82b2769) from the rows its tests use — one patient with a visit, a
hypertension diagnosis, a penicillin allergy, vitals with a blood-pressure
panel, four lab results and a medication. If SurgiScan's export changes shape,
regenerate it; these tests then say what broke.
"""

import json
import pathlib

import pytest
from psycopg.rows import dict_row

from ontology_engine.generator import apply_plan, build_plan
from ontology_engine.ingest import fhir as fhir_adapter
from packs.healthcare import clinical, pack

BUNDLE = pathlib.Path(__file__).parent / "fixtures" / "surgiscan_bundle.json"
PATIENT = "11111111-1111-4111-8111-111111111111"
VISIT = "22222222-2222-4222-8222-222222222222"


@pytest.fixture
def practice(gen):
    pack.load(gen)
    apply_plan(gen, build_plan(gen))
    gen.execute("TRUNCATE source_mapping, source_system CASCADE")
    clinical.install_fhir_source(gen, "surgiscan", {"path": str(BUNDLE)})
    yield gen
    gen.execute("TRUNCATE source_mapping, source_system CASCADE")


def _one(conn, sql, *params):
    return conn.execute(sql, params).fetchone()


# ── the adapter on its own ───────────────────────────────────────────────────
def test_flattening_reaches_codes_by_system_and_identifiers_by_type():
    resources = fhir_adapter.resources_from_text(BUNDLE.read_text())
    med = next(r for r in resources if r["resourceType"] == "MedicationStatement")
    flat = fhir_adapter.flatten(med)
    assert flat["medicationCodeableConcept.coding@atc.code"] == "C08CA01"
    assert flat["medicationCodeableConcept.coding@nappi.code"] == "700123"
    assert flat["subject.id"] == PATIENT
    patient = fhir_adapter.flatten(resources[0])
    assert patient["identifier@NI.value"] == "8403121100123"


def test_a_panel_becomes_one_record_per_component():
    resources = fhir_adapter.resources_from_text(BUNDLE.read_text())
    recs = list(fhir_adapter.records(resources, {"resource_type": "Observation",
                                                 "explode_components": True}))
    bp = [r for r in recs if r.get("panel.coding.0.code") == "85354-9"]
    assert {r["code.coding.0.code"]: r["valueQuantity.value"] for r in bp} == {
        "8480-6": 150.0, "8462-4": 95.0}
    assert not any(r["id"].endswith("-bp") for r in recs)        # the empty panel is gone


def test_ndjson_reads_like_a_bundle():
    resources = fhir_adapter.resources_from_text(BUNDLE.read_text())
    ndjson = "\n".join(json.dumps(r) for r in resources)
    assert fhir_adapter.resources_from_text(ndjson) == resources


# ── the whole path: bundle -> pipeline -> clinical objects ───────────────────
def test_surgiscans_export_lands_coded_and_linked(practice):
    reports = clinical.sync_fhir_source(practice, "surgiscan")
    assert all(r["counts"]["rejected"] == 0 for r in reports.values()), reports

    patient = _one(practice, "SELECT * FROM patient WHERE source_ref=%s", PATIENT)
    assert (patient["surname"], patient["sa_id"]) == ("Dlamini", "8403121100123")

    visit = _one(practice, "SELECT * FROM visit WHERE source_ref=%s", VISIT)
    assert visit["patient_id"] == patient["id"]

    cond = _one(practice, "SELECT * FROM condition")
    assert (cond["icd10_code"], cond["category"]) == ("I10", "problem-list-item")
    assert (cond["patient_id"], cond["visit_id"]) == (patient["id"], visit["id"])

    obs = {r["code"]: r for r in practice.execute("SELECT * FROM observation").fetchall()}
    assert float(obs["8480-6"]["value_numeric"]) == 150.0          # systolic, exploded
    assert obs["8480-6"]["panel_code"] == "85354-9"
    assert obs["4548-4"]["interpretation"] == "H"                   # HbA1c 8.1 %, high
    assert obs["4548-4"]["category"] == "laboratory"
    assert all(o["patient_id"] == patient["id"] for o in obs.values())

    med = _one(practice, "SELECT * FROM medication")
    assert (med["atc_code"], med["nappi_code"]) == ("C08CA01", "700123")
    assert med["visit_id"] == visit["id"]

    allergy = _one(practice, "SELECT * FROM allergy")
    assert (allergy["substance"], allergy["patient_id"]) == ("Penicillin", patient["id"])


def test_a_second_sync_of_the_same_export_changes_nothing(practice):
    clinical.sync_fhir_source(practice, "surgiscan")
    before = practice.execute("SELECT count(*) AS n FROM observation").fetchone()["n"]
    reports = clinical.sync_fhir_source(practice, "surgiscan")
    assert all(r["counts"]["inserted"] == 0 and r["counts"]["updated"] == 0 for r in reports.values()), reports
    assert practice.execute("SELECT count(*) AS n FROM observation").fetchone()["n"] == before


def test_an_observation_for_an_unknown_patient_is_rejected_not_orphaned(practice, tmp_path):
    stray = {"resourceType": "Observation", "id": "stray-1", "status": "final",
             "subject": {"reference": "Patient/not-here"},
             "code": {"coding": [{"system": "http://loinc.org", "code": "4548-4"}]},
             "valueQuantity": {"value": 7.0, "unit": "%"}}
    path = tmp_path / "stray.ndjson"
    path.write_text(json.dumps(stray))
    clinical.install_fhir_source(practice, "stray", {"path": str(path)})
    report = clinical.sync_fhir_source(practice, "stray")["observations"]
    assert report["counts"]["rejected"] == 1
    assert _one(practice, "SELECT count(*) AS n FROM observation")["n"] == 0


def test_an_analyst_counts_tests_without_seeing_results(practice):
    """POPIA: codes readable, values and diagnoses masked for app_read."""
    clinical.sync_fhir_source(practice, "surgiscan")
    with practice.transaction():
        cur = practice.cursor(row_factory=dict_row)
        cur.execute("SET LOCAL ROLE app_read")
        n = cur.execute("SELECT count(*) AS n FROM observation WHERE code='4548-4'").fetchone()["n"]
        assert n == 1
    for table, column in (("observation", "value_numeric"), ("condition", "icd10_code"),
                          ("medication", "name"), ("allergy", "substance")):
        with pytest.raises(Exception, match="permission denied"):
            with practice.transaction():
                cur = practice.cursor()
                cur.execute("SET LOCAL ROLE app_read")
                cur.execute(f"SELECT {column} FROM {table}")


# ── the push path: SurgiScan sends, the engine has it at once ────────────────
from fastapi.testclient import TestClient  # noqa: E402

from ontology_engine.runtime.app import app  # noqa: E402

client = TestClient(app)
TOKEN = "push-token-for-tests-only-0123456789"


def _push(text, token=TOKEN, source="surgiscan"):
    return client.post(f"/ingest/{source}", content=text.encode(),
                       headers={"Authorization": f"Bearer {token}"})


def test_a_pushed_export_is_in_the_engine_when_the_call_returns(practice, monkeypatch):
    monkeypatch.setenv("OE_INGEST_TOKEN", TOKEN)
    r = _push(BUNDLE.read_text())
    assert r.status_code == 200, r.text
    runs = r.json()["data"]
    assert list(runs) == list(clinical.FHIR_FEED_ORDER)
    assert runs["observations"]["counts"]["inserted"] == 8   # BP as two, 2 vitals, 4 labs
    assert _one(practice, "SELECT count(*) AS n FROM observation WHERE code='8480-6'")["n"] == 1


def test_a_changed_reading_updates_the_same_record(practice, monkeypatch):
    monkeypatch.setenv("OE_INGEST_TOKEN", TOKEN)
    _push(BUNDLE.read_text())
    resources = fhir_adapter.resources_from_text(BUNDLE.read_text())
    hba1c = next(r for r in resources if r["id"].endswith("666661"))
    hba1c["valueQuantity"]["value"] = 9.4
    runs = _push(json.dumps(hba1c)).json()["data"]
    assert runs["observations"]["counts"]["updated"] == 1
    assert float(_one(practice, "SELECT value_numeric FROM observation WHERE code='4548-4'")
                 ["value_numeric"]) == 9.4


def test_push_needs_the_token(practice, monkeypatch):
    monkeypatch.setenv("OE_INGEST_TOKEN", TOKEN)
    assert _push("{}", token="wrong").status_code == 401
    assert _push("{}", token="").status_code == 401


def test_push_is_off_until_a_token_is_configured(practice, monkeypatch):
    monkeypatch.delenv("OE_INGEST_TOKEN", raising=False)
    assert _push("{}").status_code == 404


def test_an_unknown_source_is_a_404(practice, monkeypatch):
    monkeypatch.setenv("OE_INGEST_TOKEN", TOKEN)
    assert _push("{}", source="nobody").status_code == 404


def test_an_oversized_push_is_refused_before_it_is_read(practice, monkeypatch):
    monkeypatch.setenv("OE_INGEST_TOKEN", TOKEN)
    r = client.post("/ingest/surgiscan", content=b"x" * 16,
                    headers={"Authorization": f"Bearer {TOKEN}",
                             "Content-Length": str(11 * 1024 * 1024)})
    assert r.status_code == 413
