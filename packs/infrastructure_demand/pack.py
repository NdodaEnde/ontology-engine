"""Infrastructure-demand pack — what a district's funded infrastructure
programme will need, when, where, and at what stage.

Named for the domain, not the first client: built for the OR Tambo District
Development Model pilot, reusable by any district. A specific district is an
INSTANCE (its local municipalities, wards, role mappings, data-sharing
agreements), loaded by that district's own deployment, never declared here.
Tenancy is database-per-client, so there is no district object: the database
IS the district.

The modelling decisions everything else depends on:

  A BOQ LINE IS EVIDENCE, NOT DEMAND. `boq_line` holds what the engineer wrote,
  exactly as found (file, sheet, row). Demand is DERIVED from it — through a
  classification and, for most materials, a coefficient ("25 MPa concrete, m3"
  becomes bags of cement). Keeping the two apart is what makes every register
  figure traceable to a line someone can open.

  A HUMAN DECISION OUTRANKS A RE-RUN. A classification is `auto`, `confirmed`
  or `overridden`. Re-classifying a document after a taxonomy change updates
  `auto` rows only; a quantity surveyor's override survives every re-run.

  STAGES ARE NEVER ADDED TOGETHER. A project is planned, approved, tendered,
  awarded or actual, and demand carries its project's stage. MTEF allocations
  are budget ceilings, not procurement; a register that sums stages overstates
  what the district will actually buy.

  REVISIONS SUPERSEDE, THEY DO NOT OVERWRITE. Each BOQ file is a document
  identified by its SHA-256. A revised BOQ is a new document; the old one is
  marked superseded, and its lines stay as the record of what was believed.

POPIA classification: infrastructure plans and quantities are not personal
information. The exception is the SUPPLIER: a sole proprietor's registration
carries a natural person's name and contact details, so contact fields are
masked from the general (app_read) role.

Deliberately NOT declared yet (see README): register publishing, the
coefficient approval workflow and demand projection runs. Their object types
exist so the shape is fixed; their actions land with the derivation step.
"""

import json

from psycopg.rows import dict_row

from ontology_engine.capability import SourceTier

from .mechanism.models import BoqStatus, Stage

PACK_ID = "infrastructure_demand"

# Backing tables are prefixed so this pack co-installs with others — a district
# tenant is likely to run `municipal` too, and both packs have a reason to call
# something a `project` or a `supplier` one day.
TABLE_PREFIX = "idm_"


def table_for(api_name: str) -> str:
    return f"{TABLE_PREFIX}{api_name}"


# --- controlled vocabularies -------------------------------------------------

STAGES = tuple(s.value for s in Stage)          # planned → approved → tendered → awarded → actual
BOQ_STATUSES = tuple(s.value for s in BoqStatus)
DOCUMENT_STATUSES = ("current", "superseded")
CLASSIFICATION_STATUSES = ("auto", "confirmed", "overridden")
COEFFICIENT_STATUSES = ("draft", "approved")
SUPPLIER_REGISTRIES = ("csd", "cidb")


# --- object declarations -----------------------------------------------------
# (api_name, data_type, required, indexed, pii)

LOCAL_MUNICIPALITY_PROPERTIES = [
    ("mdb_code", "text", True,  True,  False),   # Municipal Demarcation Board code, e.g. EC157
    ("name",     "text", True,  False, False),
]

PROJECT_PROPERTIES = [
    ("project_ref",        "text", True,  True,  False),   # the district's own reference
    ("name",               "text", True,  False, False),
    ("mdb_code",           "text", False, True,  False),   # resolves the municipality link
    # The MDB ward ID, not the ward number: "Ward 14" exists in every local
    # municipality of a district, the 8-digit MDB ID exists once nationally.
    ("ward_code",          "text", False, True,  False),
    ("project_type",       "text", False, True,  False),   # water_reticulation / gravel_road / school_building ...
    ("implementing_agent", "text", False, True,  False),
    ("funding_source",     "text", False, True,  False),   # MIG / WSIG / RBIG / INEP / provincial / own revenue
    ("stage",              "text", True,  True,  False),   # STAGES
    ("start_date",         "date", False, True,  False),
    ("end_date",           "date", False, True,  False),
]

FUNDING_ALLOCATION_PROPERTIES = [
    ("project_ref",       "text",    True,  True,  False),
    ("financial_year",    "text",    True,  True,  False),   # municipal FY label, "2027/28"
    ("funding_source",    "text",    True,  True,  False),
    ("amount",            "numeric", True,  False, False),   # Rand, as allocated (a ceiling, not spend)
    ("allocation_status", "text",    False, True,  False),   # mtef / adjustment / final
]

