"""The bed-occupancy ontology, fed by a real ADT stream.

This is the Clinix pilot shape: admissions, transfers and discharges arriving as
HL7 events, converging onto encounter objects you can compute occupancy from.

Two properties carry the pilot:

  1. An A01 admit and a later A03 discharge for the SAME visit converge onto ONE
     encounter — because the natural key is the visit number, not the message.
     The discharge completes the admission instead of creating a second one.

  2. The discharge must not blank the admission time. ADT is an event stream, so
     each message is partial; replace semantics would destroy the very field the
     occupancy model is built on.
"""

import pytest

from ontology_engine.errors import UnknownSource
from ontology_engine.generator import apply_plan, build_plan
from ontology_engine.ingest import sync
from ontology_engine.ingest.pipeline import run_report
from packs.healthcare import pack

def pv1(fields: dict) -> str:
    """Build a PV1 by FIELD NUMBER rather than by counting pipes.

    PV1-44 is the admission time and sits 44 separators along. Hand-writing that
    is how you end up debugging the parser for an hour over a segment that was
    miscounted in the test — which is exactly what happened here."""
    parts = ["PV1"] + [""] * max(fields)
    for index, value in fields.items():
        parts[index] = value
    return "|".join(parts)


def msh(event: str, control: str, when: str) -> str:
    return (f"MSH|^~\\&|PAS|CLINIX|ONTOLOGY|PROGNOLABS|{when}||{event}|{control}|P|2.5")


# One visit (V900): admitted to Ward 3 bed 301A, transferred to ICU, discharged.
ADMIT = "\r".join([
    msh("ADT^A01", "M1", "20240311073000"),
    "PID|1||F001^^^CLINIX^MR||DLAMINI^JANE^M||19750314|F|||||||||||7503145012087",
    pv1({1: "1", 2: "I", 3: "WARD3^301^301A^CLINIX", 4: "R", 10: "SUR",
         19: "V900", 44: "20240311073000"}),
]) + "\r"

TRANSFER = "\r".join([
    msh("ADT^A02", "M2", "20240313110000"),
    "PID|1||F001^^^CLINIX^MR||DLAMINI^JANE^M||19750314|F",
    pv1({1: "1", 2: "I", 3: "ICU^12^12B^CLINIX", 4: "R", 10: "CRIT", 19: "V900"}),
]) + "\r"

DISCHARGE = "\r".join([
    msh("ADT^A03", "M3", "20240318140000"),
    "PID|1||F001^^^CLINIX^MR||DLAMINI^JANE^M||19750314|F",
    pv1({1: "1", 2: "I", 3: "ICU^12^12B^CLINIX", 4: "R", 10: "CRIT",
         19: "V900", 36: "01", 45: "20240318140000"}),
]) + "\r"

SECOND_PATIENT = "\r".join([
    msh("ADT^A01", "M4", "20240312090000"),
    "PID|1||F002^^^CLINIX^MR||NCUBE^SIPHO^T||19801102|M",
    pv1({1: "1", 2: "I", 3: "WARD3^302^302A^CLINIX", 4: "E", 10: "MED",
         19: "V901", 44: "20240312090000"}),
]) + "\r"


@pytest.fixture
def clinix(gen, tmp_path):
    """Healthcare pack loaded, tables generated, wards and beds seeded."""
    pack.load(gen)
    apply_plan(gen, build_plan(gen))

    for code, name, discipline, capacity in (
        ("WARD3", "Surgical Ward 3", "SUR", 24),
        ("ICU", "Intensive Care", "CRIT", 8),
    ):
        gen.execute(
            "INSERT INTO ward (ward_code, name, discipline, bed_capacity) VALUES (%s,%s,%s,%s)",
            (code, name, discipline, capacity))
    ward3 = gen.execute("SELECT id FROM ward WHERE ward_code='WARD3'").fetchone()["id"]
    icu = gen.execute("SELECT id FROM ward WHERE ward_code='ICU'").fetchone()["id"]
    for bed, ward in (("301A", ward3), ("302A", ward3), ("12B", icu)):
        gen.execute("INSERT INTO bed (bed_number, ward_id, active) VALUES (%s,%s,true)",
                    (bed, ward))

    def _feed(*messages, name="adt.hl7"):
        path = tmp_path / name
        path.write_text("".join(messages))
        gen.execute("TRUNCATE source_mapping, source_system CASCADE")
        pack.install_adt_source(gen, "clinix_pas", {"path": str(path)})
        return path
    return _feed


