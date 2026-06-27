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

from psycopg.rows import dict_row

# (api_name, data_type, required, indexed, pii)
PATIENT_PROPERTIES = [
    ("file_number",        "text",    True,  True,  False),   # practice id — not personal
    ("full_name",          "text",    True,  False, True),    # personal
    ("sa_id",              "text",    False, True,  True),    # personal identifier
    ("date_of_birth",      "date",    False, False, True),    # personal
    ("sex",                "text",    False, False, False),
    ("medical_aid_number", "text",    False, False, True),    # personal identifier
]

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

    # patient 1 -> many prescriptions: FK column on the prescription (many) side.
    # link_type has no unique key on api_name, so delete-then-insert for idempotency.
    cur.execute("DELETE FROM link_type WHERE api_name='patient_prescriptions'")
    cur.execute(
        "INSERT INTO link_type (api_name, from_type, to_type, cardinality, join_mechanism, fk_property) "
        "VALUES ('patient_prescriptions', %s, %s, 'one_to_many', 'fk_column', 'patient_id')",
        (patient_id, presc_id))

    # the prescribe action — clinical, but left non-gated here so the test can show
    # the validators enforced directly in the write path (a real deployment would
    # set requires_approval=True and route through propose/approve).
    import json
    cur.execute(
        "INSERT INTO action_type (api_name, applies_to_type, params_schema, function_ref, "
        "requires_approval, approver_role, side_effect) "
        "VALUES ('prescribe', NULL, %s, 'prescribe', false, NULL, "
        "'Prescribe a medication for a patient (NAPPI-resolved, MIT-validated)') "
        "ON CONFLICT (api_name) DO UPDATE SET params_schema=EXCLUDED.params_schema, "
        "function_ref=EXCLUDED.function_ref",
        (json.dumps(PRESCRIBE_PARAMS_SCHEMA),))
