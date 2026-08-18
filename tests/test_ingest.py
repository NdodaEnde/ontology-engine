"""Adversarial tests for the ingest pipeline.

The headline invariant: **re-running a feed converges, it does not duplicate.**
A nightly sync that doubles the patient table on its second night is the single
most expensive way to lose a pilot, so most of these tests are about running the
same file twice and proving the world is the same afterwards.

Everything here is registry-driven — the tests declare object types and mappings
at runtime and the pipeline discovers them. Nothing about patients, files, or
any vertical is hardcoded in core.
"""

import json

import pytest

from ontology_engine.errors import UnknownAdapter, UnknownSource
from ontology_engine.generator import apply_plan, build_plan
from ontology_engine.ingest import register_adapter, sync
from ontology_engine.ingest.pipeline import run_report

HEADER = "FileNo,Name,DOB,Active,Visits"
ROW_A = "F001,Jane Dlamini,1975-03-14,Y,3"
ROW_B = "F002,Sipho Ncube,1980/11/02,N,7"


# ── fixtures ─────────────────────────────────────────────────────────────────
def _patient_type(conn):
    ot = conn.execute(
        "INSERT INTO object_type (api_name, backing_table) VALUES ('patient','patient') RETURNING id"
    ).fetchone()["id"]
    for name, dtype, required in (
        ("file_number", "text", True),
        ("full_name", "text", False),
        ("date_of_birth", "date", False),
        ("active", "boolean", False),
        ("visits", "integer", False),
    ):
        conn.execute(
            "INSERT INTO property (object_type_id, api_name, data_type, required) "
            "VALUES (%s,%s,%s,%s)", (ot, name, dtype, required))
    apply_plan(conn, build_plan(conn))
    return ot


FIELD_MAP = {"FileNo": "file_number", "Name": "full_name",
             "DOB": "date_of_birth", "Active": "active", "Visits": "visits"}


def _declare_source(conn, path, field_map=None, natural_key=("file_number",), adapter="flat_file"):
    src = conn.execute(
        "INSERT INTO source_system (api_name, adapter, config) VALUES ('pas',%s,%s) RETURNING id",
        (adapter, json.dumps({"path": str(path)}))).fetchone()["id"]
    ot = conn.execute("SELECT id FROM object_type WHERE api_name='patient'").fetchone()["id"]
    conn.execute(
        "INSERT INTO source_mapping (source_system_id, object_type_id, feed, natural_key, field_map) "
        "VALUES (%s,%s,'patients',%s,%s)",
        (src, ot, json.dumps(list(natural_key)),
         json.dumps(FIELD_MAP if field_map is None else field_map)))
    return src


@pytest.fixture
def csv_file(tmp_path):
    def _write(*rows, header=HEADER, name="patients.csv", encoding="utf-8"):
        path = tmp_path / name
        path.write_text("\n".join([header, *rows]) + "\n", encoding=encoding)
        return path
    return _write


@pytest.fixture
def patients(gen, csv_file):
    """A generated patient table plus a declared flat-file source."""
    _patient_type(gen)

    def _setup(*rows, **kw):
        path = csv_file(*rows, **{k: v for k, v in kw.items() if k in ("header", "name", "encoding")})
        gen.execute("TRUNCATE source_mapping, source_system CASCADE")
        _declare_source(gen, path, field_map=kw.get("field_map"),
                        natural_key=kw.get("natural_key", ("file_number",)),
                        adapter=kw.get("adapter", "flat_file"))
        return path
    return _setup


def _patients(conn):
    return conn.execute("SELECT * FROM patient ORDER BY file_number").fetchall()


# ── the headline invariant ───────────────────────────────────────────────────
def test_rerun_converges_and_does_not_duplicate(gen, patients):
    patients(ROW_A, ROW_B)

    first = sync(gen, "pas", "patients")
    assert first["counts"] == {"read": 2, "inserted": 2, "updated": 0,
                               "unchanged": 0, "rejected": 0}
    assert len(_patients(gen)) == 2

    second = sync(gen, "pas", "patients")
    assert second["counts"]["inserted"] == 0
    assert second["counts"]["unchanged"] == 2
    assert len(_patients(gen)) == 2          # the whole point


def test_first_sync_inserts_and_records_provenance(gen, patients):
    patients(ROW_A)
    sync(gen, "pas", "patients")

    row = _patients(gen)[0]
    assert row["full_name"] == "Jane Dlamini"
    prov = gen.execute("SELECT * FROM ingest_record").fetchall()
    assert len(prov) == 1
    assert prov[0]["source_system"] == "pas" and prov[0]["feed"] == "patients"
    assert prov[0]["target_table"] == "patient"
    assert prov[0]["target_id"] == str(row["id"])


