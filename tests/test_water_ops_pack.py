"""Integration: the water-ops pack plugs into the core engine unchanged.

Same thesis as test_healthcare_pack, second vertical:
  load pack defs -> generator builds the works/unit/sample/result tables (FKs +
  RLS + PII) -> record_lab_result runs through the action engine, enforcing the
  determinand resolver and discharge limits in the write path -> exceedances are
  recorded and flagged, garbage is refused -> discharger contact details are
  masked from the general role.
"""

import pytest

import packs.water_ops.functions  # noqa: F401 — registers the record_lab_result function
from ontology_engine import engine
from ontology_engine.errors import ValidationError
from ontology_engine.generator import apply_plan, build_plan
from ontology_engine.runtime import repository
from packs.water_ops import pack


def _setup(gen):
    pack.load(gen)                       # declarative registry rows
    apply_plan(gen, build_plan(gen))     # generator stands up the tables
    works_id = gen.execute(
        "INSERT INTO treatment_works (works_code, name, design_capacity_ml_day) "
        "VALUES ('WCW01', 'Pilot Works', 45) RETURNING id").fetchone()["id"]
    unit_id = gen.execute(
        "INSERT INTO process_unit (works_id, unit_code, unit_type) "
        "VALUES (%s, 'FE-01', 'final_effluent') RETURNING id", (works_id,)).fetchone()["id"]
    sample_id = gen.execute(
        "INSERT INTO lab_sample (unit_id, sample_number, sample_point) "
        "VALUES (%s, 'S-0001', 'final_effluent') RETURNING id", (unit_id,)).fetchone()["id"]
    return works_id, sample_id


def test_pack_generates_tables_with_link_fk_columns(gen):
    pack.load(gen)
    apply_plan(gen, build_plan(gen))
    unit_cols = {r["column_name"] for r in gen.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_name='process_unit'"
    ).fetchall()}
    assert "works_id" in unit_cols                  # works -> units link
    result_cols = {r["column_name"] for r in gen.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_name='lab_result'"
    ).fetchall()}
    assert {"sample_id", "determinand_code", "value", "exceedance"} <= result_cols
    # the concept note's inflow edge: the discharger row carries works_id
    disch_cols = {r["column_name"] for r in gen.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_name='discharger'"
    ).fetchall()}
    assert "works_id" in disch_cols


def test_record_lab_result_resolves_determinand_and_audits(gen):
    _, sample_id = _setup(gen)
    inv = engine.execute(
        gen, "record_lab_result",
        {"sample_id": str(sample_id), "determinand_text": "Chemical Oxygen Demand",
         "value": 40},
        "lab.tech")

    row = gen.execute("SELECT * FROM lab_result WHERE sample_id=%s", (sample_id,)).fetchone()
    assert row["determinand_code"] == "COD"        # resolved from free text
    assert row["exceedance"] is False              # 40 <= general limit of 75
    # audited through the same path as any action
    assert gen.execute(
        "SELECT actor FROM audit_log WHERE invocation_id=%s", (inv,)
    ).fetchone()["actor"] == "lab.tech"


def test_exceedance_is_recorded_and_flagged_not_refused(gen):
    _, sample_id = _setup(gen)
    # 120 mg/L COD is over the general limit — real water really left the works,
    # so the result must PERSIST, flagged, rather than be rejected.
    engine.execute(
        gen, "record_lab_result",
        {"sample_id": str(sample_id), "determinand_code": "COD", "value": 120},
        "lab.tech")
    row = gen.execute("SELECT * FROM lab_result WHERE sample_id=%s", (sample_id,)).fetchone()
    assert row["exceedance"] is True


def test_unresolvable_determinand_is_rejected(gen):
    _, sample_id = _setup(gen)
    with pytest.raises(ValidationError):
        engine.execute(
            gen, "record_lab_result",
            {"sample_id": str(sample_id), "determinand_text": "xyzzy frobnicator",
             "value": 1},
            "lab.tech")
    assert gen.execute("SELECT count(*) AS n FROM lab_result").fetchone()["n"] == 0


def test_unit_mismatch_is_rejected_in_write_path(gen):
    _, sample_id = _setup(gen)
    with pytest.raises(ValidationError):
        engine.execute(
            gen, "record_lab_result",
            {"sample_id": str(sample_id), "determinand_code": "FC", "value": 500,
             "unit": "mg/L"},
            "lab.tech")
    assert gen.execute("SELECT count(*) AS n FROM lab_result").fetchone()["n"] == 0


def test_discharger_contact_is_masked_from_general_role(gen):
    works_id, _ = _setup(gen)
    gen.execute(
        "INSERT INTO discharger (works_id, discharger_code, name, category, "
        "contact_name, contact_phone) "
        "VALUES (%s, 'D01', 'Acme Chemicals', 'industrial', 'Thandi M', '011 555 0100')",
        (works_id,))
    as_read = repository.list_objects(gen, "app_read", "discharger")
    assert as_read and "contact_name" not in as_read[0] and "contact_phone" not in as_read[0]
    assert as_read[0]["discharger_code"] == "D01"   # operational fields still visible

    as_pii = repository.list_objects(gen, "app_pii", "discharger")
    assert as_pii[0]["contact_name"] == "Thandi M"
