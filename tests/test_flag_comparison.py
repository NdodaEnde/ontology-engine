"""Shadow mode: the engine's case-finding flags compared with SurgiScan's.

tests/fixtures/surgiscan_flags_bundle.json is SurgiScan's export of Thandi's
chart with two of its flags: undiagnosed hypertension (open) and undiagnosed
diabetes (dismissed by a clinician); a third, resolved, is not sent. Re-dated
to the last few weeks, the engine's own rules find undiagnosed diabetes (HbA1c
8.1, no diagnosis) and not hypertension (I10 is coded)."""

import json
import pathlib

import pytest
from fastapi.testclient import TestClient

from ontology_engine.generator import apply_plan, build_plan
from ontology_engine.ingest.push import push
from ontology_engine.runtime.app import app
from packs.healthcare import clinical, pack
from packs.healthcare.rules import flags
from packs.healthcare.rules.compare import compare

from .test_case_finding_engine import _days_ago

client = TestClient(app)
BUNDLE = json.loads((pathlib.Path(__file__).parent / "fixtures" / "surgiscan_flags_bundle.json").read_text())


def _recent(doc, days=20):
    doc = json.loads(json.dumps(doc))
    for e in doc["entry"]:
        r = e["resource"]
        for key in ("effectiveDateTime", "onsetDateTime", "recordedDate"):
            if key in r:
                r[key] = _days_ago(days)
    return doc


@pytest.fixture
def practice(gen):
    pack.load(gen)
    apply_plan(gen, build_plan(gen))
    gen.execute("TRUNCATE source_mapping, source_system CASCADE")
    gen.execute("DELETE FROM evaluation_cursor")
    clinical.install_fhir_source(gen, "surgiscan", {})
    push(gen, "surgiscan", json.dumps(_recent(BUNDLE)))
    flags.evaluate_changed(gen)
    yield gen
    gen.execute("TRUNCATE source_mapping, source_system CASCADE")


def test_surgiscans_flags_land_beside_the_engines(practice):
    rows = {r["rule_id"]: r["status"] for r in practice.execute("SELECT rule_id, status FROM source_flag").fetchall()}
    assert rows == {"hypertension_undiagnosed": "active", "diabetes_undiagnosed": "inactive"}


def test_agreement_and_differences_per_rule(practice):
    out = compare(practice)
    assert out["diabetes_undiagnosed"] == {"both": 1, "engine_only": 0, "surgiscan_only": 0,
                                           "decided_in_surgiscan": 1, "agreement": 1.0}
    assert out["hypertension_undiagnosed"]["surgiscan_only"] == 1
    assert "patients" not in out["hypertension_undiagnosed"]          # ids only when asked


def test_a_resolved_flag_leaves_the_engine_with_the_next_snapshot(practice):
    doc = _recent(BUNDLE)
    doc["entry"] = [e for e in doc["entry"] if e["resource"]["id"] != "f1"]   # resolved in SurgiScan
    push(practice, "surgiscan", json.dumps(doc))
    assert "hypertension_undiagnosed" not in compare(practice)


def test_who_differs_is_for_cleared_eyes_only(practice, bearer):
    r = client.post("/functions/flag_agreement", json={"params": {}}, headers=bearer("alice"))
    assert r.status_code == 200, r.text
    assert "patients" not in r.json()["data"]["rules"]["hypertension_undiagnosed"]
    r = client.post("/functions/flag_agreement", json={"params": {}}, headers=bearer("alice", "pii_cleared"))
    assert len(r.json()["data"]["rules"]["hypertension_undiagnosed"]["patients"]["surgiscan_only"]) == 1