def _encounters(conn):
    return conn.execute("SELECT * FROM encounter ORDER BY encounter_number").fetchall()


# ── the ontology stands up ───────────────────────────────────────────────────
def test_pack_declares_the_occupancy_ontology(clinix, gen):
    clinix(ADMIT)
    types = {r["api_name"] for r in gen.execute("SELECT api_name FROM object_type").fetchall()}
    assert {"patient", "encounter", "ward", "bed"} <= types

    links = {r["api_name"] for r in gen.execute("SELECT api_name FROM link_type").fetchall()}
    assert {"patient_encounters", "ward_encounters", "bed_encounters", "ward_beds"} <= links


def test_occupancy_data_carries_no_personal_information(clinix, gen):
    """The POPIA answer for this pilot: an analyst can compute occupancy across
    the whole hospital without being able to see whose admissions they are."""
    clinix(ADMIT)
    pii = {r["api_name"] for r in gen.execute(
        "SELECT p.api_name FROM property p JOIN object_type o ON o.id = p.object_type_id "
        "WHERE o.api_name = 'encounter' AND p.pii_flag").fetchall()}
    assert pii == {"discharge_disposition"}          # the only clinical field

    for object_type in ("ward", "bed"):
        assert gen.execute(
            "SELECT count(*) AS n FROM property p JOIN object_type o ON o.id = p.object_type_id "
            "WHERE o.api_name = %s AND p.pii_flag", (object_type,)).fetchone()["n"] == 0


# ── ADT through the pipeline ─────────────────────────────────────────────────
def test_admit_creates_a_linked_encounter(clinix, gen):
    clinix(ADMIT)
    assert sync(gen, "clinix_pas", "patients")["counts"]["inserted"] == 1
    assert sync(gen, "clinix_pas", "encounters")["counts"]["inserted"] == 1

    enc = _encounters(gen)[0]
    assert enc["encounter_number"] == "V900"
    assert enc["admitted_at"].strftime("%Y-%m-%d %H:%M") == "2024-03-11 07:30"
    assert enc["discipline"] == "SUR" and enc["patient_class"] == "I"

    # every link resolved from the one message
    patient = gen.execute("SELECT id, surname FROM patient").fetchone()
    ward = gen.execute("SELECT id FROM ward WHERE ward_code='WARD3'").fetchone()
    bed = gen.execute("SELECT id FROM bed WHERE bed_number='301A'").fetchone()
    assert enc["patient_id"] == patient["id"]
    assert enc["ward_id"] == ward["id"] and enc["bed_id"] == bed["id"]
    assert patient["surname"] == "DLAMINI"


def test_discharge_completes_the_admission_it_does_not_duplicate_it(clinix, gen):
    """The natural key is the VISIT number, so admit and discharge converge."""
    clinix(ADMIT)
    sync(gen, "clinix_pas", "patients")
    sync(gen, "clinix_pas", "encounters")

    clinix(ADMIT + DISCHARGE)
    result = sync(gen, "clinix_pas", "encounters")
    assert result["counts"]["read"] == 2 and result["counts"]["inserted"] == 0

    rows = _encounters(gen)
    assert len(rows) == 1
    assert rows[0]["discharged_at"].strftime("%Y-%m-%d %H:%M") == "2024-03-18 14:00"


