"""The clinical layer: what a practice records about a patient, FHIR-aligned.

ADR-004 calls for a primary-care clinical pack beside the hospital-shaped one:
visit, condition, observation (vitals and laboratory), medication and allergy.
`visit` is the clinic encounter. The hospital stay keeps the name `encounter`
(ADT), so the two coexist without renaming the occupancy model built on it.

Every type carries `source_ref`, the id the record has in the system it came
from (for SurgiScan, the row's own UUID). It is the natural key a FHIR feed
upserts on, and what links match: an Observation's `subject.id` is the
Patient's `source_ref`.

POPIA, following the prescription precedent in pack.py: what was measured or
prescribed by CODE (LOINC, ATC, NAPPI) is left readable, so an analyst can count
"HbA1c tests this month" without seeing anyone's result; values, diagnoses,
free text and reasons are personal and masked from the general role.
"""

import json

from psycopg.rows import dict_row

# (api_name, data_type, required, indexed, pii)
VISIT_PROPERTIES = [
    ("source_ref",  "text",      True,  True,  False),
    ("status",      "text",      False, True,  False),
    ("class_code",  "text",      False, False, False),   # AMB / VR
    ("started_at",  "timestamp", False, True,  False),
    ("ended_at",    "timestamp", False, False, False),
    ("reason",      "text",      False, False, True),
]

CONDITION_PROPERTIES = [
    ("source_ref",      "text",      True,  True,  False),
    ("icd10_code",      "text",      False, True,  True),
    ("display",         "text",      False, False, True),
    ("clinical_status", "text",      False, True,  False),
    ("category",        "text",      False, True,  False),   # problem-list-item / encounter-diagnosis
    ("onset_at",        "timestamp", False, False, True),
    ("recorded_at",     "timestamp", False, False, False),
]

OBSERVATION_PROPERTIES = [
    # Not required: an outside lab's HL7 result has no source id; it is keyed
    # by its order number and sequence instead (lab_hl7.py).
    ("source_ref",     "text",      False, True,  False),
    ("order_number",   "text",      False, True,  False),   # OBR-3, the lab's filler order
    ("result_seq",     "text",      False, False, False),   # OBX-1 within the message
    ("performer",      "text",      False, True,  False),   # the lab that reported it
    ("reference_range", "text",     False, False, False),
    # Numeric bounds, when the source gives them. For an imaging-AI finding the
    # upper bound is the model's usual rate for that finding (imaging.py).
    ("reference_low",  "numeric",   False, False, False),
    ("reference_high", "numeric",   False, False, False),
    ("status",         "text",      False, False, False),
    ("category",       "text",      False, True,  False),   # vital-signs / laboratory
    ("code",           "text",      False, True,  False),   # LOINC when coded
    ("code_system",    "text",      False, False, False),
    ("panel_code",     "text",      False, False, False),   # e.g. 85354-9 for a BP component
    ("display",        "text",      False, False, False),
    ("value_numeric",  "numeric",   False, False, True),
    ("value_text",     "text",      False, False, True),
    ("value_code",     "text",      False, False, True),    # a coded answer, e.g. smoking status
    ("unit",           "text",      False, False, False),
    ("interpretation", "text",      False, False, True),    # H / L / HH / LL / A / N
    ("effective_at",   "timestamp", False, True,  False),
]

MEDICATION_PROPERTIES = [
    ("source_ref",   "text",      True,  True,  False),
    ("status",       "text",      False, True,  False),
    ("atc_code",     "text",      False, True,  False),
    ("nappi_code",   "text",      False, True,  False),
    ("name",         "text",      False, False, True),
    ("dosage_text",  "text",      False, False, True),
    ("effective_at", "timestamp", False, False, False),
]

ALLERGY_PROPERTIES = [
    ("source_ref",      "text",      True,  True,  False),
    ("substance",       "text",      False, False, True),
    ("criticality",     "text",      False, False, False),
    ("clinical_status", "text",      False, False, False),
    ("reaction",        "text",      False, False, True),
    ("recorded_at",     "timestamp", False, False, False),
]

# Imaging (step 6d). SurgiScan books the examination and keeps no images (the
# hospital's archive does); what reaches the engine is the study, and each
# report on it: the chest X-ray AI's second read, and a doctor's reading of
# the same film. A report's findings are observations with ids
# "<report source_ref>-<finding>", like a BP panel's components. The AI's are
# all 14 findings with their chance (and usual rate as reference_high): it
# ranks, it does not flag (imaging.py says why).
IMAGING_STUDY_PROPERTIES = [
    ("source_ref",       "text",      True,  True,  False),
    ("accession_number", "text",      False, True,  False),
    ("study_uid",        "text",      False, True,  False),   # DICOM StudyInstanceUID
    ("modality",         "text",      False, True,  False),   # CR / DX / CT / ...
    ("description",      "text",      False, False, True),    # body part, as booked
    ("status",           "text",      False, True,  False),
    ("started_at",       "timestamp", False, True,  False),
    ("image_count",      "integer",   False, False, False),
]

