"""Healthcare pack definition — declarative registry rows (object types,
properties with POPIA pii flags, link types, action types).

`load(conn)` upserts these into the core registry; the schema generator then
stands up the physical tables (with RLS + PII masking), and the action engine can
run the pack's domain functions. This is "loading a pack" — pure declaration, no
core changes.

POPIA classification (from the GP patient schema + the rule "doctor/clinic data
is personal health information"): identity and contact fields are personal; the
SA ID and medical-aid number are personal identifiers; clinical fields are
special-personal. Fields marked pii are masked from the general (app_read) role.
"""

import json

from psycopg.rows import dict_row

# (api_name, data_type, required, indexed, pii)
PATIENT_PROPERTIES = [
    # Not required: a FHIR feed knows the patient by source_ref and may carry no
    # file number at all. The ADT feed still keys on it.
    ("file_number",        "text",    False, True,  False),   # practice id — not personal
    ("full_name",          "text",    False, False, True),    # personal
    # HL7 carries the name in components, and a field_map is 1:1 with no
    # expressions, so surname/given are separate properties rather than a
    # concatenation the mapping cannot express.
    ("surname",            "text",    False, False, True),    # personal
    ("given_name",         "text",    False, False, True),    # personal
    ("sa_id",              "text",    False, True,  True),    # personal identifier
    ("date_of_birth",      "date",    False, False, True),    # personal
    ("sex",                "text",    False, False, False),
    ("medical_aid_number", "text",    False, False, True),    # personal identifier
    # The patient's id in the system it came from (SurgiScan's UUID); the key a
    # FHIR feed upserts on and every clinical record's subject resolves to.
    ("source_ref",         "text",    False, True,  False),
    # The practice system's own file number (SurgiScan's MR identifier), kept
    # apart from file_number, the hospital's, which ADT and lab feeds link by.
    ("practice_file_number", "text",  False, True,  False),
]

# ── capacity + activity: the objects a bed-occupancy model needs ────────────
#
# POPIA NOTE, and it is the reason this shape works for a first engagement:
# NOTHING on ward, bed or encounter is personally identifying. Admission and
# discharge times, ward, bed and discipline are OPERATIONAL facts. Identity sits
# behind `patient`, whose identifying columns are masked from the general role.
# So an analyst with app_read can compute occupancy, length of stay and
# turn-aways across the whole hospital WITHOUT ever being able to see who any of
# it was. That is a genuinely strong answer to "what will your people see?".
#
# discharge_disposition is the exception — died / transferred / home is a
# clinical outcome, so it is masked.
WARD_PROPERTIES = [
    ("ward_code",     "text",    True,  True,  False),   # natural key
    ("name",          "text",    False, False, False),
    ("discipline",    "text",    False, True,  False),   # service line, not a diagnosis
    ("bed_capacity",  "integer", False, False, False),
]

BED_PROPERTIES = [
    ("bed_number",    "text",    True,  True,  False),
    ("active",        "boolean", False, False, False),
]

ENCOUNTER_PROPERTIES = [
    ("encounter_number",     "text",      True,  True,  False),  # HL7 visit number
    ("admitted_at",          "timestamp", False, True,  False),
    ("discharged_at",        "timestamp", False, True,  False),
    ("patient_class",        "text",      False, False, False),  # I / O / E
    ("admission_type",       "text",      False, False, False),  # elective / emergency
    ("discipline",           "text",      False, True,  False),
    ("discharge_disposition", "text",     False, False, True),   # clinical outcome
    # When the latest ADT message about this visit was sent (MSH-7). Each
    # version in object_history keeps its own, so a transfer is timed by its
    # message, not by when the engine happened to load it (the twin, step 5).
    ("event_at",             "timestamp", False, False, False),
]

# ── ADT field maps — the pack's knowledge of what HL7 positions MEAN ─────────
# A deployment supplies WHERE the messages are; the pack supplies what PV1-44 is.
ADT_PATIENT_FIELDS = {
    "PID-3.1": "file_number",
    "PID-5.1": "surname",
    "PID-5.2": "given_name",
    "PID-7":   "date_of_birth",
    "PID-8":   "sex",
    "PID-19":  "sa_id",
}

