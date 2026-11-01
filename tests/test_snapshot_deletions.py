"""Deletions reach the engine: a push tagged as a snapshot is the patient's
whole record from its source, and what it leaves out is removed.

The chart is SurgiScan's real export (Thandi: a hypertension diagnosis, a BP
panel, labs, amlodipine)."""

import copy
import json

import pytest

from ontology_engine.generator import apply_plan, build_plan
from ontology_engine.ingest.fhir import SNAPSHOT_TAG
from ontology_engine.ingest.push import push
from packs.healthcare import clinical, pack

from .test_case_finding_engine import _recent_bundle

PATIENT = "11111111-1111-4111-8111-111111111111"
CONDITION = "33333333-3333-4333-8333-333333333333"
HBA1C = "66666666-6666-4666-8666-666666666661"


@pytest.fixture
def practice(gen):
    pack.load(gen)
    apply_plan(gen, build_plan(gen))
    gen.execute("TRUNCATE source_mapping, source_system CASCADE")
    gen.execute("DELETE FROM ingest_record")
    clinical.install_fhir_source(gen, "surgiscan", {})
    push(gen, "surgiscan", json.dumps(_recent_bundle()))
    yield gen
    gen.execute("TRUNCATE source_mapping, source_system CASCADE")


def _snapshot(doc):
    doc = copy.deepcopy(doc)
    doc.setdefault("meta", {})["tag"] = [SNAPSHOT_TAG]
    return doc


def _without(doc, *ids):
    doc = copy.deepcopy(doc)
    doc["entry"] = [e for e in doc["entry"] if e["resource"]["id"] not in ids]
    return doc


def _count(conn, table, **where):
    clause = " AND ".join(f"{k} = %s" for k in where) or "TRUE"
    return conn.execute(f"SELECT count(*) AS n FROM {table} WHERE {clause}",
                        tuple(where.values())).fetchone()["n"]


def test_an_untagged_push_never_deletes(practice):
    push(practice, "surgiscan", json.dumps(_without(_recent_bundle(), CONDITION)))
    assert _count(practice, "condition", source_ref=CONDITION) == 1


def test_a_snapshot_removes_what_the_source_dropped(practice):
    report = push(practice, "surgiscan", json.dumps(_snapshot(_without(_recent_bundle(), CONDITION))))
    assert report["conditions"]["reconciled"] == {"deleted": 1, "kept": 0}
    assert _count(practice, "condition", source_ref=CONDITION) == 0
    assert _count(practice, "observation") > 0                      # the rest stays
    assert practice.execute("SELECT count(*) AS n FROM object_history WHERE table_name = 'condition' AND state->>'source_ref' = %s", (CONDITION,)
                            ).fetchone()["n"] >= 1             # its past is kept


def test_another_sources_records_are_never_touched(practice):
    pid = practice.execute("SELECT id FROM patient WHERE source_ref = %s", (PATIENT,)).fetchone()["id"]
    practice.execute("INSERT INTO observation (patient_id, code, value_numeric, effective_at, order_number) "
                     "VALUES (%s, '4548-4', 7.9, now(), 'LAB-1')", (pid,))   # e.g. the hospital's lab
    push(practice, "surgiscan", json.dumps(_snapshot(_without(_recent_bundle(), HBA1C))))
    assert _count(practice, "observation", source_ref=HBA1C) == 0
    assert _count(practice, "observation", order_number="LAB-1") == 1


def test_a_record_rejected_before_it_had_a_key_leaves_its_feed_alone(practice):
    doc = _without(_recent_bundle(), HBA1C)
    for e in doc["entry"]:
        if e["resource"]["resourceType"] == "Observation" and e["resource"]["id"].endswith("temperature"):
            e["resource"]["effectiveDateTime"] = "not a date"       # rejected during mapping
    report = push(practice, "surgiscan", json.dumps(_snapshot(doc)))
    assert report["observations"]["counts"]["rejected"] == 1
    assert _count(practice, "observation", source_ref=HBA1C) == 1   # not deleted: the feed is unknown


def test_a_deleted_patient_takes_this_sources_records_with_it(practice):
    doc = _snapshot({"resourceType": "Bundle", "type": "transaction",
                     "entry": [{"request": {"method": "DELETE", "url": f"Patient/{PATIENT}"}}]})
    report = push(practice, "surgiscan", json.dumps(doc))
    assert report["patients"]["reconciled"] == {"deleted": 1, "kept": 0}
    assert _count(practice, "patient", source_ref=PATIENT) == 0
    assert _count(practice, "observation") == _count(practice, "condition") == 0


def test_a_patient_another_source_holds_is_let_go_not_deleted(practice):
    target = practice.execute("SELECT id FROM patient WHERE source_ref = %s", (PATIENT,)).fetchone()["id"]
    practice.execute("INSERT INTO ingest_record (source_system, feed, natural_key, target_table, target_id, "
                     "source_hash) VALUES ('his', 'adt', '[\"F001\"]', 'patient', %s, '')", (str(target),))
    doc = _snapshot({"resourceType": "Bundle", "type": "transaction",
                     "entry": [{"request": {"method": "DELETE", "url": f"Patient/{PATIENT}"}}]})
    report = push(practice, "surgiscan", json.dumps(doc))
    assert report["patients"]["reconciled"] == {"deleted": 0, "kept": 1}
    assert _count(practice, "patient", id=target) == 1                # the hospital still has them
    assert _count(practice, "ingest_record", source_system="surgiscan", feed="patients") == 0
    assert _count(practice, "condition") == 0                         # SurgiScan's records are gone