DIAGNOSTIC_REPORT_PROPERTIES = [
    ("source_ref",     "text",      True,  True,  False),
    ("status",         "text",      False, True,  False),
    ("category",       "text",      False, True,  False),   # RAD
    ("code",           "text",      False, True,  False),   # chest-xray-ai / chest-xray-reading
    ("code_display",   "text",      False, False, False),
    ("method_version", "text",      False, True,  False),   # the AI model's version
    ("analysis_ref",   "text",      False, True,  False),   # pairs an AI read with doctors' readings
    ("outcome",        "text",      False, True,  True),    # scored / refused; normal / abnormal / non_diagnostic
    ("conclusion",     "text",      False, False, True),
    ("effective_at",   "timestamp", False, True,  False),
]

# SurgiScan's own case-finding flags (FHIR Flag), kept beside the engine's
# clinical_flag so the two can be compared while the engine runs in shadow
# mode (rules/compare.py). Sent only while the rule holds: active = awaiting
# a decision, inactive = a clinician confirmed or dismissed it.
SOURCE_FLAG_PROPERTIES = [
    ("source_ref",   "text",      True,  True,  False),
    ("rule_id",      "text",      False, True,  False),
    ("rule_version", "text",      False, False, False),
    ("status",       "text",      False, True,  False),   # active / inactive
    ("raised_at",    "timestamp", False, False, False),
]

# (Above: an AI report and every doctor's reading of the same image carry the
# same analysis_ref, so they pair even for an outside image with no study.)

# A rule's suspicion about one patient (step 4c; rules/flags.py): "you may
# have undiagnosed hypertension", for the clinical team to confirm or dismiss.
# What the rule found and why is health information, so it is masked; which
# rule, how strong and what to do next stay readable, so an analyst can count
# open flags by rule without seeing anyone's.
CLINICAL_FLAG_PROPERTIES = [
    ("rule_id",            "text",      True,  True,  False),
    ("rule_version",       "integer",   True,  False, False),
    ("strength",           "text",      False, True,  False),
    ("recommended_action", "text",      False, True,  False),
    ("status",             "text",      True,  True,  False),   # open / resolved
    ("title",              "text",      False, False, True),
    ("summary",            "text",      False, False, True),
    ("evidence",           "jsonb",     False, False, True),
    ("latest_evidence_at", "timestamp", False, False, False),
    ("raised_at",          "timestamp", False, True,  False),
    ("resolved_at",        "timestamp", False, False, False),
]

TYPES = (
    ("clinical_flag", "clinical_flag", CLINICAL_FLAG_PROPERTIES),
    ("visit",       "visit",       VISIT_PROPERTIES),
    ("condition",   "condition",   CONDITION_PROPERTIES),
    ("observation", "observation", OBSERVATION_PROPERTIES),
    ("medication",  "medication",  MEDICATION_PROPERTIES),
    ("allergy",     "allergy",     ALLERGY_PROPERTIES),
    ("imaging_study", "imaging_study", IMAGING_STUDY_PROPERTIES),
    ("diagnostic_report", "diagnostic_report", DIAGNOSTIC_REPORT_PROPERTIES),
    ("source_flag", "source_flag", SOURCE_FLAG_PROPERTIES),
)

# (link api_name, from type, to type, fk on the "to" side)
LINKS = (
    ("patient_flags",        "patient", "clinical_flag", "patient_id"),
    ("patient_visits",       "patient", "visit",       "patient_id"),
    ("patient_conditions",   "patient", "condition",   "patient_id"),
    ("patient_observations", "patient", "observation", "patient_id"),
    ("patient_medications",  "patient", "medication",  "patient_id"),
    ("patient_allergies",    "patient", "allergy",     "patient_id"),
    ("visit_conditions",     "visit",   "condition",   "visit_id"),
    ("visit_observations",   "visit",   "observation", "visit_id"),
    ("visit_medications",    "visit",   "medication",  "visit_id"),
    ("patient_imaging_studies", "patient", "imaging_study", "patient_id"),
    ("patient_reports",      "patient", "diagnostic_report", "patient_id"),
    ("study_reports",        "imaging_study", "diagnostic_report", "imaging_study_id"),
    ("study_observations",   "imaging_study", "observation", "imaging_study_id"),
    ("patient_source_flags", "patient", "source_flag", "patient_id"),
)


