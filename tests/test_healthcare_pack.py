"""Integration: the healthcare pack plugs into the core engine unchanged.

Proves the whole vertical-pack thesis end to end:
  load pack defs -> generator builds patient/prescription tables (RLS + PII) ->
  the prescribe action runs through the action engine, enforcing the NAPPI
  resolver and ICD-10 MIT edits in the write path -> the object runtime masks
  patient PHI from the general role.
"""

import pytest

import packs.healthcare.functions  # noqa: F401 — registers the prescribe domain function
from ontology_engine import engine
from ontology_engine.errors import ValidationError
from ontology_engine.generator import apply_plan, build_plan
from ontology_engine.runtime import repository
from packs.healthcare import pack
from packs.healthcare.validators.sa_id import luhn_check_digit


def _sa_id(yymmdd, ssss, citizen="0", a="8"):
    first12 = f"{yymmdd}{ssss}{citizen}{a}"
    return first12 + str(luhn_check_digit(first12))


def _setup(gen):
    pack.load(gen)                       # declarative registry rows
    apply_plan(gen, build_plan(gen))     # generator stands up the tables (RLS + PII + FK)
    sid = _sa_id("900101", "5009")       # male, 1990
    pid = gen.execute(
        "INSERT INTO patient (file_number, full_name, sa_id, date_of_birth, sex) "
        "VALUES ('F1','John Doe',%s,'1990-01-01','M') RETURNING id", (sid,)
    ).fetchone()["id"]
    return pid


def test_pack_generates_tables_with_pii_columns(gen):
    pack.load(gen)
    apply_plan(gen, build_plan(gen))
    cols = {r["column_name"] for r in gen.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_name='patient'"
    ).fetchall()}
    assert {"id", "file_number", "full_name", "sa_id", "date_of_birth", "sex"} <= cols
    # prescription got its link FK column from the one_to_many link
    pcols = {r["column_name"] for r in gen.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_name='prescription'"
    ).fetchall()}
    assert "patient_id" in pcols


def test_prescribe_resolves_nappi_validates_icd_and_audits(gen):
    pid = _setup(gen)
    inv = engine.execute(
        gen, "prescribe",
        {"patient_id": str(pid), "drug_text": "Panado 500mg", "icd10_code": "I10", "quantity": 2},
        "dr.smith")

    rx = gen.execute("SELECT * FROM prescription WHERE patient_id=%s", (pid,)).fetchone()
    assert rx["nappi_code"] == "3001570"          # resolved from free text
    assert rx["icd10_code"] == "I10" and rx["quantity"] == 2
    # audited through the same path as any action
    assert gen.execute(
        "SELECT actor FROM audit_log WHERE invocation_id=%s", (inv,)
    ).fetchone()["actor"] == "dr.smith"


def test_invalid_diagnosis_is_rejected_in_write_path(gen):
    pid = _setup(gen)
    # O80 (delivery) is female-only; the patient is male -> MIT edit fails -> rollback
    with pytest.raises(ValidationError):
        engine.execute(
            gen, "prescribe",
            {"patient_id": str(pid), "drug_text": "Panado", "icd10_code": "O80"},
            "dr.smith")
    assert gen.execute(
        "SELECT count(*) AS n FROM prescription WHERE icd10_code='O80'"
    ).fetchone()["n"] == 0                          # nothing persisted


def test_unresolvable_drug_is_rejected(gen):
    pid = _setup(gen)
    with pytest.raises(ValidationError):
        engine.execute(
            gen, "prescribe",
            {"patient_id": str(pid), "drug_text": "xyzzy nonsense", "icd10_code": "I10"},
            "dr.smith")


def test_patient_phi_is_masked_from_general_role(gen):
    pid = _setup(gen)
    as_read = repository.list_objects(gen, "app_read", "patient")
    assert as_read and "full_name" not in as_read[0] and "sa_id" not in as_read[0]
    assert "file_number" in as_read[0]              # non-PII still visible

    as_pii = repository.list_objects(gen, "app_pii", "patient")
    assert as_pii[0]["full_name"] == "John Doe" and as_pii[0]["sa_id"]
