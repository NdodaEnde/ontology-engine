"""Supply-chain pack definition — the alert queue and instruction workflow.

Scope is Tier 1 of the Clinix proposal, verbatim, and nothing else: a queue,
alerts that each carry an executable recommendation, instructions issued to a
named owner with an SLA, and closure tracked with a three-state outcome. No
dispatcher, no outbox daemon, no automated write-back, no WhatsApp, no
forecasting — see docs/design/pre-revenue-build-plan.md §Spec C.

Two design constraints run through everything here:

  THE INSTRUCTION RECORD IS THE OUTBOX RECORD, with a human where the dispatcher
  will later stand. It carries the `invocation_id` of the action that issued it —
  the same id its audit rows share, and the same id an automated dispatcher would
  use as its idempotency key. Closure by a human IS the CONFIRMED transition.
  Automation swaps the executor, not the bookkeeping.

  CLOSURE OUTCOMES ARE A CONTROLLED VOCABULARY plus free text, never free text
  alone. Instruction adherence is contractually load-bearing under Tier 2 of the
  proposal, and "83% executed as instructed, with these three systematic variance
  reasons" has to be computable, not read out of a comment field.

Both object types are Tier 0 / pack-native: the pack IS their system of record,
so they carry no binding and cannot fail to arrive.
"""

import json

from psycopg.rows import dict_row

from ontology_engine.capability import SourceTier

from .capability import ALERT_CLASSES

# The workflow these alert classes belong to — W1, the control tower.
W1_WORKFLOW = "w1_control_tower"

# --- controlled vocabulary --------------------------------------------------

OUTCOMES = (
    "executed_as_instructed",
    "executed_with_variance",
    "not_executed",
)

# Seeded from what a pharmacy actually does when it cannot follow an instruction.
# Deliberately short: a long list gets answered with whatever is at the top. The
# free-text field is what we mine at pilot end for the code we failed to
# anticipate — see the gate workshop, client obligation 5.
VARIANCE_REASONS = (
    "partial_quantity",
    "alternate_site_used",
    "alternate_item_used",
    "actioned_later_than_instructed",
    "other",
)

NOT_EXECUTED_REASONS = (
    "stock_not_found",
    "clinically_declined",
    "transport_unavailable",
    "already_resolved",
    "instruction_unclear",
    "no_capacity",
    "other",
)

ALERT_STATES = ("open", "acknowledged", "resolved")
INSTRUCTION_STATES = ("issued", "closed")


# --- object declarations ----------------------------------------------------
# (api_name, data_type, required, indexed, pii)

# The inventory half. Nothing here is pharmacy-specific — these are general
# inventory/replenishment objects, which is why the pack is named for the domain
# and not the first buyer. NAPPI lives on sku as a plain code; resolving it is
# the healthcare pack's job, bound alongside this one at a client instance.
#
# Inventory Position and Demand Signal carry BOTH effective time (`observed_at`
# / `occurred_at`) and entry time (`recorded_at`), deliberately mirroring the
# replay analysis. Detection and replay then read the same shape, so what the
# Discovery replay promises is literally what the live queue does.

SKU_PROPERTIES = [
    ("sku_code",        "text",    True,  True,  False),   # natural key
    ("name",            "text",    False, False, False),
    ("category",        "text",    False, True,  False),
    ("pack_size",       "text",    False, False, False),
    ("unit_value",      "numeric", False, False, False),   # rand, for value-at-risk
    ("shelf_life_days", "integer", False, False, False),
    ("cold_chain",      "boolean", False, True,  False),
    ("nappi_code",      "text",    False, True,  False),   # resolved by packs.healthcare
]

SITE_PROPERTIES = [
    ("site_code",          "text",    True,  True,  False),
    ("name",               "text",    False, False, False),
    ("site_type",          "text",    False, True,  False),  # pharmacy / theatre_store / ward / depot
    ("cold_chain_capable", "boolean", False, True,  False),
    ("transfer_lead_days", "integer", False, False, False),
]

