"""Adversarial tests for the HL7 v2 adapter.

Two layers: the parser (unit, no DB) and the adapter driving the SAME ingest
pipeline the flat-file adapter uses (integration). The second layer is the point
— if HL7 needed pipeline changes, the adapter contract would be a fiction.

The messages here are shaped like ones real interfaces emit, including the
things that break naive parsers: \\r segment terminators, MSH's off-by-one,
non-default separators, escape sequences, and repeating segments.
"""

import json

import pytest

from ontology_engine.generator import apply_plan, build_plan
from ontology_engine.ingest import sync
from ontology_engine.ingest.hl7v2 import (
    Delimiters,
    parse_message,
    split_messages,
    unescape,
)
from ontology_engine.ingest.pipeline import run_report

# A realistic ADT^A01 admit. Segments terminated with \r, as the spec requires.
ADT_A01 = (
    "MSH|^~\\&|PAS|MILPARK|ONTOLOGY|PROGNOLABS|20240314093000||ADT^A01|MSG00001|P|2.5\r"
    "EVN|A01|20240314093000\r"
    "PID|1||F001^^^MILPARK^MR||DLAMINI^JANE^M||19750314|F|||12 MAIN ST^^JOHANNESBURG^GP^2001||0821234567\r"
    "PV1|1|I|WARD3^301^1|||||||SUR||||||||V001\r"
)

ADT_A08 = (
    "MSH|^~\\&|PAS|MILPARK|ONTOLOGY|PROGNOLABS|20240315101500||ADT^A08|MSG00002|P|2.5\r"
    "PID|1||F002^^^MILPARK^MR||NCUBE^SIPHO^T||19801102|M|||5 OAK AVE^^DURBAN^KZN^4001\r"
)

ORU_TWO_RESULTS = (
    "MSH|^~\\&|LAB|MILPARK|ONTOLOGY|PROGNOLABS|20240316080000||ORU^R01|MSG00003|P|2.5\r"
    "PID|1||F001^^^MILPARK^MR||DLAMINI^JANE^M||19750314|F\r"
    "OBR|1||LAB123|FBC^Full Blood Count\r"
    "OBX|1|NM|HB^Haemoglobin||12.4|g/dL|12.0-15.0|N|||F\r"
    "OBX|2|NM|WCC^White Cell Count||11.8|10^9/L|4.0-11.0|H|||F\r"
)


# ── parser unit tests (no database) ──────────────────────────────────────────
def test_msh_off_by_one_is_handled():
    """MSH-1 IS the field separator, so MSH-9 must be the message type and not
    the field beside it. Reading MSH one position out is the classic HL7 bug."""
    flat, _ = parse_message(ADT_A01.strip().split("\r"))
    assert flat["MSH-1"] == "|"
    assert flat["MSH-2"] == "^~\\&"
    assert flat["MSH-3"] == "PAS"
    assert flat["MSH-9"] == "ADT^A01"
    assert flat["MSH-9.1"] == "ADT" and flat["MSH-9.2"] == "A01"
    assert flat["MSH-10"] == "MSG00001"


def test_ordinary_segments_are_not_offset():
    flat, _ = parse_message(ADT_A01.strip().split("\r"))
    assert flat["PID-3"] == "F001^^^MILPARK^MR"
    assert flat["PID-3.1"] == "F001"
    assert flat["PID-5.1"] == "DLAMINI" and flat["PID-5.2"] == "JANE"
    assert flat["PID-7"] == "19750314"
    assert flat["PID-8"] == "F"


def test_separators_come_from_msh_not_from_assumption():
    """An interface using non-default encoding characters must still parse."""
    exotic = (
        "MSH!@~\\&!PAS!MILPARK!ONTOLOGY!PROGNOLABS!20240314093000!!ADT@A01!MSG9!P!2.5\r"
        "PID!1!!F009@@@MILPARK@MR!!SMITH@JOHN\r"
    )
    flat, _ = parse_message(exotic.strip().split("\r"))
    assert flat["MSH-9.1"] == "ADT" and flat["MSH-9.2"] == "A01"
    assert flat["PID-5.1"] == "SMITH" and flat["PID-5.2"] == "JOHN"


@pytest.mark.parametrize("terminator", ["\r", "\n", "\r\n"])
def test_all_three_line_endings_parse(terminator):
    """The spec says \\r; real files arrive with whatever last touched them."""
    text = ADT_A01.replace("\r", terminator)
    messages = split_messages(text)
    assert len(messages) == 1
    flat, _ = parse_message(messages[0])
    assert flat["PID-5.1"] == "DLAMINI"


