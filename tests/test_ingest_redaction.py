"""The reject store redacts at write — these tests hand it personal values and
then look for them everywhere a reject leaves a trace.

The old posture stored the RAW source record verbatim (full PID segments
included) with "purge after triage" as the mitigation. The new posture is
fail-closed: a stored value survives only when the registry says it is safe —
the field maps to a NON-personal property, or the mapping's reject_keep
declares it. Keys always survive, because triage's commonest question ("is the
column even there, or renamed?") needs names, not values. And the REASON string
is covered too: a coercion failure on a personal field must not quote the value
it refused.
"""

import json

import pytest

from ontology_engine.errors import UnknownSource
from ontology_engine.ingest import sync
from ontology_engine.ingest.pipeline import run_report
from ontology_engine.privacy import REDACTED


@pytest.fixture
def pii_feed(gen, tmp_path):
    """A patient feed whose export carries personal columns: DOB maps to a pii
    property, Name maps to a pii property, FileNo (the natural key) does not —
    and 'Physician', a column nothing maps, rides along in the export."""
    from ontology_engine.generator import apply_plan, build_plan

    ot = gen.execute(
        "INSERT INTO object_type (api_name, backing_table) "
        "VALUES ('patient','patient') RETURNING id").fetchone()["id"]
    for name, dtype, pii in (("file_number", "text", False),
                             ("full_name", "text", True),
                             ("date_of_birth", "date", True)):
        gen.execute(
            "INSERT INTO property (object_type_id, api_name, data_type, pii_flag) "
            "VALUES (%s,%s,%s,%s)", (ot, name, dtype, pii))
    apply_plan(gen, build_plan(gen))

    def _declare(rows, natural_key=("file_number",), reject_keep=()):
        path = tmp_path / "patients.csv"
        cols = list(rows[0])
        path.write_text("\n".join(
            [",".join(cols)] + [",".join(str(r[c]) for c in cols) for r in rows]))
        src = gen.execute(
            "INSERT INTO source_system (api_name, adapter, config) "
            "VALUES ('pas','flat_file',%s) "
            "ON CONFLICT (api_name) DO UPDATE SET config=EXCLUDED.config "
            "RETURNING id",
            (json.dumps({"path": str(path)}),)).fetchone()["id"]
        gen.execute(
            "INSERT INTO source_mapping (source_system_id, object_type_id, feed, "
            "natural_key, field_map, reject_keep) VALUES (%s,%s,'patients',%s,%s,%s) "
            "ON CONFLICT (source_system_id, feed) DO UPDATE SET "
            "natural_key=EXCLUDED.natural_key, field_map=EXCLUDED.field_map, "
            "reject_keep=EXCLUDED.reject_keep",
            (src, ot, json.dumps(list(natural_key)),
             json.dumps({"FileNo": "file_number", "Name": "full_name",
                         "DOB": "date_of_birth"}),
             json.dumps(list(reject_keep))))

    return _declare


def _only_reject(gen, result):
    rejects = run_report(gen, result["run_id"])["rejects"]
    assert len(rejects) == 1
    return rejects[0]


# ── the payload ──────────────────────────────────────────────────────────────
def test_personal_and_unmapped_values_never_reach_the_reject_store(gen, pii_feed):
    """One bad DOB forces a reject. The stored payload must keep every key,
    keep the non-personal natural key verbatim, and hold NO personal value —
    not in the mapped pii columns, and not in the unmapped free-rider column
    core cannot classify."""
    pii_feed([{"FileNo": "F1", "Name": "Jane Dlamini",
               "DOB": "not-a-date", "Physician": "Dr T. Nkosi"}])
    result = sync(gen, "pas", "patients")
    assert result["counts"]["rejected"] == 1

    row = _only_reject(gen, result)
    payload = row["payload"]
    assert set(payload) == {"FileNo", "Name", "DOB", "Physician"}, \
        "every KEY must survive — a missing key reads as 'column absent'"
    assert payload["FileNo"] == "F1"
    assert payload["Name"] == REDACTED
    assert payload["DOB"] == REDACTED, "the failing value is still a birth date"
    assert payload["Physician"] == REDACTED, \
        "unmapped columns can hold anything; core cannot know, so it must not keep"


def test_the_reason_withholds_the_personal_value_it_refused(gen, pii_feed):
    """The reject REASON is read by the people masking exists to mask from. A
    failure on a personal field names the field and the type — never the value."""
    pii_feed([{"FileNo": "F1", "Name": "Jane", "DOB": "1975/03/14 maybe",
               "Physician": "x"}])
    row = _only_reject(gen, sync(gen, "pas", "patients"))
    assert "date_of_birth" not in row["reason"]  # coercion names the SOURCE field
    assert "DOB" in row["reason"]
    assert "1975" not in row["reason"]
    assert "withheld" in row["reason"]


def test_a_failure_on_a_nonpersonal_field_keeps_its_diagnostic(gen, pii_feed):
    """Redaction must not cost the diagnostics it does not have to: a bad value
    in a NON-personal field is still quoted verbatim in the reason, because
    'what exact string did the export send?' is the whole point of triage."""
    from ontology_engine.ingest.mapping import coerce
    from ontology_engine.errors import RecordRejected

    with pytest.raises(RecordRejected) as e:
        coerce("twelve", "integer", "Qty")
    assert "'twelve'" in str(e.value)


def test_reject_keep_is_a_declaration_and_survives_verbatim(gen, pii_feed):
    """The mapping may declare specific source fields safe to keep — the HL7
    message control id is the motivating case. Declared: kept verbatim."""
    pii_feed([{"FileNo": "F1", "Name": "Jane", "DOB": "bad",
               "Physician": "x", "MsgId": "MSG0042"}],
             reject_keep=("MsgId",))
    row = _only_reject(gen, sync(gen, "pas", "patients"))
    assert row["payload"]["MsgId"] == "MSG0042"
    assert row["payload"]["Name"] == REDACTED


def test_reject_keep_may_not_name_a_personal_field(gen, pii_feed):
    """A keep-declaration on a field that maps to a personal property would
    quietly re-open the leak — refused at mapping load, before any record."""
    pii_feed([{"FileNo": "F1", "Name": "Jane", "DOB": "bad"}],
             reject_keep=("Name",))
    with pytest.raises(UnknownSource, match="personal"):
        sync(gen, "pas", "patients")


def test_a_personal_natural_key_is_withheld_from_the_reject_row(gen, pii_feed):
    """A feed keyed on a personal identifier must not smuggle it out through
    the reject row's natural_key column."""
    pii_feed([{"FileNo": "F1", "Name": "Jane Dlamini", "DOB": "bad"}],
             natural_key=("full_name",))
    row = _only_reject(gen, sync(gen, "pas", "patients"))
    assert row["natural_key"] in (None, REDACTED)
    assert "Jane" not in (row["natural_key"] or "")