ADT_ENCOUNTER_FIELDS = {
    "PV1-19.1": "encounter_number",
    "PV1-2":    "patient_class",
    "PV1-4":    "admission_type",
    "PV1-10":   "discipline",
    "PV1-44":   "admitted_at",
    "PV1-45":   "discharged_at",
    "MSH-7":    "event_at",
    "PV1-36":   "discharge_disposition",
}

# PV1-3 is the assigned patient location: point-of-care ^ room ^ bed.
ADT_ENCOUNTER_LINKS = {
    "PID-3.1":  {"link": "patient_encounters", "match": "file_number"},
    "PV1-3.1":  {"link": "ward_encounters", "match": "ward_code", "optional": True},
    # Bed numbers are only unique WITHIN a ward — bed '1' exists in every ward —
    # so the match is scoped to the ward this same message resolved. Unscoped,
    # the lookup would attach the encounter to an arbitrary ward's bed.
    "PV1-3.3":  {"link": "bed_encounters", "match": "bed_number", "optional": True,
                 "scope": {"ward_id": "ward_id"}},
}

# prescription is clinical data — special-personal — so every content field is pii
PRESCRIPTION_PROPERTIES = [
    ("nappi_code",  "text",    False, True,  False),
    ("drug_text",   "text",    False, False, True),
    ("icd10_code",  "text",    False, True,  True),
    ("quantity",    "integer", False, False, False),
    ("status",      "text",    False, False, False),
]

PRESCRIBE_PARAMS_SCHEMA = {
    "type": "object",
    "required": ["patient_id", "icd10_code"],
    "properties": {
        "patient_id": {"type": "string"},
        "icd10_code": {"type": "string"},
        "nappi_code": {"type": "string"},
        "drug_text": {"type": "string"},
        "quantity": {"type": "integer"},
    },
    "additionalProperties": False,
}

# Which prescribe parameters carry personal information. A proposal stores these
# verbatim, so without this declaration the approval inbox would expose exactly
# what column masking removes from the prescription table.
PRESCRIBE_PII_PARAMS = ["drug_text", "icd10_code", "patient_id"]


def _upsert_object_type(cur, api_name, backing_table):
    cur.execute(
        "INSERT INTO object_type (api_name, backing_table, pack_id) VALUES (%s,%s,'healthcare') "
        "ON CONFLICT (api_name) DO UPDATE SET backing_table=EXCLUDED.backing_table RETURNING id",
        (api_name, backing_table))
    return cur.fetchone()["id"]


def _upsert_property(cur, ot_id, api_name, data_type, required, indexed, pii):
    cur.execute(
        "INSERT INTO property (object_type_id, api_name, data_type, required, indexed, pii_flag) "
        "VALUES (%s,%s,%s,%s,%s,%s) "
        "ON CONFLICT (object_type_id, api_name) DO UPDATE SET "
        "data_type=EXCLUDED.data_type, required=EXCLUDED.required, "
        "indexed=EXCLUDED.indexed, pii_flag=EXCLUDED.pii_flag",
        (ot_id, api_name, data_type, required, indexed, pii))