BATCH_PROPERTIES = [
    ("batch_number",  "text", True,  True,  False),
    ("expiry",        "date", False, True,  False),   # the facet expiry_risk depends on
    ("recall_status", "text", False, True,  False),
]

INVENTORY_POSITION_PROPERTIES = [
    # The natural key is the trio a real extract actually carries — a stock file
    # has SiteCode, SKUCode, BatchNo columns, not a composite id. These are
    # denormalised alongside the resolved FKs on purpose: the same source column
    # both identifies the row and resolves its link, and identity has to be
    # expressible in columns the client can actually produce.
    ("site_code",    "text",      True,  True,  False),
    ("sku_code",     "text",      True,  True,  False),
    ("batch_number", "text",      True,  True,  False),
    ("quantity",     "numeric",   True,  False, False),
    ("status",       "text",      False, True,  False),   # available / reserved / quarantined
    ("observed_at",  "timestamp", True,  True,  False),   # effective time
    ("recorded_at",  "timestamp", True,  True,  False),   # entry time
]

SUPPLIER_PROPERTIES = [
    ("supplier_code",  "text",    True,  True,  False),
    ("name",           "text",    False, False, False),
    ("lead_time_days", "integer", False, False, False),
    ("otif_rate",      "numeric", False, False, False),
]

PURCHASE_ORDER_PROPERTIES = [
    ("po_number",      "text",    True,  True,  False),
    ("promised_date",  "date",    False, True,  False),
    ("quantity",       "numeric", False, False, False),
    ("price",          "numeric", False, False, False),
    ("status",         "text",    False, True,  False),
    ("tender_ref",     "text",    False, False, False),
]

DEMAND_SIGNAL_PROPERTIES = [
    ("site_code",   "text",      True,  True,  False),
    ("sku_code",    "text",      True,  True,  False),
    ("quantity",    "numeric",   True,  False, False),
    ("occurred_at", "timestamp", True,  True,  False),
    ("recorded_at", "timestamp", True,  True,  False),
]

SHIPMENT_PROPERTIES = [
    ("shipment_ref", "text",      True,  True,  False),
    ("dispatched_at", "timestamp", False, True,  False),  # the late_movement facet
    ("received_at",  "timestamp", False, True,  False),
    ("status",       "text",      False, True,  False),
]

FORECAST_PROPERTIES = [
    ("forecast_key",        "text",      True,  True,  False),
    ("horizon_days",        "integer",   False, False, False),
    ("predicted_quantity",  "numeric",   False, False, False),
    ("confidence_low",      "numeric",   False, False, False),
    ("confidence_high",     "numeric",   False, False, False),
    ("model_version",       "text",      False, False, False),
    ("generated_at",        "timestamp", False, True,  False),
]

ALERT_PROPERTIES = [
    ("alert_number",    "text",      True,  True,  False),   # natural key, human-quotable
    ("alert_class",     "text",      True,  True,  False),   # expiry_risk, stock_out_projection, ...
    ("severity",        "text",      False, True,  False),
    ("state",           "text",      True,  True,  False),
    # Polymorphic soft ref, following the governance store's convention: an alert
    # can be raised on anything, and a real FK per target type would mean altering
    # the schema every time a pack adds an object worth alerting on.
    ("raised_on_type",  "text",      False, True,  False),
    ("raised_on_id",    "text",      False, True,  False),
    ("raised_at",       "timestamp", True,  True,  False),
    ("summary",         "text",      True,  False, False),
    # Tier 1 of the proposal: "every alert carries a concrete, executable
    # recommendation — no alert is raised without an action path." Declared
    # required so the database enforces it, not just the function.
    ("recommendation",  "text",      True,  False, False),
    ("value_at_risk",   "numeric",   False, False, False),
    ("context",         "jsonb",     False, False, False),
    ("acknowledged_at", "timestamp", False, False, False),
    ("acknowledged_by", "text",      False, False, False),
    ("resolved_at",     "timestamp", False, False, False),
]