MILESTONE_PROPERTIES = [
    ("project_ref",    "text", True,  True,  False),
    ("milestone_type", "text", True,  True,  False),   # site_handover / practical_completion ...
    ("planned_date",   "date", False, True,  False),
    ("actual_date",    "date", False, True,  False),
]

BOQ_DOCUMENT_PROPERTIES = [
    # Identity is the file's content, not its name: "BOQ_final_v3 (2).xlsx" is
    # not an identity, and the same bytes uploaded twice must converge.
    ("file_sha256", "text",      True,  True,  False),
    ("project_ref", "text",      True,  True,  False),
    ("file_name",   "text",      False, False, False),
    ("boq_status",  "text",      False, True,  False),   # BOQ_STATUSES
    ("doc_status",  "text",      True,  True,  False),   # DOCUMENT_STATUSES
    ("received_at", "timestamp", False, True,  False),
]

BOQ_LINE_PROPERTIES = [
    # file + sheet + row is the line's identity because it is the only thing an
    # official can open to check us: "Bill 3, row 41".
    ("file_sha256",     "text",    True,  True,  False),
    ("sheet",           "text",    True,  False, False),
    ("row_number",      "integer", True,  False, False),
    ("item_no",         "text",    False, False, False),
    ("section",         "text",    False, False, False),
    ("description",     "text",    True,  False, False),   # parent clause + sub-item, as joined
    ("raw_description", "text",    False, False, False),   # the row's own text only
    ("unit_raw",        "text",    False, False, False),
    ("quantity",        "numeric", False, False, False),
    ("rate",            "numeric", False, False, False),
    ("amount",          "numeric", False, False, False),
    ("flags",           "jsonb",   False, False, False),   # amount_mismatch / rate_only / missing_unit ...
]

LINE_CLASSIFICATION_PROPERTIES = [
    ("category_code",    "text",      False, True,  False),   # NULL = unclassified
    ("category_name",    "text",      False, False, False),
    ("unit",             "text",      False, False, False),   # canonical unit
    ("quantity",         "numeric",   False, False, False),   # in the canonical unit
    ("attributes",       "jsonb",     False, False, False),   # diameter_mm, concrete_mpa ...
    ("confidence",       "numeric",   True,  False, False),
    ("method",           "text",      True,  False, False),   # description / section_hint / unclassified / human
    ("status",           "text",      True,  True,  False),   # CLASSIFICATION_STATUSES
    ("taxonomy_version", "text",      True,  True,  False),
    ("flags",            "jsonb",     False, False, False),
    ("needs_review",     "boolean",   True,  True,  False),   # the review queue filters on this
    ("decided_by",       "text",      False, False, False),
    ("decided_at",       "timestamp", False, False, False),
    ("reason",           "text",      False, False, False),
]

RESOURCE_PROPERTIES = [
    ("resource_name", "text", True,  True,  False),   # "Cement (50kg bag)", "uPVC pipe Ø110mm Class 12"
    ("resource_type", "text", True,  True,  False),   # material / service / plant / skill / works
    ("unit",          "text", True,  False, False),
]

COEFFICIENT_PROPERTIES = [
    ("category_code",   "text",      True,  True,  False),
    ("resource_name",   "text",      True,  True,  False),
    ("attribute_key",   "text",      False, False, False),   # concrete_mpa / wall_thickness ...
    ("attribute_value", "text",      False, False, False),
    ("value",           "numeric",   True,  False, False),
    ("version",         "text",      True,  True,  False),
    ("coef_status",     "text",      True,  True,  False),   # COEFFICIENT_STATUSES
    ("approved_by",     "text",      False, False, False),
    ("approved_at",     "timestamp", False, False, False),
]

DEMAND_PROJECTION_PROPERTIES = [
    ("run_id",         "uuid",    True,  True,  False),
    ("project_ref",    "text",    True,  True,  False),
    ("resource_name",  "text",    True,  True,  False),
    ("resource_type",  "text",    True,  True,  False),
    ("unit",           "text",    True,  False, False),
    ("stage",          "text",    True,  True,  False),   # copied from the project at run time
    ("financial_year", "text",    True,  True,  False),
    ("quarter",        "integer", True,  True,  False),   # municipal: Q1 = Jul-Sep
    ("quantity",       "numeric", True,  False, False),
    ("value",          "numeric", False, False, False),
    ("confidence",     "numeric", True,  False, False),
    ("basis",          "text",    False, False, False),   # "direct" or the coefficient applied
]

