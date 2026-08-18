"""update_mode='append' — the telemetry mode (roadmap §3g).

A reading is a NEW FACT: no update path, no change-detection hash, no
last_seen churn. The adversarial claims: a re-run must CONVERGE, not
duplicate (idempotency was not for sale); a re-arriving key with a different
value must NOT rewrite history; and everything the other modes guarantee —
coercion, rejects-with-redaction, lineage — still holds.
"""

import json

import pytest

from ontology_engine.errors import UnknownSource
from ontology_engine.ingest import sync
from ontology_engine.ingest.pipeline import run_report


@pytest.fixture
def sensor_feed(gen, tmp_path):
    from ontology_engine.generator import apply_plan, build_plan

    ot = gen.execute("INSERT INTO object_type (api_name, backing_table) "
                     "VALUES ('reading','widget') RETURNING id").fetchone()["id"]
    for name, dtype, req in (("sensor", "text", True), ("read_at", "timestamp", True),
                             ("value", "numeric", False)):
        gen.execute("INSERT INTO property (object_type_id, api_name, data_type, required) "
                    "VALUES (%s,%s,%s,%s)", (ot, name, dtype, req))
    apply_plan(gen, build_plan(gen))

    path = tmp_path / "readings.csv"
    src = gen.execute(
        "INSERT INTO source_system (api_name, adapter, config) VALUES "
        "('scada','flat_file',%s) RETURNING id",
        (json.dumps({"path": str(path)}),)).fetchone()["id"]
    gen.execute(
        "INSERT INTO source_mapping (source_system_id, object_type_id, feed, "
        "natural_key, field_map, update_mode, latency_class) "
        "VALUES (%s,%s,'readings',%s,%s,'append','realtime')",
        (src, ot, json.dumps(["sensor", "read_at"]),
         json.dumps({"S": "sensor", "T": "read_at", "V": "value"})))

    def write(rows):
        path.write_text("S,T,V\n" + "\n".join(rows) + "\n")
    return gen, write


def test_a_rerun_converges_instead_of_duplicating(sensor_feed):
    """The claim the design refused to trade away: same file, twice — one set
    of facts, and the second run says 'unchanged', not 'inserted again'."""
    gen, write = sensor_feed
    write(["P1,2026-08-18T10:00:00,41.5", "P1,2026-08-18T10:00:05,41.7"])

    first = sync(gen, "scada", "readings")["counts"]
    assert first["inserted"] == 2

    second = sync(gen, "scada", "readings")["counts"]
    assert second["inserted"] == 0 and second["unchanged"] == 2
    assert gen.execute("SELECT count(*) AS n FROM widget").fetchone()["n"] == 2


def test_a_reading_never_updates_history(sensor_feed):
    """The same (sensor, timestamp) arriving with a DIFFERENT value is a
    contradiction in terms for telemetry — the recorded fact stands, and the
    reissued one is already-seen. Nothing in append can rewrite the past."""
    gen, write = sensor_feed
    write(["P1,2026-08-18T10:00:00,41.5"])
    sync(gen, "scada", "readings")

    write(["P1,2026-08-18T10:00:00,99.9"])          # revisionism
    counts = sync(gen, "scada", "readings")["counts"]
    assert counts["unchanged"] == 1 and counts["updated"] == 0

    value = gen.execute("SELECT value FROM widget").fetchone()["value"]
    assert float(value) == 41.5, "history must stand"


def test_append_sheds_the_hash_and_the_last_seen_churn(sensor_feed):
    gen, write = sensor_feed
    write(["P1,2026-08-18T10:00:00,41.5"])
    sync(gen, "scada", "readings")
    sync(gen, "scada", "readings")                   # re-run: no touch

    row = gen.execute("SELECT source_hash, first_seen, last_seen "
                      "FROM ingest_record").fetchone()
    assert row["source_hash"] == "", "no hash is ever computed for a fact"
    assert row["first_seen"] == row["last_seen"], \
        "a re-run must not churn last_seen — the ledger row is written once"


def test_new_readings_land_beside_old_ones(sensor_feed):
    gen, write = sensor_feed
    write(["P1,2026-08-18T10:00:00,41.5"])
    sync(gen, "scada", "readings")
    write(["P1,2026-08-18T10:00:00,41.5", "P1,2026-08-18T10:00:05,41.7"])
    counts = sync(gen, "scada", "readings")["counts"]
    assert counts["inserted"] == 1 and counts["unchanged"] == 1


def test_dry_run_writes_nothing_and_still_counts(sensor_feed):
    gen, write = sensor_feed
    write(["P1,2026-08-18T10:00:00,41.5"])
    counts = sync(gen, "scada", "readings", dry_run=True)["counts"]
    assert counts["inserted"] == 1
    assert gen.execute("SELECT count(*) AS n FROM widget").fetchone()["n"] == 0
    assert gen.execute("SELECT count(*) AS n FROM ingest_record").fetchone()["n"] == 0


def test_coercion_and_rejects_still_guard_the_append_path(sensor_feed):
    """Telemetry mode is not a quality waiver: an unreadable timestamp is a
    reject with a reason, exactly as in the other modes."""
    gen, write = sensor_feed
    write(["P1,not-a-time,41.5", "P1,2026-08-18T10:00:00,41.5"])
    result = sync(gen, "scada", "readings")
    assert result["counts"] == {"read": 2, "inserted": 1, "updated": 0,
                                "unchanged": 0, "rejected": 1}
    (reject,) = run_report(gen, result["run_id"])["rejects"]
    assert "'T'" in reject["reason"]


def test_a_typoed_mode_is_still_refused(sensor_feed):
    gen, _ = sensor_feed
    gen.execute("ALTER TABLE source_mapping DROP CONSTRAINT IF EXISTS "
                "source_mapping_update_mode_ck")
    try:
        gen.execute("UPDATE source_mapping SET update_mode='apend'")
        with pytest.raises(UnknownSource, match="'replace', 'merge' or 'append'"):
            sync(gen, "scada", "readings")
    finally:
        # a test that mutates schema restores it — the suite after this one
        # must meet the same database the fixtures declare
        gen.execute("UPDATE source_mapping SET update_mode='append'")
        gen.execute("ALTER TABLE source_mapping ADD CONSTRAINT "
                    "source_mapping_update_mode_ck "
                    "CHECK (update_mode IN ('replace','merge','append'))")
