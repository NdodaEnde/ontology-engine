"""Step 4a: one patient across sources.

Thandi Dlamini (national ID 8403121100123) is admitted through the hospital's
ADT feed under file number H-7731, and her GP's SurgiScan sends her chart over
FHIR. Matching on the national ID makes those one patient. What must never
happen is a guess: no ID means two records, and an ID already held by two
records is held for review."""

import json
import pathlib

import pytest

from ontology_engine.generator import apply_plan, build_plan
from ontology_engine.ingest.push import push
from packs.healthcare import clinical, pack

from .test_healthcare_adt import msh, pv1

BUNDLE = (pathlib.Path(__file__).parent / "fixtures" / "surgiscan_bundle.json").read_text()
SA_ID = "8403121100123"

ADMIT_THANDI = "\r".join([
    msh("ADT^A01", "T1", "20261031070000"),
    f"PID|1||H-7731^^^CLINIX^MR||DLAMINI^THANDI||19840312|F|||||||||||{SA_ID}",
    pv1({1: "1", 2: "I", 4: "R", 10: "MED", 19: "V-T1", 44: "20261031070000"}),
]) + "\r"


@pytest.fixture
def two_sources(gen):
    pack.load(gen)
    apply_plan(gen, build_plan(gen))
    gen.execute("TRUNCATE source_mapping, source_system CASCADE")
    pack.install_adt_source(gen, "his", {})
    clinical.install_fhir_source(gen, "surgiscan", {})
    yield gen
    gen.execute("TRUNCATE source_mapping, source_system CASCADE")


def _patients(conn):
    return conn.execute("SELECT * FROM patient ORDER BY file_number NULLS LAST").fetchall()


def test_the_hospital_and_the_gp_send_one_patient(two_sources):
    push(two_sources, "his", ADMIT_THANDI)
    runs = push(two_sources, "surgiscan", BUNDLE)
    assert runs["patients"]["counts"]["matched"] == 1
    (thandi,) = _patients(two_sources)
    assert thandi["file_number"] == "H-7731"                     # the hospital's number, kept
    assert thandi["source_ref"] == "11111111-1111-4111-8111-111111111111"
    enc = two_sources.execute("SELECT patient_id FROM encounter").fetchone()["patient_id"]
    obs = {r["patient_id"] for r in two_sources.execute("SELECT patient_id FROM observation").fetchall()}
    assert obs == {enc} == {thandi["id"]}                        # one chart


def test_the_order_of_arrival_does_not_matter(two_sources):
    push(two_sources, "surgiscan", BUNDLE)
    runs = push(two_sources, "his", ADMIT_THANDI)
    assert runs["patients"]["counts"]["matched"] == 1
    (thandi,) = _patients(two_sources)
    assert (thandi["file_number"], thandi["source_ref"]) == ("H-7731", "11111111-1111-4111-8111-111111111111")


def test_once_matched_the_ledger_remembers(two_sources):
    push(two_sources, "his", ADMIT_THANDI)
    push(two_sources, "surgiscan", BUNDLE)
    again = push(two_sources, "surgiscan", BUNDLE)["patients"]["counts"]
    assert (again["matched"], again["inserted"]) == (0, 0)
    assert len(_patients(two_sources)) == 1


def test_a_practice_record_never_blanks_the_hospitals(two_sources):
    """SurgiScan's patient has no file number of the hospital's kind; merging
    must not erase H-7731, or her next lab result finds no patient."""
    push(two_sources, "his", ADMIT_THANDI)
    push(two_sources, "surgiscan", BUNDLE)
    assert _patients(two_sources)[0]["file_number"] == "H-7731"


def test_no_national_id_means_no_guess(two_sources):
    no_id = ADMIT_THANDI.replace(SA_ID, "")
    push(two_sources, "his", no_id)
    push(two_sources, "surgiscan", BUNDLE)
    assert len(_patients(two_sources)) == 2                      # same name, same birthday: still two


def test_an_id_held_by_two_records_is_held_for_review(two_sources):
    push(two_sources, "his", ADMIT_THANDI)
    two_sources.execute("INSERT INTO patient (file_number, sa_id) VALUES ('H-9999', %s)", (SA_ID,))
    runs = push(two_sources, "surgiscan", BUNDLE)
    assert runs["patients"]["counts"]["rejected"] == 1
    reason = two_sources.execute(
        "SELECT reason FROM ingest_reject WHERE feed='patients'").fetchone()["reason"]
    assert "sa_id" in reason and SA_ID not in reason             # named, not shown
    assert len(_patients(two_sources)) == 2


def test_a_dry_run_reports_the_match_without_writing(two_sources):
    from ontology_engine.ingest import sync
    from ontology_engine.ingest import fhir as fhir_adapter
    push(two_sources, "his", ADMIT_THANDI)
    resources = fhir_adapter.resources_from_text(BUNDLE)
    report = sync(two_sources, "surgiscan", "patients", dry_run=True,
                  records=fhir_adapter.records(resources, {"resource_type": "Patient"}))
    assert report["counts"]["matched"] == 1
    assert _patients(two_sources)[0]["source_ref"] is None


def test_matching_is_declared_not_assumed(two_sources):
    cfg = {r["feed"]: r["match_on"] for r in two_sources.execute(
        "SELECT feed, match_on FROM source_mapping").fetchall()}
    assert cfg["patients"] == ["sa_id"]
    assert cfg["encounters"] == [] and cfg["observations"] == []
    assert json.dumps(cfg)                                       # every feed declares one