def test_discharge_must_not_blank_the_admission_time(clinix, gen):
    """The bug merge semantics exist to prevent. An A03 carries no PV1-44; under
    replace semantics it would null the admission the occupancy model needs, and
    the corruption would look exactly like a data-quality problem at the source."""
    clinix(ADMIT)
    sync(gen, "clinix_pas", "patients")
    sync(gen, "clinix_pas", "encounters")
    admitted = _encounters(gen)[0]["admitted_at"]
    assert admitted is not None

    clinix(DISCHARGE)                                # discharge ALONE
    sync(gen, "clinix_pas", "encounters")

    enc = _encounters(gen)[0]
    assert enc["admitted_at"] == admitted, "the discharge blanked the admission time"
    assert enc["discharged_at"] is not None


def test_transfer_moves_the_encounter_between_wards(clinix, gen):
    clinix(ADMIT)
    sync(gen, "clinix_pas", "patients")
    sync(gen, "clinix_pas", "encounters")
    ward3 = gen.execute("SELECT id FROM ward WHERE ward_code='WARD3'").fetchone()["id"]
    assert _encounters(gen)[0]["ward_id"] == ward3

    clinix(TRANSFER)
    sync(gen, "clinix_pas", "encounters")
    icu = gen.execute("SELECT id FROM ward WHERE ward_code='ICU'").fetchone()["id"]
    assert _encounters(gen)[0]["ward_id"] == icu


def test_rerunning_the_whole_feed_converges(clinix, gen):
    clinix(ADMIT + SECOND_PATIENT + TRANSFER + DISCHARGE)
    sync(gen, "clinix_pas", "patients")
    first = sync(gen, "clinix_pas", "encounters")
    second = sync(gen, "clinix_pas", "encounters")

    assert first["counts"]["inserted"] == 2          # two visits, four messages
    assert second["counts"]["inserted"] == 0
    assert len(_encounters(gen)) == 2


# ── link resolution: the new core mechanism ──────────────────────────────────
def test_an_encounter_whose_patient_is_unknown_is_rejected(clinix, gen):
    """Feed order matters, and getting it wrong must be visible. A silently
    orphaned encounter is worse than a rejected one: it still counts toward
    occupancy while belonging to nobody."""
    clinix(ADMIT)
    result = sync(gen, "clinix_pas", "encounters")   # patients NOT ingested first

    assert result["counts"]["rejected"] == 1 and result["counts"]["inserted"] == 0
    reason = run_report(gen, result["run_id"])["rejects"][0]["reason"]
    assert "patient_encounters" in reason and "ingested first" in reason


def test_an_unknown_ward_is_tolerated_because_it_is_declared_optional(clinix, gen):
    """A ward missing from the reference data must not lose the admission — the
    encounter is still real and still occupies a bed somewhere."""
    unknown_ward = ADMIT.replace("WARD3^301^301A^CLINIX", "NEWWARD^9^9A^CLINIX")
    clinix(unknown_ward)
    sync(gen, "clinix_pas", "patients")
    result = sync(gen, "clinix_pas", "encounters")

    assert result["counts"]["inserted"] == 1
    enc = _encounters(gen)[0]
    assert enc["ward_id"] is None and enc["patient_id"] is not None


def test_a_link_whose_key_lives_on_the_other_side_is_a_mapping_error(clinix, gen):
    """ward_encounters puts ward_id on ENCOUNTER. Declaring it from the ward feed
    would silently populate nothing, so it fails loudly instead."""
    clinix(ADMIT)
    ward_ot = gen.execute("SELECT id FROM object_type WHERE api_name='ward'").fetchone()["id"]
    src = gen.execute("SELECT id FROM source_system WHERE api_name='clinix_pas'").fetchone()["id"]
    import json
    gen.execute(
        "INSERT INTO source_mapping (source_system_id, object_type_id, feed, natural_key, "
        "field_map, link_map) VALUES (%s,%s,'wards',%s,%s,%s)",
        (src, ward_ot, json.dumps(["ward_code"]), json.dumps({"CODE": "ward_code"}),
         json.dumps({"ENC": {"link": "ward_encounters", "match": "encounter_number"}})))

    with pytest.raises(UnknownSource, match="does not put a foreign key"):
        sync(gen, "clinix_pas", "wards")