def load(conn):
    """Idempotently load the healthcare pack's registry rows."""
    cur = conn.cursor(row_factory=dict_row)

    patient_id = _upsert_object_type(cur, "patient", "patient")
    for p in PATIENT_PROPERTIES:
        _upsert_property(cur, patient_id, *p)

    presc_id = _upsert_object_type(cur, "prescription", "prescription")
    for p in PRESCRIPTION_PROPERTIES:
        _upsert_property(cur, presc_id, *p)

    ward_id = _upsert_object_type(cur, "ward", "ward")
    for p in WARD_PROPERTIES:
        _upsert_property(cur, ward_id, *p)

    bed_id = _upsert_object_type(cur, "bed", "bed")
    for p in BED_PROPERTIES:
        _upsert_property(cur, bed_id, *p)

    enc_id = _upsert_object_type(cur, "encounter", "encounter")
    for p in ENCOUNTER_PROPERTIES:
        _upsert_property(cur, enc_id, *p)

    # Every link puts its FK on the MANY side, which is also the side ingest
    # writes — an encounter carries patient_id, ward_id and bed_id, so an ADT
    # feed can resolve all three from one message.
    # link_type has no unique key on api_name, so delete-then-insert for idempotency.
    for api_name, from_id, to_id, fk in (
        ("patient_prescriptions", patient_id, presc_id, "patient_id"),
        ("patient_encounters",    patient_id, enc_id,   "patient_id"),
        ("ward_beds",             ward_id,    bed_id,   "ward_id"),
        ("ward_encounters",       ward_id,    enc_id,   "ward_id"),
        ("bed_encounters",        bed_id,     enc_id,   "bed_id"),
    ):
        cur.execute("DELETE FROM link_type WHERE api_name = %s", (api_name,))
        cur.execute(
            "INSERT INTO link_type (api_name, from_type, to_type, cardinality, "
            "join_mechanism, fk_property) VALUES (%s,%s,%s,'one_to_many','fk_column',%s)",
            (api_name, from_id, to_id, fk))

    # the prescribe action — clinical, but left non-gated here so the test can show
    # the validators enforced directly in the write path (a real deployment would
    # set requires_approval=True and route through propose/approve).
    cur.execute(
        "INSERT INTO action_type (api_name, applies_to_type, params_schema, function_ref, "
        "requires_approval, approver_role, pii_params, side_effect) "
        "VALUES ('prescribe', NULL, %s, 'prescribe', false, NULL, %s, "
        "'Prescribe a medication for a patient (NAPPI-resolved, MIT-validated)') "
        "ON CONFLICT (api_name) DO UPDATE SET params_schema=EXCLUDED.params_schema, "
        "function_ref=EXCLUDED.function_ref, pii_params=EXCLUDED.pii_params",
        (json.dumps(PRESCRIBE_PARAMS_SCHEMA), json.dumps(PRESCRIBE_PII_PARAMS)))

    # ── the clinical layer: visits, conditions, observations, medications,
    #    allergies (ADR-004 decision 3; clinical.py) ─────────────────────────
    from . import clinical
    clinical.declare(cur, _upsert_object_type, _upsert_property)

    # ── functions on objects (object_functions.py) ──────────────────────────
    from . import object_functions
    object_functions.declare(cur)

    # ── operating theatres (the Clinix CIO demo extension) ──────────────────
    from . import theatre
    theatre.declare(cur, _upsert_object_type, _upsert_property, patient_id)

    # ── the pack ships its screens ───────────────────────────────────────────
    # Declared exactly like object types: rows, validated at load. A hospital
    # opens the console on day one and these render — nobody builds an app
    # first. Note what is ABSENT: nothing identifying. Both screens work
    # entirely on operational columns, so an app_read analyst uses them without
    # ever seeing who any of it was — the same POPIA posture as the occupancy
    # model, now visible on a screen.
    from ontology_engine.views import declare_view
    declare_view(
        conn, "admissions", "Admissions", "timeline", pack_id="healthcare",
        description="Every encounter as it happened — the ADT stream, readable.",
        panels=[{
            "object_type": "encounter",
            "time_column": "admitted_at", "sort_by": "admitted_at",
            "columns": ["encounter_number", "admitted_at", "discharged_at",
                        ("patient_class", "class"), "admission_type", "discipline"],
            "filters": {"discipline": None, "patient_class": None},
        }])
    declare_view(
        conn, "admission_volume", "Admission volume", "queue", pack_id="healthcare",
        description="Admissions per day — the shape your averages hide.",
        panels=[{
            "object_type": "encounter",
            "chart": {"kind": "line", "dimension": "admitted_at",
                      "agg": "count", "bucket": "day"},
            "filters": {"discipline": None},
        }])
    declare_view(
        conn, "service_board", "Service board", "board", pack_id="healthcare",
        description="Encounters laned by service line.",
        panels=[{
            "object_type": "encounter", "group_by": "discipline",
            "sort_by": "admitted_at",
            "columns": ["encounter_number", ("admitted_at", "admitted"),
                        ("patient_class", "class")],
            "filters": {"patient_class": None},
        }])