INSTRUCTION_PROPERTIES = [
    ("instruction_number", "text",      True,  True,  False),
    # The identity shared with the audit trail — and, later, with the outbox.
    ("invocation_id",      "uuid",      True,  True,  False),
    ("action_api_name",    "text",      False, True,  False),
    ("owner",              "text",      True,  True,  False),
    # A staff member's work address is personal information under POPIA, so it is
    # masked from the general read role. The queue can be operated without it.
    ("owner_email",        "text",      False, False, True),
    ("body",               "text",      True,  False, False),
    ("issued_at",          "timestamp", True,  True,  False),
    ("sla_due_at",         "timestamp", False, True,  False),
    ("state",              "text",      True,  True,  False),
    ("outcome",            "text",      False, True,  False),
    ("reason_code",        "text",      False, True,  False),
    ("variance_note",      "text",      False, False, False),
    ("closed_at",          "timestamp", False, True,  False),
    ("closed_by",          "text",      False, False, False),
    # Closure links are HMAC-verified rather than stored, so there is no token
    # column: only the single-use and expiry facts live here.
    ("link_expires_at",    "timestamp", False, False, False),
    ("link_used_at",       "timestamp", False, True,  False),
]


# --- action params schemas --------------------------------------------------

RAISE_ALERT_PARAMS = {
    "type": "object",
    "required": ["alert_class", "summary", "recommendation"],
    "properties": {
        "alert_class":    {"type": "string", "minLength": 1},
        "severity":       {"type": "string", "enum": ["low", "medium", "high"]},
        "summary":        {"type": "string", "minLength": 1},
        # minLength 1 is the schema-level half of the no-alert-without-an-action
        # rule; the function enforces the same thing against blank-ish input.
        "recommendation": {"type": "string", "minLength": 1},
        "raised_on_type": {"type": "string"},
        "raised_on_id":   {"type": "string"},
        "value_at_risk":  {"type": "number"},
        "context":        {"type": "object"},
    },
    "additionalProperties": False,
}

ACKNOWLEDGE_ALERT_PARAMS = {
    "type": "object",
    "required": ["alert_number"],
    "properties": {"alert_number": {"type": "string"}},
    # No `actor` param: who acknowledged is the authenticated caller the engine
    # is auditing under, taken from there. Accepting it as input would let the
    # object and the audit log name different people.
    "additionalProperties": False,
}

ISSUE_INSTRUCTION_PARAMS = {
    "type": "object",
    "required": ["alert_number", "owner", "body"],
    "properties": {
        "alert_number":    {"type": "string"},
        "owner":           {"type": "string", "minLength": 1},
        "owner_email":     {"type": "string"},
        "body":            {"type": "string", "minLength": 1},
        "action_api_name": {"type": "string"},
        "sla_hours":       {"type": "integer", "minimum": 1, "maximum": 720},
        "link_ttl_hours":  {"type": "integer", "minimum": 1, "maximum": 720},
    },
    "additionalProperties": False,
}

# The conditional requirements live in the schema rather than in the function so
# they are enforced identically at propose time and at execute time, by the same
# code path as every other action. A variance with no reason code is not a
# closure we are willing to record — it would be an anecdote in a dataset.
CLOSE_INSTRUCTION_PARAMS = {
    "type": "object",
    "required": ["instruction_number", "outcome", "closed_by"],
    "properties": {
        "instruction_number": {"type": "string"},
        "outcome":            {"type": "string", "enum": list(OUTCOMES)},
        "closed_by":          {"type": "string", "minLength": 1},
        "reason_code":        {"type": "string"},
        "variance_note":      {"type": "string"},
    },
    "additionalProperties": False,
    "allOf": [
        {
            "if": {"properties": {"outcome": {"const": "executed_with_variance"}},
                   "required": ["outcome"]},
            "then": {"required": ["reason_code", "variance_note"],
                     "properties": {"reason_code": {"enum": list(VARIANCE_REASONS)},
                                    "variance_note": {"minLength": 1}}},
        },
        {
            "if": {"properties": {"outcome": {"const": "not_executed"}},
                   "required": ["outcome"]},
            "then": {"required": ["reason_code"],
                     "properties": {"reason_code": {"enum": list(NOT_EXECUTED_REASONS)}}},
        },
    ],
}