def test_changed_source_value_updates_the_same_object(gen, patients):
    patients(ROW_A)
    sync(gen, "pas", "patients")
    original_id = _patients(gen)[0]["id"]

    patients("F001,Jane Mokoena,1975-03-14,Y,4")     # married, one more visit
    result = sync(gen, "pas", "patients")

    assert result["counts"] == {"read": 1, "inserted": 0, "updated": 1,
                                "unchanged": 0, "rejected": 0}
    rows = _patients(gen)
    assert len(rows) == 1
    assert rows[0]["id"] == original_id              # same object, not a new one
    assert rows[0]["full_name"] == "Jane Mokoena" and rows[0]["visits"] == 4


def test_value_cleared_at_source_is_cleared_here(gen, patients):
    """An ontology that keeps asserting what the source no longer says is worse
    than one that says nothing."""
    patients(ROW_A)
    sync(gen, "pas", "patients")
    patients("F001,Jane Dlamini,,Y,3")               # DOB removed upstream
    sync(gen, "pas", "patients")
    assert _patients(gen)[0]["date_of_birth"] is None


# ── type coercion ────────────────────────────────────────────────────────────
def test_coercion_handles_the_formats_real_exports_emit(gen, patients):
    patients(ROW_A, ROW_B)
    sync(gen, "pas", "patients")
    a, b = _patients(gen)

    assert str(a["date_of_birth"]) == "1975-03-14"    # ISO
    assert str(b["date_of_birth"]) == "1980-11-02"    # slash-separated
    assert a["active"] is True and b["active"] is False   # Y / N
    assert a["visits"] == 3 and isinstance(a["visits"], int)


def test_uncoercible_value_is_rejected_naming_the_field(gen, patients):
    patients(ROW_A, "F003,Bad Row,not-a-date,Y,1")
    result = sync(gen, "pas", "patients")

    assert result["counts"]["inserted"] == 1 and result["counts"]["rejected"] == 1
    assert len(_patients(gen)) == 1                   # the good row still landed
    rejects = run_report(gen, result["run_id"])["rejects"]
    assert len(rejects) == 1
    assert "DOB" in rejects[0]["reason"] and "date" in rejects[0]["reason"]
    assert rejects[0]["payload"]["FileNo"] == "F003"  # the raw record is preserved


def test_one_bad_record_does_not_abort_the_run(gen, patients):
    patients(ROW_A, "F003,Bad,not-a-date,Y,1", ROW_B, "F004,Worse,2020-01-01,MAYBE,2")
    result = sync(gen, "pas", "patients")
    assert result["status"] == "succeeded"
    assert result["counts"] == {"read": 4, "inserted": 2, "updated": 0,
                                "unchanged": 0, "rejected": 2}


# ── rejects that protect the natural key ─────────────────────────────────────
def test_empty_natural_key_is_rejected_not_guessed(gen, patients):
    patients(",No File Number,1990-01-01,Y,1")
    result = sync(gen, "pas", "patients")
    assert result["counts"]["rejected"] == 1 and result["counts"]["inserted"] == 0
    reason = run_report(gen, result["run_id"])["rejects"][0]["reason"]
    assert "required field(s) empty" in reason or "natural key" in reason


def test_composite_natural_key(gen, patients):
    """Two practices can both have a file 001 — the key must be able to say so."""
    patients("F001,Jane,1975-03-14,Y,3", "F001,Other Jane,1980-01-01,Y,1",
             header="FileNo,Name,DOB,Active,Visits")
    # with file_number alone the second row COLLIDES onto the first
    result = sync(gen, "pas", "patients")
    assert result["counts"]["inserted"] == 1 and result["counts"]["updated"] == 1
    assert len(_patients(gen)) == 1


# ── mapping errors surface before anything runs ──────────────────────────────
def test_mapping_to_unknown_property_fails_loudly(gen, patients):
    patients(ROW_A, field_map={**FIELD_MAP, "Ward": "ward_name"})
    with pytest.raises(UnknownSource, match="unknown propert"):
        sync(gen, "pas", "patients")
    assert gen.execute("SELECT count(*) AS n FROM ingest_run").fetchone()["n"] == 0


def test_unmapped_required_property_fails_loudly(gen, patients):
    """file_number is required but nothing maps to it. Every insert would fail
    as a raw NOT NULL violation partway through the run; it must be one clear
    sentence about the mapping instead. (The natural key is pointed at a mapped
    property so THAT check doesn't fire first and mask this one.)"""
    patients(ROW_A, field_map={"Name": "full_name"}, natural_key=("full_name",))
    with pytest.raises(UnknownSource, match="required propert"):
        sync(gen, "pas", "patients")