def upsert_hl7_source(cur, api_name, config, adapter, feeds, feed_overrides, description):
    """Create or extend an HL7 source, KEEPING what another installer added.

    Admissions and lab results usually arrive on one link, so the ADT and lab
    installers each add their feeds to the same source: feed_order (what a
    push runs, in order) and per-feed overrides are merged, never replaced,
    so installing one does not erase the other."""
    row = cur.execute("SELECT config FROM source_system WHERE api_name = %s",
                      (api_name,)).fetchone()
    existing = (row or {}).get("config") or {}
    merged = {**existing, **(config or {})}
    order = list(existing.get("feed_order") or [])
    for feed in feeds:
        if feed not in order:
            order.append(feed)
    # patients first, whatever order the installers ran in
    merged["feed_order"] = sorted(order, key=lambda f: f != "patients")
    merged["feeds"] = {**(existing.get("feeds") or {}), **feed_overrides}
    return cur.execute(
        "INSERT INTO source_system (api_name, adapter, config, description) "
        "VALUES (%s,%s,%s,%s) "
        "ON CONFLICT (api_name) DO UPDATE SET adapter=EXCLUDED.adapter, config=EXCLUDED.config "
        "RETURNING id", (api_name, adapter, json.dumps(merged), description)).fetchone()["id"]


def install_adt_source(conn, api_name, config, *, adapter="hl7v2"):
    """Declare an ADT feed for this deployment.

    The split matters: the PACK knows that PV1-44 is the admission time and that
    PV1-3.1 is the ward — that knowledge is the same at every hospital. The
    DEPLOYMENT knows where the messages land. Baking a path into the pack would
    make the vertical asset un-reusable; re-deriving the field map per client
    would make every engagement a research project.

    Two feeds read the SAME messages, because one ADT message describes both a
    patient and a visit. Ingest `patients` first: `encounters` resolves its
    patient link by file number, and a link that cannot resolve is rejected
    rather than silently orphaned.

    update_mode='merge' on both, because ADT is an EVENT STREAM. An A03
    discharge carries no admission time; under replace semantics it would blank
    the admission it is completing.
    """
    cur = conn.cursor(row_factory=dict_row)
    # Encounters come from ADT only: an ORU on the same link carries a PID
    # (welcome in `patients`) and often a PV1, which must not become a visit.
    source_id = upsert_hl7_source(cur, api_name, config, adapter,
                                  ["patients", "encounters"],
                                  {"encounters": {"message_types": ["ADT"]}},
                                  "HL7 v2 hospital feed")

    for feed, object_type, natural_key, fields, links in (
        ("patients",   "patient",   ["file_number"],      ADT_PATIENT_FIELDS,   {}),
        ("encounters", "encounter", ["encounter_number"], ADT_ENCOUNTER_FIELDS,
         ADT_ENCOUNTER_LINKS),
    ):
        ot = cur.execute("SELECT id FROM object_type WHERE api_name=%s",
                         (object_type,)).fetchone()["id"]
        # reject_keep: a reject payload is redacted at write, keeping only
        # fields mapped to non-personal properties — which would strip MSH-10,
        # the message control id, and with it the ability to trace a reject
        # back to the message that caused it. The id is routing metadata, not
        # patient data, so the pack declares it safe to keep.
        cur.execute(
            """INSERT INTO source_mapping
                   (source_system_id, object_type_id, feed, natural_key, field_map,
                    link_map, update_mode, reject_keep, match_on)
               VALUES (%s,%s,%s,%s,%s,%s,'merge',%s,%s)
               ON CONFLICT (source_system_id, feed) DO UPDATE SET
                   natural_key = EXCLUDED.natural_key,
                   field_map   = EXCLUDED.field_map,
                   link_map    = EXCLUDED.link_map,
                   update_mode = EXCLUDED.update_mode,
                   reject_keep = EXCLUDED.reject_keep,
                   match_on    = EXCLUDED.match_on""",
            (source_id, ot, feed, json.dumps(natural_key), json.dumps(fields),
             json.dumps(links), json.dumps(["MSH-10"]),
             # Patients attach to the same person from another source by
             # national ID (step 4); encounters never match, they are visits.
             json.dumps(["sa_id"] if feed == "patients" else [])))

    # Validate NOW, not at the first scheduled sync. load_mapping raises on an
    # unknown link, a match property that does not exist, a bad scope — and the
    # moment to hear that is while an engineer is installing, not overnight at
    # the client when the first sync runs.
    from ontology_engine.ingest import load_mapping, load_source
    source = load_source(conn, api_name)
    for feed in ("patients", "encounters"):
        load_mapping(conn, source, feed)
    return source_id