# Backing tables are namespaced by pack; api_names are not. `purchase_order` is
# a perfectly good name for the ontology to use and a terrible one to claim
# globally in the schema — the demo pack already owns a table by that name, and
# a Clinix instance co-installs supply_chain, healthcare and common in ONE
# database. Prefixing the physical table is what makes packs co-installable;
# nothing above the schema layer ever sees it.
TABLE_PREFIX = "sc_"


def table_for(api_name: str) -> str:
    return f"{TABLE_PREFIX}{api_name}"


def _upsert_object_type(cur, api_name, tier):
    cur.execute(
        "INSERT INTO object_type (api_name, backing_table, pack_id, source_tier) "
        "VALUES (%s,%s,'supply_chain',%s) "
        "ON CONFLICT (api_name) DO UPDATE SET backing_table=EXCLUDED.backing_table, "
        "source_tier=EXCLUDED.source_tier RETURNING id",
        (api_name, table_for(api_name), int(tier)))
    return cur.fetchone()["id"]


def _upsert_property(cur, ot_id, api_name, data_type, required, indexed, pii):
    cur.execute(
        "INSERT INTO property (object_type_id, api_name, data_type, required, indexed, pii_flag) "
        "VALUES (%s,%s,%s,%s,%s,%s) "
        "ON CONFLICT (object_type_id, api_name) DO UPDATE SET "
        "data_type=EXCLUDED.data_type, required=EXCLUDED.required, "
        "indexed=EXCLUDED.indexed, pii_flag=EXCLUDED.pii_flag",
        (ot_id, api_name, data_type, required, indexed, pii))


def _upsert_action(cur, api_name, schema, function_ref, side_effect):
    cur.execute(
        "INSERT INTO action_type (api_name, applies_to_type, params_schema, function_ref, "
        "requires_approval, approver_role, pii_params, side_effect) "
        "VALUES (%s, NULL, %s, %s, false, NULL, '[]', %s) "
        "ON CONFLICT (api_name) DO UPDATE SET params_schema=EXCLUDED.params_schema, "
        "function_ref=EXCLUDED.function_ref, side_effect=EXCLUDED.side_effect",
        (api_name, json.dumps(schema), function_ref, side_effect))