def test_natural_key_no_source_field_maps_to_fails_loudly(gen, patients):
    patients(ROW_A, natural_key=("date_of_birth", "sex_not_mapped"))
    with pytest.raises(UnknownSource, match="natural_key"):
        sync(gen, "pas", "patients")


def test_unknown_source_and_unknown_adapter(gen, patients):
    patients(ROW_A, adapter="carrier_pigeon")
    with pytest.raises(UnknownAdapter):
        sync(gen, "pas", "patients")
    with pytest.raises(UnknownSource):
        sync(gen, "no_such_source", "patients")
    with pytest.raises(UnknownSource):
        sync(gen, "pas", "no_such_feed")


# ── the client-facing behaviours ─────────────────────────────────────────────
def test_dry_run_reports_without_writing(gen, patients):
    patients(ROW_A, ROW_B, "F003,Bad,not-a-date,Y,1")
    result = sync(gen, "pas", "patients", dry_run=True)

    assert result["dry_run"] is True
    assert result["counts"] == {"read": 3, "inserted": 2, "updated": 0,
                                "unchanged": 0, "rejected": 1}
    assert _patients(gen) == []                        # nothing touched
    assert gen.execute("SELECT count(*) AS n FROM ingest_record").fetchone()["n"] == 0
    # but the problems ARE reported — that is the whole point of the dry run
    assert len(run_report(gen, result["run_id"])["rejects"]) == 1


def test_unmapped_source_columns_are_ignored(gen, patients):
    """A client adding a column to their export must not break a running feed."""
    patients("F001,Jane Dlamini,1975-03-14,Y,3,SOMETHING NEW",
             header=HEADER + ",NewColumn")
    result = sync(gen, "pas", "patients")
    assert result["counts"]["inserted"] == 1
    assert _patients(gen)[0]["full_name"] == "Jane Dlamini"


def test_excel_bom_does_not_corrupt_the_first_column(gen, patients):
    """Excel writes a BOM. Without utf-8-sig the first header becomes
    '﻿FileNo', nothing maps to it, and every row fails for an invisible
    reason — a genuinely nasty half-day at a client site."""
    patients(ROW_A, encoding="utf-8-sig")
    result = sync(gen, "pas", "patients")
    assert result["counts"]["inserted"] == 1
    assert _patients(gen)[0]["file_number"] == "F001"


def test_run_ledger_records_what_happened(gen, patients):
    patients(ROW_A, ROW_B)
    result = sync(gen, "pas", "patients")
    run = run_report(gen, result["run_id"])["run"]
    assert run["status"] == "succeeded" and run["finished_at"] is not None
    assert run["counts"]["inserted"] == 2
    assert run["source_system"] == "pas" and run["feed"] == "patients"


def test_provenance_row_outliving_its_object_reinserts(gen, patients):
    """Someone deletes the target row out of band. The next sync must restore
    it rather than silently reporting an update that changed nothing."""
    patients(ROW_A)
    sync(gen, "pas", "patients")
    gen.execute("DELETE FROM patient")
    patients("F001,Jane Dlamini,1975-03-14,Y,9")       # changed, so hash differs

    result = sync(gen, "pas", "patients")
    assert result["counts"]["inserted"] == 1
    rows = _patients(gen)
    assert len(rows) == 1 and rows[0]["visits"] == 9
    # provenance still points at exactly one live object
    assert gen.execute("SELECT count(*) AS n FROM ingest_record").fetchone()["n"] == 1
    assert gen.execute("SELECT target_id FROM ingest_record").fetchone()["target_id"] == str(rows[0]["id"])


def test_missing_source_file_fails_the_run_visibly(gen, patients):
    patients(ROW_A)
    gen.execute("UPDATE source_system SET config = '{\"path\": \"/nope/missing.csv\"}'")
    with pytest.raises(FileNotFoundError):
        sync(gen, "pas", "patients")
    run = gen.execute("SELECT * FROM ingest_run ORDER BY started_at DESC LIMIT 1").fetchone()
    assert run["status"] == "failed" and "missing.csv" in run["error"]