def test_escape_sequences_are_decoded():
    delims = Delimiters()
    assert unescape("O\\S\\BRIEN", delims) == "O^BRIEN"
    assert unescape("A\\F\\B", delims) == "A|B"
    assert unescape("line1\\.br\\line2", delims) == "line1\nline2"
    assert unescape("nothing to do", delims) == "nothing to do"


def test_repeating_segments_are_addressable():
    flat, by_segment = parse_message(ORU_TWO_RESULTS.strip().split("\r"))
    assert len(by_segment["OBX"]) == 2
    assert flat["OBX-3.1"] == "HB"          # first occurrence keeps the plain key
    assert flat["OBX(1)-3.1"] == "HB"
    assert flat["OBX(2)-3.1"] == "WCC"
    assert flat["OBX(2)-5"] == "11.8"


def test_multiple_messages_in_one_file_split_cleanly():
    messages = split_messages(ADT_A01 + ADT_A08)
    assert len(messages) == 2
    assert parse_message(messages[0])[0]["PID-3.1"] == "F001"
    assert parse_message(messages[1])[0]["PID-3.1"] == "F002"


def test_mllp_framing_bytes_are_stripped():
    """Messages captured off a socket carry MLLP framing that is not HL7."""
    framed = "\x0b" + ADT_A01 + "\x1c\r"
    flat, _ = parse_message(split_messages(framed)[0])
    assert flat["MSH-3"] == "PAS"


def test_junk_before_the_first_msh_is_discarded():
    flat, _ = parse_message(split_messages("garbage header line\r" + ADT_A01)[0])
    assert flat["MSH-9"] == "ADT^A01"


# ── the adapter driving the real pipeline ────────────────────────────────────
def _patient_type(conn):
    ot = conn.execute(
        "INSERT INTO object_type (api_name, backing_table) VALUES ('patient','patient') RETURNING id"
    ).fetchone()["id"]
    for name, dtype, required in (
        ("file_number", "text", True),
        ("surname", "text", False),
        ("first_name", "text", False),
        ("date_of_birth", "date", False),
        ("sex", "text", False),
        ("admitted_at", "timestamp", False),
    ):
        conn.execute(
            "INSERT INTO property (object_type_id, api_name, data_type, required) "
            "VALUES (%s,%s,%s,%s)", (ot, name, dtype, required))
    apply_plan(conn, build_plan(conn))
    return ot


PID_MAP = {
    "PID-3.1": "file_number",
    "PID-5.1": "surname",
    "PID-5.2": "first_name",
    "PID-7": "date_of_birth",
    "PID-8": "sex",
    "MSH-7": "admitted_at",
}


def _declare_hl7_source(conn, config, field_map=PID_MAP, natural_key=("file_number",)):
    src = conn.execute(
        "INSERT INTO source_system (api_name, adapter, config) "
        "VALUES ('pas_hl7','hl7v2',%s) RETURNING id", (json.dumps(config),)).fetchone()["id"]
    ot = conn.execute("SELECT id FROM object_type WHERE api_name='patient'").fetchone()["id"]
    conn.execute(
        "INSERT INTO source_mapping (source_system_id, object_type_id, feed, natural_key, field_map, "
        "reject_keep) VALUES (%s,%s,'adt',%s,%s,%s)",
        (src, ot, json.dumps(list(natural_key)), json.dumps(field_map),
         json.dumps(["MSH-10"])))   # rejects redact at write; the control id is declared safe


@pytest.fixture
def hl7_feed(gen, tmp_path):
    _patient_type(gen)

    def _setup(text, *, name="adt.hl7", **config):
        path = tmp_path / name
        path.write_text(text)
        gen.execute("TRUNCATE source_mapping, source_system CASCADE")
        _declare_hl7_source(gen, {"path": str(path), **config})
        return path
    return _setup


def test_hl7_flows_through_the_unchanged_pipeline(gen, hl7_feed):
    """The contract under test: a new adapter needed no pipeline change."""
    hl7_feed(ADT_A01 + ADT_A08)
    result = sync(gen, "pas_hl7", "adt")

    assert result["counts"] == {"read": 2, "inserted": 2, "updated": 0,
                                "matched": 0, "unchanged": 0, "rejected": 0}
    rows = gen.execute("SELECT * FROM patient ORDER BY file_number").fetchall()
    assert [r["file_number"] for r in rows] == ["F001", "F002"]
    assert rows[0]["surname"] == "DLAMINI" and rows[0]["first_name"] == "JANE"
    assert str(rows[0]["date_of_birth"]) == "1975-03-14"     # YYYYMMDD coerced
    assert rows[0]["admitted_at"].strftime("%Y-%m-%d %H:%M:%S") == "2024-03-14 09:30:00"