def load(conn):
    """Idempotently load the supply-chain pack's registry rows and sequences."""
    cur = conn.cursor(row_factory=dict_row)

    ids = {}
    # Tier carried per object type, because the pre-flight check reads it from
    # the registry: pack-native objects need no binding and can never fail to
    # arrive; Tier 1 has no pack without it; Tier 2 degrades.
    for api_name, tier, props in (
        ("alert",              SourceTier.PACK_NATIVE,       ALERT_PROPERTIES),
        ("instruction",        SourceTier.PACK_NATIVE,       INSTRUCTION_PROPERTIES),
        ("forecast",           SourceTier.PACK_NATIVE,       FORECAST_PROPERTIES),
        ("sku",                SourceTier.REQUIRED_EXTERNAL, SKU_PROPERTIES),
        ("site",               SourceTier.REQUIRED_EXTERNAL, SITE_PROPERTIES),
        ("inventory_position", SourceTier.REQUIRED_EXTERNAL, INVENTORY_POSITION_PROPERTIES),
        ("batch",              SourceTier.DEGRADABLE,        BATCH_PROPERTIES),
        ("supplier",           SourceTier.DEGRADABLE,        SUPPLIER_PROPERTIES),
        ("purchase_order",     SourceTier.DEGRADABLE,        PURCHASE_ORDER_PROPERTIES),
        ("demand_signal",      SourceTier.DEGRADABLE,        DEMAND_SIGNAL_PROPERTIES),
        ("shipment",           SourceTier.DEGRADABLE,        SHIPMENT_PROPERTIES),
    ):
        ids[api_name] = _upsert_object_type(cur, api_name, tier)
        for p in props:
            _upsert_property(cur, ids[api_name], *p)

    # Every FK sits on the MANY side, which is also the side ingest writes.
    # link_type has no unique key on api_name, so delete-then-insert to stay
    # idempotent.
    for api_name, from_type, to_type, fk in (
        ("alert_instructions",  "alert",          "instruction",        "alert_id"),
        ("site_inventory",      "site",           "inventory_position", "site_id"),
        ("sku_inventory",       "sku",            "inventory_position", "sku_id"),
        ("batch_positions",     "batch",          "inventory_position", "batch_id"),
        ("sku_batches",         "sku",            "batch",              "sku_id"),
        ("site_demand",         "site",           "demand_signal",      "site_id"),
        ("sku_demand",          "sku",            "demand_signal",      "sku_id"),
        ("site_forecasts",      "site",           "forecast",           "site_id"),
        ("sku_forecasts",       "sku",            "forecast",           "sku_id"),
        ("supplier_orders",     "supplier",       "purchase_order",     "supplier_id"),
        ("sku_orders",          "sku",            "purchase_order",     "sku_id"),
        ("site_orders",         "site",           "purchase_order",     "site_id"),
        # Two edges to site, because a movement has two ends and the pair is what
        # makes "which corridor is late" answerable at all.
        ("site_dispatches",     "site",           "shipment",           "from_site_id"),
        ("site_receipts",       "site",           "shipment",           "to_site_id"),
        ("order_shipments",     "purchase_order", "shipment",           "purchase_order_id"),
    ):
        cur.execute("DELETE FROM link_type WHERE api_name = %s", (api_name,))
        cur.execute(
            "INSERT INTO link_type (api_name, from_type, to_type, cardinality, "
            "join_mechanism, fk_property) VALUES (%s,%s,%s,'one_to_many','fk_column',%s)",
            (api_name, ids[from_type], ids[to_type], fk))

    # Human-quotable identifiers. A pharmacist reads "INS-000412" down a phone;
    # a uuid is unusable for that, and the pilot's whole loop runs through people.
    cur.execute("CREATE SEQUENCE IF NOT EXISTS alert_number_seq")
    cur.execute("CREATE SEQUENCE IF NOT EXISTS instruction_number_seq")

    # ALERT_CLASSES as registry rows. Without this the declarations exist only in
    # Python, load_alert_classes() returns nothing, and require_mode() refuses a
    # pack that is in fact installed correctly — the derivation reads the
    # database, so the database is where the declarations have to be.
    for ac in ALERT_CLASSES:
        cur.execute(
            "INSERT INTO alert_class (api_name, pack_id, workflow, requires, requires_any) "
            "VALUES (%s,'supply_chain',%s,%s,%s) "
            "ON CONFLICT (api_name) DO UPDATE SET workflow=EXCLUDED.workflow, "
            "requires=EXCLUDED.requires, requires_any=EXCLUDED.requires_any",
            (ac.name, W1_WORKFLOW, json.dumps(list(ac.requires)),
             json.dumps([list(g) for g in ac.requires_any])))

    _upsert_action(cur, "raise_alert", RAISE_ALERT_PARAMS, "raise_alert",
                   "Raise an alert carrying a concrete, executable recommendation")
    _upsert_action(cur, "acknowledge_alert", ACKNOWLEDGE_ALERT_PARAMS, "acknowledge_alert",
                   "Acknowledge an open alert — a named person has seen it")
    _upsert_action(cur, "issue_instruction", ISSUE_INSTRUCTION_PARAMS, "issue_instruction",
                   "Issue a numbered instruction to a named owner with an SLA")
    _upsert_action(cur, "close_instruction", CLOSE_INSTRUCTION_PARAMS, "close_instruction",
                   "Close an instruction with a three-state outcome and coded reason")