# ── the adapter contract stays open ──────────────────────────────────────────
def test_a_new_adapter_needs_no_core_change(gen, patients):
    """The horizontal thesis, tested: a second source shape plugs in by
    registering a reader, with zero pipeline changes."""
    @register_adapter("in_memory_test")
    class InMemory:
        def read(self, config, feed):
            yield {"FileNo": "F900", "Name": "From Memory",
                   "DOB": "2001-09-09", "Active": "true", "Visits": "1"}

    patients(ROW_A, adapter="in_memory_test")
    result = sync(gen, "pas", "patients")
    assert result["counts"]["inserted"] == 1
    assert _patients(gen)[0]["full_name"] == "From Memory"


# ── link resolution: ambiguity and scope (found by review) ───────────────────
def test_ambiguous_link_match_is_rejected_not_guessed(gen, csv_file):
    """Two rows share the match value. fetchone() would pick one arbitrarily and
    attach the record to the wrong parent with no error — worse than no
    attachment. The record must be rejected with a reason naming the ambiguity."""
    _patient_type(gen)
    dept = gen.execute(
        "INSERT INTO object_type (api_name, backing_table) VALUES ('clinic','clinic') RETURNING id"
    ).fetchone()["id"]
    gen.execute("INSERT INTO property (object_type_id, api_name, data_type) "
                "VALUES (%s,'code','text')", (dept,))
    pat = gen.execute("SELECT id FROM object_type WHERE api_name='patient'").fetchone()["id"]
    gen.execute(
        "INSERT INTO link_type (api_name, from_type, to_type, cardinality, join_mechanism, fk_property) "
        "VALUES ('clinic_patients',%s,%s,'one_to_many','fk_column','clinic_id')", (dept, pat))
    apply_plan(gen, build_plan(gen))
    gen.execute("INSERT INTO clinic (code) VALUES ('C1'), ('C1')")   # the ambiguity

    path = csv_file("F001,Jane,1975-03-14,Y,3", header=HEADER)
    gen.execute("TRUNCATE source_mapping, source_system CASCADE")
    src = gen.execute(
        "INSERT INTO source_system (api_name, adapter, config) VALUES ('pas','flat_file',%s) RETURNING id",
        (json.dumps({"path": str(path)}),)).fetchone()["id"]
    gen.execute(
        "INSERT INTO source_mapping (source_system_id, object_type_id, feed, natural_key, field_map, link_map) "
        "VALUES (%s,%s,'patients',%s,%s,%s)",
        (src, pat, json.dumps(["file_number"]),
         json.dumps({"FileNo": "file_number", "Name": "full_name"}),
         json.dumps({"Name": {"link": "clinic_patients", "match": "code", "optional": True}})))
    # abuse Name='Jane'? need match value C1 — use FileNo? map a constant col:
    gen.execute("UPDATE source_mapping SET link_map=%s",
                (json.dumps({"Clinic": {"link": "clinic_patients", "match": "code",
                                        "optional": True}}),))
    path.write_text("FileNo,Name,DOB,Active,Visits,Clinic\nF001,Jane,1975-03-14,Y,3,C1\n")

    result = sync(gen, "pas", "patients")
    assert result["counts"]["rejected"] == 1 and result["counts"]["inserted"] == 0
    reason = run_report(gen, result["run_id"])["rejects"][0]["reason"]
    assert "ambiguous" in reason
    # optional does NOT excuse ambiguity — a wrong attachment is not a missing one


def test_scope_validation_fails_loudly_before_the_run(gen, patients):
    """A scope that references a non-link column or an unknown target column is
    a MAPPING bug and must be one clear error at load, not a per-record storm."""
    patients(ROW_A)
    gen.execute("UPDATE source_mapping SET link_map=%s",
                (json.dumps({"FileNo": {"link": "no_such_link", "match": "x",
                                        "scope": {"a": "b"}}}),))
    with pytest.raises(UnknownSource, match="unknown link"):
        sync(gen, "pas", "patients")


def test_update_mode_is_validated_in_code_not_only_by_the_constraint(gen, patients):
    """The ALTER-path tenant predates the CHECK constraint. Code must fail
    closed on a value it does not recognise, because _update_object treating a
    typo as merge would silently stop clearing values on a full export."""
    patients(ROW_A)
    gen.execute("ALTER TABLE source_mapping DROP CONSTRAINT source_mapping_update_mode_ck")
    try:
        gen.execute("UPDATE source_mapping SET update_mode = 'Replace'")
        with pytest.raises(UnknownSource, match="update_mode"):
            sync(gen, "pas", "patients")
    finally:
        gen.execute("UPDATE source_mapping SET update_mode = 'replace'")
        gen.execute("ALTER TABLE source_mapping ADD CONSTRAINT source_mapping_update_mode_ck "
                    "CHECK (update_mode IN ('replace','merge','append'))")