SUPPLIER_PROPERTIES = [
    ("supplier_code",  "text", True,  True,  False),   # CSD MAAA number or CIDB CRS number
    ("registry",       "text", True,  True,  False),   # SUPPLIER_REGISTRIES
    ("name",           "text", True,  False, False),
    ("mdb_code",       "text", False, True,  False),
    ("cidb_grade",     "text", False, True,  False),
    ("class_of_works", "text", False, True,  False),   # CE / GB / EP ...
    ("commodity",      "text", False, True,  False),
    ("contact_name",   "text", False, False, True),    # natural person — masked
    ("contact_phone",  "text", False, False, True),    # masked
    ("contact_email",  "text", False, False, True),    # masked
]

REGISTER_VERSION_PROPERTIES = [
    ("version_number",      "text",      True,  True,  False),
    ("version_status",      "text",      True,  True,  False),   # draft / published
    ("taxonomy_version",    "text",      True,  False, False),
    ("coefficient_version", "text",      False, False, False),
    # The SHA-256 of every BOQ the version read: re-running from the same
    # inputs must give the same register, or it cannot be defended.
    ("input_hashes",        "jsonb",     False, False, False),
    ("inputs_sha256",       "text",      False, False, False),   # what the director signed
    ("register_sha256",     "text",      False, True,  False),   # what was published
    # The register exactly as the page showed it: a published version is read
    # back from here, never recomputed, so a later taxonomy cannot move it.
    ("register",            "jsonb",     False, False, False),
    ("projection_count",    "integer",   False, False, False),
    ("note",                "text",      False, False, False),
    ("published_at",        "timestamp", False, True,  False),
    ("published_by",        "text",      False, False, False),
]

OBJECT_TYPES = (
    # the district's own registers — no pack without them
    ("local_municipality",  SourceTier.REQUIRED_EXTERNAL,   LOCAL_MUNICIPALITY_PROPERTIES),
    ("project",             SourceTier.REQUIRED_EXTERNAL,   PROJECT_PROPERTIES),
    ("boq_document",        SourceTier.REQUIRED_EXTERNAL,   BOQ_DOCUMENT_PROPERTIES),
    ("boq_line",            SourceTier.REQUIRED_EXTERNAL,   BOQ_LINE_PROPERTIES),
    # richer with them, still useful without
    ("funding_allocation",  SourceTier.DEGRADABLE,          FUNDING_ALLOCATION_PROPERTIES),
    ("milestone",           SourceTier.DEGRADABLE,          MILESTONE_PROPERTIES),
    ("supplier",            SourceTier.OPTIONAL_ENRICHMENT, SUPPLIER_PROPERTIES),
    # the pack is the system of record
    ("line_classification", SourceTier.PACK_NATIVE,         LINE_CLASSIFICATION_PROPERTIES),
    ("resource",            SourceTier.PACK_NATIVE,         RESOURCE_PROPERTIES),
    ("coefficient",         SourceTier.PACK_NATIVE,         COEFFICIENT_PROPERTIES),
    ("demand_projection",   SourceTier.PACK_NATIVE,         DEMAND_PROJECTION_PROPERTIES),
    ("register_version",    SourceTier.PACK_NATIVE,         REGISTER_VERSION_PROPERTIES),
)

# Every FK sits on the MANY side, which is also the side ingest writes.
# (api_name, from_type [one], to_type [many], fk)
LINKS = (
    ("municipality_projects",  "local_municipality", "project",             "municipality_id"),
    ("municipality_suppliers", "local_municipality", "supplier",            "municipality_id"),
    ("project_allocations",    "project",            "funding_allocation",  "project_id"),
    ("project_milestones",     "project",            "milestone",           "project_id"),
    ("project_documents",      "project",            "boq_document",        "project_id"),
    ("document_lines",         "boq_document",       "boq_line",            "document_id"),
    ("line_classifications",   "boq_line",           "line_classification", "line_id"),
    ("line_projections",       "boq_line",           "demand_projection",   "line_id"),
    ("project_projections",    "project",            "demand_projection",   "project_id"),
    ("version_projections",    "register_version",   "demand_projection",   "register_version_id"),
)


# --- ingest field maps — the pack's knowledge of what the columns MEAN --------
# The deployment says where the files are; the pack says what they contain.
# The boq_workbook adapter (adapter.py) emits these field names.