def test_link_to_a_property_that_does_not_exist_fails_loudly(clinix, gen):
    clinix(ADMIT)
    src = gen.execute("SELECT id FROM source_system WHERE api_name='clinix_pas'").fetchone()["id"]
    import json
    gen.execute("UPDATE source_mapping SET link_map=%s WHERE feed='encounters' "
                "AND source_system_id=%s",
                (json.dumps({"PID-3.1": {"link": "patient_encounters", "match": "nope"}}), src))
    with pytest.raises(UnknownSource, match="not a property"):
        sync(gen, "clinix_pas", "encounters")


# ── review fixes: bed ambiguity, stale transfers, install validation ─────────
def test_same_bed_number_in_two_wards_resolves_to_the_right_ward(clinix, gen):
    """Bed numbers are only unique within a ward. The link is scoped by the ward
    the same message resolved, so bed '1' in WARD3 and bed '1' in ICU cannot be
    confused — unscoped, fetchone() would pick arbitrarily and per-bed occupancy
    would be silently wrong."""
    ward3 = gen.execute("SELECT id FROM ward WHERE ward_code='WARD3'").fetchone()["id"]
    icu = gen.execute("SELECT id FROM ward WHERE ward_code='ICU'").fetchone()["id"]
    for ward in (ward3, icu):
        gen.execute("INSERT INTO bed (bed_number, ward_id, active) VALUES ('1',%s,true)", (ward,))

    admit = "\r".join([
        msh("ADT^A01", "M9", "20240320080000"),
        "PID|1||F009^^^CLINIX^MR||MTHEMBU^ZANELE||19900101|F",
        pv1({1: "1", 2: "I", 3: "WARD3^1^1", 10: "SUR", 19: "V990",
             44: "20240320080000"}),
    ]) + "\r"
    clinix(admit)
    sync(gen, "clinix_pas", "patients")
    result = sync(gen, "clinix_pas", "encounters")

    assert result["counts"]["inserted"] == 1
    enc = gen.execute("SELECT * FROM encounter WHERE encounter_number='V990'").fetchone()
    bed = gen.execute("SELECT * FROM bed WHERE id = %s", (enc["bed_id"],)).fetchone()
    assert bed["ward_id"] == ward3, "attached to the wrong ward's bed"


def test_transfer_to_unknown_ward_clears_the_stale_ward(clinix, gen):
    """The message ASSERTED a location we cannot identify. Keeping the old ward
    would leave the encounter attributed to a ward the patient has left —
    occupancy silently overcounts. NULL ('we do not know where they are') is the
    honest answer, and it must not depend on message arrival order."""
    clinix(ADMIT)
    sync(gen, "clinix_pas", "patients")
    sync(gen, "clinix_pas", "encounters")
    ward3 = gen.execute("SELECT id FROM ward WHERE ward_code='WARD3'").fetchone()["id"]
    assert _encounters(gen)[0]["ward_id"] == ward3

    unknown = TRANSFER.replace("ICU^12^12B^CLINIX", "NEWWARD^9^9A^CLINIX")
    clinix(unknown)
    sync(gen, "clinix_pas", "encounters")

    enc = _encounters(gen)[0]
    assert enc["ward_id"] is None, "kept the stale ward after a transfer away from it"
    # ...while a field genuinely ABSENT from the message still merges (admit
    # time survives, because the A02 makes no statement about it)
    assert enc["admitted_at"] is not None


def test_install_adt_source_validates_at_install_not_overnight(clinix, gen):
    """A broken declaration must fail while an engineer is watching the install,
    not at the first scheduled sync at the client."""
    gen.execute("DELETE FROM link_type WHERE api_name = 'ward_encounters'")
    with pytest.raises(UnknownSource, match="ward_encounters"):
        pack.install_adt_source(gen, "clinix_pas2", {"path": "/tmp/nowhere.hl7"})
