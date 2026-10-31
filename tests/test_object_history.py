"""Step 4b: any object as the engine knew it at a past moment.

Thandi's HbA1c arrives as 8.1 %, and the lab corrects it to 7.9 % later. A
clinician asking "what did we know on the morning of the ward round?" gets 8.1;
asking now gets 7.9; the history shows both, with when each held. The same
masking and row scope as a current read apply, and history cannot be edited."""

import datetime
import json
import pathlib

import pytest
from urllib.parse import quote
from fastapi.testclient import TestClient

from ontology_engine.generator import apply_plan, build_plan
from ontology_engine.ingest.push import push
from ontology_engine.runtime.app import app
from packs.healthcare import clinical, pack

from .test_row_scope import _grant, wards  # noqa: F401  (fixture)

client = TestClient(app)
BUNDLE = (pathlib.Path(__file__).parent / "fixtures" / "surgiscan_bundle.json").read_text()
HBA1C = "66666666-6666-4666-8666-666666666661"


def _corrected(value):
    doc = json.loads(BUNDLE)
    res = next(e["resource"] for e in doc["entry"] if e["resource"]["id"] == HBA1C)
    res["valueQuantity"]["value"] = value
    return json.dumps(res)


@pytest.fixture
def chart(gen):
    pack.load(gen)
    apply_plan(gen, build_plan(gen))
    gen.execute("TRUNCATE source_mapping, source_system CASCADE")
    clinical.install_fhir_source(gen, "surgiscan", {})
    push(gen, "surgiscan", BUNDLE)
    between = datetime.datetime.now(datetime.timezone.utc)
    push(gen, "surgiscan", _corrected(7.9))
    obs_id = gen.execute("SELECT id FROM observation WHERE source_ref=%s", (HBA1C,)).fetchone()["id"]
    yield gen, str(obs_id), between
    gen.execute("TRUNCATE source_mapping, source_system CASCADE")


def _get(path, bearer, *roles):
    return client.get(path, headers=bearer("alice", *roles))


def test_as_of_returns_what_the_engine_knew_then(chart, bearer):
    _, obs_id, between = chart
    then = _get(f"/objects/observation/{obs_id}?as_of={quote(between.isoformat())}", bearer, "pii_cleared")
    now = _get(f"/objects/observation/{obs_id}", bearer, "pii_cleared")
    assert float(then.json()["data"]["record"]["value_numeric"]) == 8.1
    assert float(now.json()["data"]["value_numeric"]) == 7.9


def test_history_lists_every_version_newest_first(chart, bearer):
    _, obs_id, _ = chart
    versions = _get(f"/objects/observation/{obs_id}/history", bearer, "pii_cleared").json()["data"]
    assert [float(v["record"]["value_numeric"]) for v in versions] == [7.9, 8.1]
    assert versions[0]["valid_to"] is None and versions[1]["valid_to"] is not None


def test_history_is_masked_like_the_object(chart, bearer):
    _, obs_id, between = chart
    rec = _get(f"/objects/observation/{obs_id}?as_of={quote(between.isoformat())}", bearer).json()["data"]["record"]
    assert rec["code"] == "4548-4"                       # what was measured: readable
    assert "value_numeric" not in rec                    # the result: masked, as now


def test_before_it_existed_there_was_nothing(chart, bearer):
    _, obs_id, _ = chart
    r = _get(f"/objects/observation/{obs_id}?as_of=2020-01-01", bearer, "pii_cleared")
    assert r.status_code == 404


def test_a_pasted_unencoded_offset_still_reads(chart, bearer):
    _, obs_id, between = chart
    raw = between.isoformat()                            # "+00:00" arrives as " 00:00"
    r = _get(f"/objects/observation/{obs_id}?as_of={raw}", bearer, "pii_cleared")
    assert r.status_code == 200


def test_a_bad_moment_is_a_400(chart, bearer):
    _, obs_id, _ = chart
    assert _get(f"/objects/observation/{obs_id}?as_of=last-tuesday", bearer).status_code == 400


def test_history_cannot_be_rewritten(chart):
    conn, _, _ = chart
    with pytest.raises(Exception, match="append-only"):
        conn.execute("UPDATE object_history SET state = '{}'::jsonb "
                     "WHERE id = (SELECT min(id) FROM object_history)")
    with pytest.raises(Exception, match="append-only"):
        conn.execute("DELETE FROM object_history WHERE id = (SELECT min(id) FROM object_history)")


def test_no_app_role_reads_the_raw_history(chart):
    conn, _, _ = chart
    for role in ("app_read", "app_pii"):
        with pytest.raises(Exception, match="permission denied"):
            with conn.transaction():
                conn.execute(f"SET LOCAL ROLE {role}")
                conn.execute("SELECT 1 FROM object_history")


def test_rows_already_there_become_their_first_version(gen):
    """A table generated before history existed: attaching the trigger
    backfills its rows, valid from then."""
    pack.load(gen)
    apply_plan(gen, build_plan(gen))
    gen.execute("DROP TRIGGER object_history_capture ON ward")
    gen.execute("INSERT INTO ward (ward_code, name) VALUES ('W-OLD', 'Old ward')")
    plan = build_plan(gen)
    assert [c.table for c in plan.changes if c.kind == "capture_history"] == ["ward"]
    apply_plan(gen, plan)
    wid = gen.execute("SELECT id FROM ward WHERE ward_code='W-OLD'").fetchone()["id"]
    n = gen.execute("SELECT count(*) AS n FROM object_history WHERE table_name='ward' "
                    "AND object_id=%s AND valid_to IS NULL", (str(wid),)).fetchone()["n"]
    assert n == 1
    assert not [c for c in build_plan(gen).changes if c.kind == "capture_history"]   # idempotent


def test_history_follows_row_scope(wards, conn, bearer):
    """A W1 nurse cannot read the history of a W2 case, any more than the case."""
    _grant(conn, "alice", "case", "W1")
    conn.execute("UPDATE gadget SET diagnosis='resolved' WHERE case_no='C3'")
    c3 = conn.execute("SELECT id FROM gadget WHERE case_no='C3'").fetchone()["id"]
    c1 = conn.execute("SELECT id FROM gadget WHERE case_no='C1'").fetchone()["id"]
    assert _get(f"/objects/case/{c3}/history", bearer).status_code == 404
    assert _get(f"/objects/case/{c1}/history", bearer).status_code == 200