PROJECT_FIELDS = {
    "ProjectRef": "project_ref", "Name": "name", "MDBCode": "mdb_code",
    "WardCode": "ward_code", "ProjectType": "project_type",
    "ImplementingAgent": "implementing_agent", "FundingSource": "funding_source",
    "Stage": "stage", "StartDate": "start_date", "EndDate": "end_date",
}
PROJECT_LINKS = {
    # Optional: a project with no municipality code must still land, so the
    # dry-run report can show the gap instead of hiding the project.
    "MDBCode": {"link": "municipality_projects", "match": "mdb_code", "optional": True},
}

DOCUMENT_FIELDS = {
    "FileSha256": "file_sha256", "ProjectRef": "project_ref", "FileName": "file_name",
    "BoqStatus": "boq_status", "DocStatus": "doc_status", "ReceivedAt": "received_at",
}
# NOT optional: a BOQ for a project the register does not know is a manifest
# error, rejected with a reason — never a demand figure with no stage or place.
DOCUMENT_LINKS = {
    "ProjectRef": {"link": "project_documents", "match": "project_ref"},
}

LINE_FIELDS = {
    "FileSha256": "file_sha256", "Sheet": "sheet", "Row": "row_number",
    "ItemNo": "item_no", "Section": "section", "Description": "description",
    "RawDescription": "raw_description", "Unit": "unit_raw", "Quantity": "quantity",
    "Rate": "rate", "Amount": "amount", "Flags": "flags",
}
LINE_LINKS = {
    "FileSha256": {"link": "document_lines", "match": "file_sha256"},
}

# (feed, object_type, natural_key, field_map, link_map)
FEEDS = (
    ("projects",  "project",      ["project_ref"],                        PROJECT_FIELDS,  PROJECT_LINKS),
    ("documents", "boq_document", ["file_sha256"],                        DOCUMENT_FIELDS, DOCUMENT_LINKS),
    ("lines",     "boq_line",     ["file_sha256", "sheet", "row_number"], LINE_FIELDS,     LINE_LINKS),
)


# --- action params schemas ---------------------------------------------------

def _category_codes():
    from .mechanism.taxonomy import load_taxonomy
    return [c.code for c in load_taxonomy().categories]


CLASSIFY_BOQ_LINE_PARAMS = {
    "type": "object",
    "required": ["line_id"],
    "properties": {"line_id": {"type": "string"}},
    "additionalProperties": False,
}

CONFIRM_CLASSIFICATION_PARAMS = {
    "type": "object",
    "required": ["classification_id"],
    "properties": {"classification_id": {"type": "string"}},
    "additionalProperties": False,
}


def reclassify_line_params():
    # The category enum doubles as the LLM tool schema: a model asked to fix a
    # line can only name a category that exists.
    return {
        "type": "object",
        "required": ["classification_id", "category_code", "reason"],
        "properties": {
            "classification_id": {"type": "string"},
            "category_code":     {"type": "string", "enum": _category_codes()},
            "reason":            {"type": "string", "minLength": 3},
        },
        "additionalProperties": False,
    }


ADVANCE_PROJECT_STAGE_PARAMS = {
    "type": "object",
    "required": ["project_ref", "to_stage", "evidence"],
    "properties": {
        "project_ref": {"type": "string"},
        "to_stage":    {"type": "string", "enum": list(STAGES[1:])},
        # A stage is a claim about money: "tendered" should point at an advert,
        # "awarded" at an award letter. Free text for now; a document link later.
        "evidence":    {"type": "string", "minLength": 3},
    },
    "additionalProperties": False,
}


PUBLISH_REGISTER_PARAMS = {
    "type": "object",
    "required": ["inputs_sha256", "note"],
    "properties": {
        # The digest of the inputs the proposer saw (/demand/register gives it).
        # Approval recomputes it; a mismatch means something changed in
        # between, and the publish is refused rather than signed blind.
        "inputs_sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
        "note":          {"type": "string", "minLength": 3},
    },
    "additionalProperties": False,
}


def actions():
    """(api_name, schema, requires_approval, approver_role, side_effect)."""
    return (
        ("classify_boq_line", CLASSIFY_BOQ_LINE_PARAMS, False, None,
         "Classify one BOQ line into the infrastructure demand taxonomy "
         "(human decisions are never overwritten)"),
        ("confirm_classification", CONFIRM_CLASSIFICATION_PARAMS, False, None,
         "An analyst confirms an automatic classification, clearing it from the review queue"),
        # Changing what a line IS changes the district's demand figures, so it
        # takes a second pair of eyes with the right qualification.
        ("reclassify_line", reclassify_line_params(), True, "quantity_surveyor",
         "Override a BOQ line's classification (quantity surveyor approves)"),
        # A stage change moves money between "budgeted" and "committed" in every
        # register view, so the infrastructure director signs it.
        ("advance_project_stage", ADVANCE_PROJECT_STAGE_PARAMS, True, "infrastructure_director",
         "Move a project forward through planned / approved / tendered / awarded / actual"),
        # A published register is what the district cites to suppliers and
        # Treasury, so the director signs it, and it is frozen once signed.
        ("publish_register", PUBLISH_REGISTER_PARAMS, True, "infrastructure_director",
         "Publish the demand register as a numbered, frozen version (director signs)"),
    )