def declare(cur, upsert_object_type, upsert_property):
    ids = {r["api_name"]: r["id"] for r in cur.execute(
        "SELECT id, api_name FROM object_type WHERE api_name = 'patient'").fetchall()}
    for api_name, table, props in TYPES:
        ids[api_name] = upsert_object_type(cur, api_name, table)
        for p in props:
            upsert_property(cur, ids[api_name], *p)
    from .rules.flags import declare_action
    declare_action(cur)
    for api_name, from_type, to_type, fk in LINKS:
        cur.execute("DELETE FROM link_type WHERE api_name = %s", (api_name,))
        cur.execute(
            "INSERT INTO link_type (api_name, from_type, to_type, cardinality, "
            "join_mechanism, fk_property) VALUES (%s,%s,%s,'one_to_many','fk_column',%s)",
            (api_name, ids[from_type], ids[to_type], fk))


# ── FHIR feeds: what each FHIR path MEANS, the same at every practice ────────
def _by_patient(link, path="subject.id"):
    return {path: {"link": link, "match": "source_ref"}}


def _by_visit(link, path="encounter.id"):
    return {path: {"link": link, "match": "source_ref", "optional": True}}


FHIR_FEEDS = (
    # Order matters: patients first, then visits, because everything after
    # resolves its links against what came before, and an unresolvable
    # required link is rejected rather than orphaned.
    ("patients", "patient", {"resource_type": "Patient"}, {
        "id": "source_ref",
        # Not file_number: that is the hospital's number, which its ADT and lab
        # feeds link by. Written over by a practice's own number on a matched
        # patient, the hospital's next result would no longer find its patient.
        "identifier@MR.value": "practice_file_number",
        "identifier@NI.value": "sa_id",
        "name.0.family": "surname",
        "name.0.given.0": "given_name",
        "birthDate": "date_of_birth",
        "gender": "sex",
    }, {}),
    ("visits", "visit", {"resource_type": "Encounter"}, {
        "id": "source_ref",
        "status": "status",
        "class.code": "class_code",
        "period.start": "started_at",
        "period.end": "ended_at",
        "reasonCode.0.text": "reason",
    }, _by_patient("patient_visits")),
    ("conditions", "condition", {"resource_type": "Condition"}, {
        "id": "source_ref",
        "code.coding@icd-10.code": "icd10_code",
        "code.text": "display",
        "clinicalStatus.coding.0.code": "clinical_status",
        "category.0.coding.0.code": "category",
        "onsetDateTime": "onset_at",
        "recordedDate": "recorded_at",
    }, {**_by_patient("patient_conditions"), **_by_visit("visit_conditions")}),
    ("allergies", "allergy", {"resource_type": "AllergyIntolerance"}, {
        "id": "source_ref",
        "code.text": "substance",
        "criticality": "criticality",
        "clinicalStatus.coding.0.code": "clinical_status",
        "reaction.0.manifestation.0.text": "reaction",
        "recordedDate": "recorded_at",
    }, _by_patient("patient_allergies", path="patient.id")),
    ("observations", "observation",
     {"resource_type": "Observation", "explode_components": True}, {
        "id": "source_ref",
        "status": "status",
        "category.0.coding.0.code": "category",
        "code.coding.0.code": "code",
        "code.coding.0.system": "code_system",
        "panel.coding.0.code": "panel_code",
        "code.text": "display",
        "valueQuantity.value": "value_numeric",
        "valueString": "value_text",
        "valueCodeableConcept.coding.0.code": "value_code",
        "valueQuantity.unit": "unit",
        "referenceRange.0.low.value": "reference_low",
        "referenceRange.0.high.value": "reference_high",
        "interpretation.0.coding.0.code": "interpretation",
        "effectiveDateTime": "effective_at",
    }, {**_by_patient("patient_observations"), **_by_visit("visit_observations"),
        "derivedFrom.0.id": {"link": "study_observations", "match": "source_ref", "optional": True}}),
    ("medications", "medication", {"resource_type": "MedicationStatement"}, {
        "id": "source_ref",
        "status": "status",
        "medicationCodeableConcept.coding@atc.code": "atc_code",
        "medicationCodeableConcept.coding@nappi.code": "nappi_code",
        "medicationCodeableConcept.text": "name",
        "dosage.0.text": "dosage_text",
        "effectiveDateTime": "effective_at",
    }, {**_by_patient("patient_medications"),
        **_by_visit("visit_medications", path="context.id")}),
    ("imaging_studies", "imaging_study", {"resource_type": "ImagingStudy"}, {
        "id": "source_ref",
        "identifier@ACSN.value": "accession_number",
        "identifier@urn:dicom:uid.value": "study_uid",           # urn:oid:1.2.840...
        "modality.0.code": "modality",
        "description": "description",
        "status": "status",
        "started": "started_at",
        "numberOfInstances": "image_count",
    }, _by_patient("patient_imaging_studies")),
    ("diagnostic_reports", "diagnostic_report", {"resource_type": "DiagnosticReport"}, {
        "id": "source_ref",
        "status": "status",
        "category.0.coding.0.code": "category",
        "code.coding.0.code": "code",
        "code.text": "code_display",
        "code.coding.0.version": "method_version",
        "identifier@imaging-ai-analysis.value": "analysis_ref",
        "conclusionCode.0.coding.0.code": "outcome",
        "conclusion": "conclusion",
        "effectiveDateTime": "effective_at",
    }, {**_by_patient("patient_reports"),
        "imagingStudy.0.id": {"link": "study_reports", "match": "source_ref", "optional": True}}),
    ("flags", "source_flag", {"resource_type": "Flag"}, {
        "id": "source_ref",
        "code.coding@clinical-flag-rule.code": "rule_id",
        "code.coding@clinical-flag-rule.version": "rule_version",
        "status": "status",
        "period.start": "raised_at",
    }, _by_patient("patient_source_flags")),
)

