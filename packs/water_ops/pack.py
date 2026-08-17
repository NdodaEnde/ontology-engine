"""Water-ops pack definition — declarative registry rows (object types,
properties, link types, action types) for a single treatment works (Phase 1).

`load(conn)` upserts these into the core registry; the schema generator then
stands up the physical tables (with RLS + PII masking), and the action engine
can run the pack's domain functions. Pure declaration, no core changes.

POPIA classification: operational data — flows, lab results, asset condition,
energy, chemicals — is not personal information, so almost nothing here is pii.
The exception is the DISCHARGER: the entity may be juristic, but its contact
person is a natural person, and POPIA additionally covers juristic persons in
SA — so contact fields are masked from the general (app_read) role. An analyst
can see every compliance and cost number for the whole works without seeing who
answers the phone at any discharger.

Phase 1 scope (8-week pilot, single works): ontology + operational dashboard +
command centre v1. Predictive maintenance, digital twin and the 18-works
rollout are Phase 2 and deliberately NOT declared here.
"""

import json

from psycopg.rows import dict_row

# (api_name, data_type, required, indexed, pii)
TREATMENT_WORKS_PROPERTIES = [
    ("works_code",              "text",    True,  True,  False),  # natural key
    ("name",                    "text",    False, False, False),
    ("design_capacity_ml_day",  "numeric", False, False, False),
    ("green_drop_score",        "numeric", False, False, False),
]

PROCESS_UNIT_PROPERTIES = [
    ("unit_code",   "text", True,  True,  False),
    ("unit_type",   "text", False, True,  False),  # inlet_works / pst / biological_reactor / clarifier / digester
    ("name",        "text", False, False, False),
]

ASSET_PROPERTIES = [
    ("asset_tag",       "text", True,  True,  False),
    ("asset_type",      "text", False, True,  False),  # pump / blower / motor / instrument
    ("manufacturer",    "text", False, False, False),
    ("model",           "text", False, False, False),
    ("condition_grade", "text", False, True,  False),  # A (as new) .. E (run to failure)
    ("installed_on",    "date", False, False, False),
]

WORK_ORDER_PROPERTIES = [
    ("work_order_number", "text",      True,  True,  False),
    ("work_type",         "text",      False, True,  False),  # planned / corrective / emergency
    ("description",       "text",      False, False, False),
    ("status",            "text",      False, True,  False),
    ("opened_at",         "timestamp", False, True,  False),
    ("closed_at",         "timestamp", False, False, False),
    ("cost",              "numeric",   False, False, False),
]

LAB_SAMPLE_PROPERTIES = [
    ("sample_number", "text",      True,  True,  False),
    ("sample_point",  "text",      False, True,  False),  # raw_inflow / final_effluent / ...
    ("collected_at",  "timestamp", False, True,  False),
    ("lab_name",      "text",      False, False, False),  # the accredited lab
]

LAB_RESULT_PROPERTIES = [
    # sample_number is denormalized alongside the sample_id FK because a feed's
    # natural key must be MAPPED properties (field_map is 1:1, no expressions,
    # and FK columns are generator output, not properties). It is the lab's own
    # identity for the row: one result per sample x determinand as reported.
    ("sample_number",    "text",      False, True,  False),
    ("determinand_text", "text",      False, False, False),  # as the lab spelled it
    # nullable: an INGESTED result lands unevaluated; evaluate_lab_result
    # resolves the code and judges the limit through the audited write path.
    ("determinand_code", "text",      False, True,  False),
    ("value",            "numeric",   True,  False, False),
    ("unit",             "text",      False, False, False),
    ("exceedance",       "boolean",   False, True,  False),  # the dashboard filters on this
    ("analysed_at",      "timestamp", False, False, False),
]

COMPLIANCE_REQUIREMENT_PROPERTIES = [
    ("requirement_code", "text", True,  True,  False),
    ("authority",        "text", False, True,  False),  # DWS / Green Drop
    ("description",      "text", False, False, False),
    ("frequency",        "text", False, False, False),
    ("next_due",         "date", False, True,  False),
]