# --- loader ------------------------------------------------------------------

def load(conn):
    """Idempotently load the infrastructure-demand pack's registry rows."""
    cur = conn.cursor(row_factory=dict_row)

    ids = {}
    for api_name, tier, props in OBJECT_TYPES:
        cur.execute(
            "INSERT INTO object_type (api_name, backing_table, pack_id, source_tier) "
            "VALUES (%s,%s,%s,%s) "
            "ON CONFLICT (api_name) DO UPDATE SET backing_table=EXCLUDED.backing_table, "
            "source_tier=EXCLUDED.source_tier RETURNING id",
            (api_name, table_for(api_name), PACK_ID, int(tier)))
        ids[api_name] = cur.fetchone()["id"]
        for name, dtype, required, indexed, pii in props:
            cur.execute(
                "INSERT INTO property (object_type_id, api_name, data_type, required, "
                "indexed, pii_flag) VALUES (%s,%s,%s,%s,%s,%s) "
                "ON CONFLICT (object_type_id, api_name) DO UPDATE SET "
                "data_type=EXCLUDED.data_type, required=EXCLUDED.required, "
                "indexed=EXCLUDED.indexed, pii_flag=EXCLUDED.pii_flag",
                (ids[api_name], name, dtype, required, indexed, pii))

    # link_type has no unique key on api_name: delete-then-insert stays idempotent.
    for api_name, from_type, to_type, fk in LINKS:
        cur.execute("DELETE FROM link_type WHERE api_name = %s", (api_name,))
        cur.execute(
            "INSERT INTO link_type (api_name, from_type, to_type, cardinality, "
            "join_mechanism, fk_property) VALUES (%s,%s,%s,'one_to_many','fk_column',%s)",
            (api_name, ids[from_type], ids[to_type], fk))

    for api_name, schema, gated, approver_role, side_effect in actions():
        cur.execute(
            "INSERT INTO action_type (api_name, applies_to_type, params_schema, function_ref, "
            "requires_approval, approver_role, pii_params, side_effect) "
            "VALUES (%s, NULL, %s, %s, %s, %s, '[]', %s) "
            "ON CONFLICT (api_name) DO UPDATE SET params_schema=EXCLUDED.params_schema, "
            "function_ref=EXCLUDED.function_ref, requires_approval=EXCLUDED.requires_approval, "
            "approver_role=EXCLUDED.approver_role, side_effect=EXCLUDED.side_effect",
            (api_name, json.dumps(schema), api_name, gated, approver_role, side_effect))


def install_boq_source(conn, api_name, config):
    """Declare this deployment's BOQ intake.

    The split matters: the PACK knows what a BOQ row means and how a project
    register is laid out; the DEPLOYMENT knows where the files are (`config`,
    see adapter.py). Three feeds read the same intake — sync them in order,
    projects → documents → lines, because each resolves its link to the one
    before, and a link that cannot resolve is rejected rather than orphaned.

    update_mode='replace' throughout: a re-sent project register or BOQ is a
    full statement of what is believed now.
    """
    from . import adapter  # noqa: F401 — registers the boq_workbook adapter

    cur = conn.cursor(row_factory=dict_row)
    cur.execute(
        "INSERT INTO source_system (api_name, adapter, config, description) "
        "VALUES (%s,'boq_workbook',%s,'District project register and BOQ workbooks') "
        "ON CONFLICT (api_name) DO UPDATE SET adapter=EXCLUDED.adapter, config=EXCLUDED.config "
        "RETURNING id", (api_name, json.dumps(config)))
    source_id = cur.fetchone()["id"]

    for feed, object_type, natural_key, fields, links in FEEDS:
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

    # Validate NOW: a bad link or match property should fail while an engineer
    # is installing, not when the district's first BOQ arrives.
    from ontology_engine.ingest import load_mapping, load_source
    source = load_source(conn, api_name)
    for feed, *_ in FEEDS:
        load_mapping(conn, source, feed)
    return source_id