def test_hl7_rerun_converges(gen, hl7_feed):
    hl7_feed(ADT_A01 + ADT_A08)
    sync(gen, "pas_hl7", "adt")
    second = sync(gen, "pas_hl7", "adt")
    assert second["counts"]["unchanged"] == 2 and second["counts"]["inserted"] == 0
    assert gen.execute("SELECT count(*) AS n FROM patient").fetchone()["n"] == 2


def test_a08_update_revises_the_same_patient(gen, hl7_feed):
    """An A08 for a patient already admitted must update, not duplicate — the
    whole reason the natural key reads PID-3.1 rather than the message id."""
    hl7_feed(ADT_A01)
    sync(gen, "pas_hl7", "adt")
    original = gen.execute("SELECT * FROM patient").fetchone()

    corrected = ADT_A01.replace("DLAMINI^JANE^M", "MOKOENA^JANE^M")
    hl7_feed(corrected)
    result = sync(gen, "pas_hl7", "adt")

    assert result["counts"]["updated"] == 1
    rows = gen.execute("SELECT * FROM patient").fetchall()
    assert len(rows) == 1
    assert rows[0]["id"] == original["id"] and rows[0]["surname"] == "MOKOENA"


def test_message_type_filter_skips_unwanted_traffic(gen, hl7_feed):
    """A real feed carries everything; a mapping usually wants one type."""
    hl7_feed(ADT_A01 + ADT_A08 + ORU_TWO_RESULTS, message_types=["ADT^A01"])
    result = sync(gen, "pas_hl7", "adt")
    assert result["counts"]["read"] == 1 and result["counts"]["inserted"] == 1
    assert gen.execute("SELECT file_number FROM patient").fetchone()["file_number"] == "F001"


def test_filter_matches_on_message_type_family(gen, hl7_feed):
    hl7_feed(ADT_A01 + ADT_A08 + ORU_TWO_RESULTS, message_types=["ADT"])
    assert sync(gen, "pas_hl7", "adt")["counts"]["read"] == 2


def test_record_segment_yields_one_record_per_occurrence(gen, hl7_feed):
    """An ORU with two OBX results is two observations, not one blob. Keyed on
    (patient, test code) so re-running the same result set converges."""
    _obs_map = {"PID-3.1": "file_number", "OBX-3.1": "surname", "OBX-5": "first_name"}
    hl7_feed(ORU_TWO_RESULTS, record_segment="OBX")
    gen.execute("TRUNCATE source_mapping CASCADE")
    src = gen.execute("SELECT id FROM source_system WHERE api_name='pas_hl7'").fetchone()["id"]
    ot = gen.execute("SELECT id FROM object_type WHERE api_name='patient'").fetchone()["id"]
    gen.execute(
        "INSERT INTO source_mapping (source_system_id, object_type_id, feed, natural_key, field_map) "
        "VALUES (%s,%s,'adt',%s,%s)",
        (src, ot, json.dumps(["file_number", "surname"]), json.dumps(_obs_map)))

    result = sync(gen, "pas_hl7", "adt")
    assert result["counts"]["read"] == 2 and result["counts"]["inserted"] == 2
    rows = gen.execute("SELECT * FROM patient ORDER BY surname").fetchall()
    assert [(r["surname"], r["first_name"]) for r in rows] == [("HB", "12.4"), ("WCC", "11.8")]


def test_message_missing_the_natural_key_is_rejected_not_dropped(gen, hl7_feed):
    no_mrn = ADT_A01.replace("F001^^^MILPARK^MR", "")
    hl7_feed(no_mrn + ADT_A08)
    result = sync(gen, "pas_hl7", "adt")

    assert result["counts"]["rejected"] == 1 and result["counts"]["inserted"] == 1
    rejects = run_report(gen, result["run_id"])["rejects"]
    assert len(rejects) == 1
    assert rejects[0]["payload"]["MSH-10"] == "MSG00001"   # traceable to the message


def test_directory_config_reads_every_message_file(gen, tmp_path):
    _patient_type(gen)
    feed_dir = tmp_path / "adt"
    feed_dir.mkdir()
    (feed_dir / "a.hl7").write_text(ADT_A01)
    (feed_dir / "b.hl7").write_text(ADT_A08)
    _declare_hl7_source(gen, {"directory": str(tmp_path)})

    result = sync(gen, "pas_hl7", "adt")
    assert result["counts"]["inserted"] == 2


def test_dry_run_over_hl7_reports_without_writing(gen, hl7_feed):
    hl7_feed(ADT_A01 + ADT_A08)
    result = sync(gen, "pas_hl7", "adt", dry_run=True)
    assert result["counts"]["inserted"] == 2
    assert gen.execute("SELECT count(*) AS n FROM patient").fetchone()["n"] == 0