COMPLIANCE_EVIDENCE_PROPERTIES = [
    ("reference",    "text",      True,  True,  False),
    ("submitted_at", "timestamp", False, False, False),
    ("status",       "text",      False, True,  False),
    ("notes",        "text",      False, False, False),
]

ENERGY_READING_PROPERTIES = [
    ("meter_code", "text",      False, True,  False),
    ("reading_at", "timestamp", True,  True,  False),
    ("kwh",        "numeric",   True,  False, False),
]

CHEMICAL_DOSE_PROPERTIES = [
    ("chemical",    "text",      True,  True,  False),  # chlorine / polymer / ferric
    ("dosed_at",    "timestamp", False, True,  False),
    ("quantity_kg", "numeric",   False, False, False),
    ("cost",        "numeric",   False, False, False),
]

# The concept note flags this early design decision: industrial dischargers and
# the municipality are distinct "customer" entities, modelled as one type with a
# category — not folded into some generic account object.
DISCHARGER_PROPERTIES = [
    ("discharger_code", "text", True,  True,  False),
    ("name",            "text", False, False, False),
    ("category",        "text", False, True,  False),  # industrial / municipal
    ("permit_number",   "text", False, False, False),
    ("contact_name",    "text", False, False, True),   # natural person — masked
    ("contact_phone",   "text", False, False, True),   # masked
]

INCIDENT_PROPERTIES = [
    ("incident_number", "text",      True,  True,  False),
    ("severity",        "text",      False, True,  False),
    ("description",     "text",      False, False, False),
    ("occurred_at",     "timestamp", False, True,  False),
    ("resolved_at",     "timestamp", False, False, False),
    ("status",          "text",      False, True,  False),
]

CAPITAL_PROJECT_PROPERTIES = [
    ("project_code",        "text",    True,  True,  False),
    ("name",                "text",    False, False, False),
    ("budget",              "numeric", False, False, False),
    ("status",              "text",    False, True,  False),
    ("expected_completion", "date",    False, False, False),
]

# ── lab-export field maps — the pack's knowledge of what the columns MEAN ────
# A deployment supplies WHERE the CSVs land; the pack supplies what "SampleNo"
# is. Same split as the healthcare pack's ADT maps: bake a path into the pack
# and the vertical asset stops being reusable; re-derive the column meanings per
# client and every engagement becomes a research project.
LAB_SAMPLE_FIELDS = {
    "SampleNo":    "sample_number",
    "SamplePoint": "sample_point",
    "DateSampled": "collected_at",
    "Lab":         "lab_name",
}

# Pilot convention: process units are seeded with unit_code equal to the lab's
# sample-point name, so the link resolves without a translation table. Optional,
# because labs also sample points that are not process units (boreholes, rivers)
# — those samples must still land, just unlinked.
LAB_SAMPLE_LINKS = {
    "SamplePoint": {"link": "unit_lab_samples", "match": "unit_code", "optional": True},
}

LAB_RESULT_FIELDS = {
    "SampleNo":    "sample_number",
    "Determinand": "determinand_text",
    "Result":      "value",
    "Unit":        "unit",
}

# NOT optional: a result whose sample did not land is a feed-order or data
# problem and is rejected, never silently orphaned. Sync `samples` first.
LAB_RESULT_LINKS = {
    "SampleNo": {"link": "sample_results", "match": "sample_number"},
}

RECORD_LAB_RESULT_PARAMS_SCHEMA = {
    "type": "object",
    "required": ["sample_id", "value"],
    "properties": {
        "sample_id": {"type": "string"},
        "determinand_code": {"type": "string"},
        "determinand_text": {"type": "string"},
        "value": {"type": "number"},
        "unit": {"type": "string"},
        # The enum matters beyond validation: params_schema IS the LLM tool
        # schema, and the first live run showed the model guessing "general"
        # without it. Extend when a works' own licence limits load as a regime.
        "regime": {"type": "string", "enum": ["general_limit", "special_limit"],
                   "description": "limit regime to judge against (default general_limit)"},
    },
    "additionalProperties": False,
}

# No parameter identifies a natural person — a lab result is operational data.
RECORD_LAB_RESULT_PII_PARAMS = []