# Patients and visits first (everything links to them), and imaging studies
# before observations and reports, which link to the study.
FHIR_FEED_ORDER = ("patients", "visits", "conditions", "allergies", "imaging_studies",
                   "observations", "medications", "diagnostic_reports", "flags")
assert set(FHIR_FEED_ORDER) == {feed for feed, *_ in FHIR_FEEDS}

# Patients MERGE and MATCH: the same person may already be in the engine from
# the hospital's ADT feed, keyed by its file number. A FHIR patient with the
# same national ID attaches to that record (step 4), and merge means an empty
# field here never blanks what the hospital supplied. Only the national ID is
# matched on: file numbers are per system, and SurgiScan's F001 and a
# hospital's F001 can be two different people.
FEED_UPDATE_MODE = {"patients": "merge"}
FEED_MATCH_ON = {"patients": ["sa_id"]}


def install_fhir_source(conn, api_name, config=None):
    """Declare a FHIR source (SurgiScan, or any system that exports FHIR R4).

    The pack supplies what each path means; the deployment supplies where the
    resources come from (`config`: path or directory, as the fhir adapter
    reads them). update_mode 'replace' for clinical records: a FHIR resource is
    a full snapshot (SurgiScan exports it as a PUT), so an absent field means
    the field is now empty. Patients are the exception: see FEED_UPDATE_MODE.
    """
    config = dict(config or {})
    config["feeds"] = {feed: feed_cfg for feed, _, feed_cfg, _, _ in FHIR_FEEDS}
    config["feed_order"] = list(FHIR_FEED_ORDER)      # what a push runs, in order
    # A push tagged as a snapshot is a patient's whole record from this
    # source: what it leaves out is removed (ontology_engine/ingest/reconcile.py).
    config["snapshot"] = {"scope_feed": "patients", "scope_fk": "patient_id"}
    cur = conn.cursor(row_factory=dict_row)
    source_id = cur.execute(
        "INSERT INTO source_system (api_name, adapter, config, description) "
        "VALUES (%s,'fhir',%s,'FHIR R4 clinical records') "
        "ON CONFLICT (api_name) DO UPDATE SET adapter=EXCLUDED.adapter, config=EXCLUDED.config "
        "RETURNING id", (api_name, json.dumps(config))).fetchone()["id"]
    for feed, object_type, _, fields, links in FHIR_FEEDS:
        ot = cur.execute("SELECT id FROM object_type WHERE api_name=%s",
                         (object_type,)).fetchone()["id"]
        cur.execute(
            """INSERT INTO source_mapping
                   (source_system_id, object_type_id, feed, natural_key, field_map,
                    link_map, update_mode, match_on)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
               ON CONFLICT (source_system_id, feed) DO UPDATE SET
                   natural_key = EXCLUDED.natural_key,
                   field_map   = EXCLUDED.field_map,
                   link_map    = EXCLUDED.link_map,
                   update_mode = EXCLUDED.update_mode,
                   match_on    = EXCLUDED.match_on""",
            (source_id, ot, feed, json.dumps(["source_ref"]), json.dumps(fields),
             json.dumps(links), FEED_UPDATE_MODE.get(feed, "replace"),
             json.dumps(FEED_MATCH_ON.get(feed, []))))

    from ontology_engine.ingest import load_mapping, load_source
    source = load_source(conn, api_name)
    for feed in FHIR_FEED_ORDER:
        load_mapping(conn, source, feed)
    return source_id


def sync_fhir_source(conn, api_name):
    """Run every feed in dependency order; returns {feed: run report}."""
    from ontology_engine.ingest import sync
    return {feed: sync(conn, api_name, feed) for feed in FHIR_FEED_ORDER}