EVALUATE_LAB_RESULT_PARAMS_SCHEMA = {
    "type": "object",
    "required": ["result_id"],
    "properties": {
        "result_id": {"type": "string"},
        "regime": {"type": "string", "enum": ["general_limit", "special_limit"],
                   "description": "limit regime to judge against (default general_limit)"},
    },
    "additionalProperties": False,
}


def _upsert_object_type(cur, api_name, backing_table):
    cur.execute(
        "INSERT INTO object_type (api_name, backing_table, pack_id) VALUES (%s,%s,'water_ops') "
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
    """Idempotently load the water-ops pack's registry rows."""
    cur = conn.cursor(row_factory=dict_row)

    ids = {}
    for api_name, props in (
        ("treatment_works",        TREATMENT_WORKS_PROPERTIES),
        ("process_unit",           PROCESS_UNIT_PROPERTIES),
        ("asset",                  ASSET_PROPERTIES),
        ("work_order",             WORK_ORDER_PROPERTIES),
        ("lab_sample",             LAB_SAMPLE_PROPERTIES),
        ("lab_result",             LAB_RESULT_PROPERTIES),
        ("compliance_requirement", COMPLIANCE_REQUIREMENT_PROPERTIES),
        ("compliance_evidence",    COMPLIANCE_EVIDENCE_PROPERTIES),
        ("energy_reading",         ENERGY_READING_PROPERTIES),
        ("chemical_dose",          CHEMICAL_DOSE_PROPERTIES),
        ("discharger",             DISCHARGER_PROPERTIES),
        ("incident",               INCIDENT_PROPERTIES),
        ("capital_project",        CAPITAL_PROJECT_PROPERTIES),
    ):
        ids[api_name] = _upsert_object_type(cur, api_name, api_name)
        for p in props:
            _upsert_property(cur, ids[api_name], *p)

    # Every link puts its FK on the MANY side, which is also the side ingest
    # writes — a lab result carries sample_id, a work order carries asset_id.
    # The one inversion worth noting: many DISCHARGERS flow into one works, so
    # the discharger row carries works_id (the concept note's "inflow" edge).
    # link_type has no unique key on api_name, so delete-then-insert for idempotency.
    for api_name, from_type, to_type, fk in (
        ("works_units",              "treatment_works",        "process_unit",           "works_id"),
        ("unit_assets",              "process_unit",           "asset",                  "unit_id"),
        ("asset_work_orders",        "asset",                  "work_order",             "asset_id"),
        ("unit_lab_samples",         "process_unit",           "lab_sample",             "unit_id"),
        ("sample_results",           "lab_sample",             "lab_result",             "sample_id"),
        ("works_compliance",         "treatment_works",        "compliance_requirement", "works_id"),
        ("requirement_evidence",     "compliance_requirement", "compliance_evidence",    "requirement_id"),
        ("works_energy_readings",    "treatment_works",        "energy_reading",         "works_id"),
        ("works_chemical_doses",     "treatment_works",        "chemical_dose",          "works_id"),
        ("works_dischargers",        "treatment_works",        "discharger",             "works_id"),
        ("works_incidents",          "treatment_works",        "incident",               "works_id"),
        ("works_capital_projects",   "treatment_works",        "capital_project",        "works_id"),
    ):
        cur.execute("DELETE FROM link_type WHERE api_name = %s", (api_name,))
        cur.execute(
            "INSERT INTO link_type (api_name, from_type, to_type, cardinality, "
            "join_mechanism, fk_property) VALUES (%s,%s,%s,'one_to_many','fk_column',%s)",
            (api_name, ids[from_type], ids[to_type], fk))

    # record_lab_result — the pilot's write path. Non-gated: a lab result is a
    # measurement, not a decision, so there is nothing to approve. The validators
    # still run in the write path (determinand must resolve, unit must match).
    cur.execute(
        "INSERT INTO action_type (api_name, applies_to_type, params_schema, function_ref, "
        "requires_approval, approver_role, pii_params, side_effect) "
        "VALUES ('record_lab_result', NULL, %s, 'record_lab_result', false, NULL, %s, "
        "'Record an accredited-lab water quality result against a sample "
        "(determinand-resolved, limit-checked, exceedance-flagged)') "
        "ON CONFLICT (api_name) DO UPDATE SET params_schema=EXCLUDED.params_schema, "
        "function_ref=EXCLUDED.function_ref, pii_params=EXCLUDED.pii_params",
        (json.dumps(RECORD_LAB_RESULT_PARAMS_SCHEMA),
         json.dumps(RECORD_LAB_RESULT_PII_PARAMS)))

    # evaluate_lab_result — the ingest counterpart. The pipeline lands results
    # raw (core has no domain hooks, by design); this action then resolves the
    # determinand and judges the limit, so every evaluation is a locked, audited
    # mutation with a before/after — not a batch UPDATE nobody can account for.
    cur.execute(
        "INSERT INTO action_type (api_name, applies_to_type, params_schema, function_ref, "
        "requires_approval, approver_role, pii_params, side_effect) "
        "VALUES ('evaluate_lab_result', NULL, %s, 'evaluate_lab_result', false, NULL, '[]', "
        "'Resolve an ingested lab result''s determinand and judge it against "
        "discharge limits, flagging exceedances') "
        "ON CONFLICT (api_name) DO UPDATE SET params_schema=EXCLUDED.params_schema, "
        "function_ref=EXCLUDED.function_ref, pii_params=EXCLUDED.pii_params",
        (json.dumps(EVALUATE_LAB_RESULT_PARAMS_SCHEMA),))


def install_lab_source(conn, api_name, config, *, adapter="flat_file"):
    """Declare an accredited-lab results feed for this deployment.

    The split matters: the PACK knows that "SampleNo" is the sample's identity
    and "Result" is the value — that knowledge is the same at every utility.
    The DEPLOYMENT knows where the CSV exports land (`config` is the adapter's
    path/directory declaration).

    Two feeds read the SAME export, because one lab report row describes both a
    sample and a result. Sync `samples` first: `results` resolves its sample
    link by sample number, and a link that cannot resolve is rejected rather
    than silently orphaned.

    update_mode='replace' on both, because a lab export is a FULL STATEMENT of
    the report — a corrected, re-issued result must overwrite the original, not
    merge around it.
    """
    cur = conn.cursor(row_factory=dict_row)
    cur.execute(
        "INSERT INTO source_system (api_name, adapter, config, description) "
        "VALUES (%s,%s,%s,'Accredited lab results export') "
        "ON CONFLICT (api_name) DO UPDATE SET adapter=EXCLUDED.adapter, config=EXCLUDED.config "
        "RETURNING id", (api_name, adapter, json.dumps(config)))
    source_id = cur.fetchone()["id"]

    for feed, object_type, natural_key, fields, links in (
        ("samples", "lab_sample", ["sample_number"], LAB_SAMPLE_FIELDS, LAB_SAMPLE_LINKS),
        # A result's identity is sample x determinand AS REPORTED — if the lab
        # re-spells a determinand, that is a new statement, not an update.
        ("results", "lab_result", ["sample_number", "determinand_text"],
         LAB_RESULT_FIELDS, LAB_RESULT_LINKS),
    ):
        ot = cur.execute("SELECT id FROM object_type WHERE api_name=%s",
                         (object_type,)).fetchone()["id"]
        cur.execute(
            """INSERT INTO source_mapping
                   (source_system_id, object_type_id, feed, natural_key, field_map,
                    link_map, update_mode)
               VALUES (%s,%s,%s,%s,%s,%s,'replace')
               ON CONFLICT (source_system_id, feed) DO UPDATE SET
                   natural_key = EXCLUDED.natural_key,
                   field_map   = EXCLUDED.field_map,
                   link_map    = EXCLUDED.link_map,
                   update_mode = EXCLUDED.update_mode""",
            (source_id, ot, feed, json.dumps(natural_key), json.dumps(fields),
             json.dumps(links)))

    # Validate NOW, not at the first scheduled sync — a bad link or match
    # property should fail while an engineer is installing, not overnight at the
    # works when the first export lands.
    from ontology_engine.ingest import load_mapping, load_source
    source = load_source(conn, api_name)
    for feed in ("samples", "results"):
        load_mapping(conn, source, feed)
    return source_id
