"""Municipal pack — citizen-reported service delivery, accountability and outcomes.

Named for the domain, not the first client: the same pack serves any South
African municipality. A specific city (Johannesburg first) is an INSTANCE —
regions, wards, facilities, departments, service standards — loaded by that
city's own product repository, never declared here. Tenancy is
database-per-client, so there is no municipality object: the database IS the
municipality.

The modelling decisions everything else depends on:

  A COMPLAINT IS NOT AN INCIDENT. Ten residents reporting one burst pipe are ten
  complaints and one incident. The complaint carries what a resident
  experienced; the incident carries the operational failure. Assignment, SLA
  clocks, escalation, intervention and closure all live on the INCIDENT — put
  them on the complaint and one failure becomes ten work items, ten SLA
  breaches and a department that looks ten times busier than it is.

  CLOSED IS NOT FIXED. An incident has two independent state dimensions:
  `case_state` (how far the City's process has got) and `service_state`
  (whether the service actually works again). Officials can only move
  service_state to `claimed_restored`; only a resident's feedback moves it to
  `confirmed` or `disputed`, and a dispute reopens a closed case. KPIs read
  service_state, so closing tickets cannot improve a score.

  THE PROBLEM IS OLDER THAN THE REPORT. `problem_started_at` (resident-reported
  onset) is distinct from `first_reported_at`. A five-day outage reported today
  is not a five-hour-old failure.

  RESPONSIBILITY ATTACHES TO ROLES AND UNITS, NOT PEOPLE. Accountability is
  modelled on `role_position` (political / administrative / operational) and
  `org_unit`. `official` exists only so a conduct report CAN name someone; its
  identifying columns are PII, masked from the general read role, and
  executive views never join to it.

  THREE CLASSIFICATIONS, NEVER BLURRED. A conduct report is a
  `service_failure`, a `conduct_concern` or a `corruption_indicator`. The
  platform refers corruption indicators to the municipality's investigative
  function; it never concludes misconduct itself.

  CONSENT BEFORE CAPTURE. A citizen row cannot exist without the privacy-notice
  version they accepted (POPIA s18). Their channel address (phone / WhatsApp
  id) is PII; everything analytical keys on a pseudonymous `citizen_ref`.

The audit trail, PII masking and row scoping are engine features — the pack
declares what is personal, the engine enforces who sees it.
"""

import json

from psycopg.rows import dict_row

from ontology_engine.capability import SourceTier

PACK_ID = "municipal"

# Backing tables are prefixed so this pack co-installs with others (water_ops
# already claims `incident` and `asset`). Nothing above the schema sees it.
TABLE_PREFIX = "mu_"


def table_for(api_name: str) -> str:
    return f"{TABLE_PREFIX}{api_name}"


# --- controlled vocabularies -------------------------------------------------

CHANNELS = ("whatsapp", "sms", "ussd", "web", "voice", "walk_in", "qr")

# The initial taxonomy. Subcategories are deliberately short lists — a long list
# gets answered with whatever is on top. `other` routes to human triage.
CATEGORIES = {
    "water":             ("outage", "burst_pipe", "leak", "sewer_overflow", "low_pressure"),
    "electricity":       ("outage", "streetlight", "infrastructure", "illegal_connection"),
    "roads":             ("pothole", "damaged_road", "traffic_signal", "stormwater"),
    "waste":             ("missed_collection", "illegal_dumping", "overflowing_bin"),
    "municipal_offices": ("waiting_time", "unattended_counter", "staff_conduct",
                          "unresolved_query", "system_offline", "opened_late", "turned_away"),
    "billing":           ("incorrect_account", "disputed_charge", "meter_reading"),
    "housing":           ("application", "informal_settlement"),
    "public_safety":     ("street_hazard", "public_space"),
    "transport":         ("public_transport", "licensing"),
    "corruption":        ("bribery", "fraud", "abuse_of_office"),
    "other":             ("unclassified",),
}

SEVERITIES = ("low", "medium", "high", "critical")

# How far the City's process has got.
CASE_STATES = ("registered", "assigned", "acknowledged", "in_progress", "closed")

# Whether the service actually works again — independent of case_state.
SERVICE_STATES = ("unknown", "claimed_restored", "confirmed", "disputed")

TRIAGE_STATES = ("pending", "linked", "needs_human")

# A field inspector's finding on a sampled closure. "no_access" (gate locked,
# site unsafe) is recorded but counts for neither side.
FIELD_VERDICTS = ("fixed", "not_fixed", "no_access")

ACCOUNTABILITY_LEVELS = ("political", "administrative", "operational")

CONDUCT_CLASSIFICATIONS = ("service_failure", "conduct_concern", "corruption_indicator")
CONDUCT_STATES = ("received", "referred", "closed")
# What the investigative function concluded. The platform records it; it
# never reaches a conclusion of its own, and nothing else sets it.
CONDUCT_OUTCOMES = ("substantiated", "not_substantiated")

VISIT_OUTCOMES = ("helped", "partly_helped", "not_helped", "turned_away", "left_queue")

CLOSURE_OUTCOMES = ("resolved", "partially_resolved", "not_municipal", "duplicate", "unresolvable")

EXTERNAL_SYSTEMS = ("joburg_connect", "entity_ticket", "ombudsman", "councillor", "other")

EVIDENCE_KINDS = ("photo", "audio", "video", "document")

NOTIFICATION_PURPOSES = ("restoration_check", "rating_request", "assignment_update",
                         "ward_advisory", "conversation_reply", "staff_alert")
NOTIFICATION_CHANNELS = ("whatsapp", "sms", "email")
# queued -> sent -> answered (a question the resident replied to); failed after
# an attempt that did not go through; expired when no longer worth sending.
NOTIFICATION_STATES = ("queued", "sent", "failed", "answered", "expired")


# --- object declarations -----------------------------------------------------
# (api_name, data_type, required, indexed, pii)

# ── Governance & organisation ────────────────────────────────────────────────

PORTFOLIO_PROPERTIES = [
    # A mayoral committee portfolio: where POLITICAL oversight sits.
    ("portfolio_code", "text", True,  True,  False),
    ("name",           "text", True,  False, False),
]

DEPARTMENT_PROPERTIES = [
    ("department_code", "text", True,  True,  False),
    ("name",            "text", True,  False, False),
    # department / municipal_entity — entities (a water utility, a power utility)
    # have their own boards and systems, which changes how integration works.
    ("kind",            "text", True,  True,  False),
]

ORG_UNIT_PROPERTIES = [
    ("unit_code", "text", True,  True,  False),
    ("name",      "text", True,  False, False),
    ("unit_type", "text", False, True,  False),   # directorate / regional_office / depot / facility_team / triage
]

REGION_PROPERTIES = [
    ("region_code", "text", True,  True,  False),
    ("name",        "text", False, False, False),
]

WARD_PROPERTIES = [
    ("ward_number", "text",    True,  True,  False),
    ("name",        "text",    False, False, False),
    # Exposure for area-level rates (incidents per 10 000 residents). From the
    # census, not estimated — a wrong denominator is a wrong ranking.
    ("population",  "integer", False, False, False),
]

FACILITY_PROPERTIES = [
    ("facility_code",  "text",    True,  True,  False),
    ("name",           "text",    True,  False, False),
    ("facility_type",  "text",    True,  True,  False),   # customer_service_centre / licensing_centre / clinic / depot
    ("address",        "text",    False, False, False),
    ("latitude",       "numeric", False, False, False),
    ("longitude",      "numeric", False, False, False),
    # Exposure for normalisation: complaints per visitor, not raw counts, or a
    # busy office looks worse merely for being busy.
    ("counters_total", "integer", False, False, False),
    # How many counters the roster says should be staffed. "2 open" means
    # nothing until it is judged against the plan.
    ("scheduled_counters", "integer", False, False, False),
]

ASSET_PROPERTIES = [
    # Recurring incidents on ONE asset are the clearest signal of a systemic
    # failure (the same transformer, the same main, the same road segment).
    ("asset_ref",   "text",    True,  True,  False),
    ("asset_type",  "text",    True,  True,  False),   # water_main / transformer / streetlight / road_segment / bin_route
    ("description", "text",    False, False, False),
    ("latitude",    "numeric", False, False, False),
    ("longitude",   "numeric", False, False, False),
]

CONTRACTOR_PROPERTIES = [
    ("contractor_code", "text", True,  True,  False),
    ("name",            "text", True,  False, False),
    ("contract_ref",    "text", False, True,  False),
]

ROLE_POSITION_PROPERTIES = [
    ("position_code",        "text",    True,  True,  False),
    ("title",                "text",    True,  False, False),
    ("accountability_level", "text",    True,  True,  False),   # ACCOUNTABILITY_LEVELS
    # Which rung of the escalation ladder this position answers: 1 supervisor,
    # 2 operational manager, 3 director, 4 executive. NULL = not on the ladder.
    ("escalation_tier",      "integer", False, True,  False),
]

OFFICIAL_PROPERTIES = [
    # Exists only so a conduct report CAN name a person. Identity is PII and
    # masked from app_read: dashboards see positions, never names.
    ("employee_ref", "text", True,  True,  True),
    ("full_name",    "text", False, False, True),
    ("active",       "boolean", False, True, False),
]

# ── Services & standards ─────────────────────────────────────────────────────

SERVICE_PROPERTIES = [
    ("service_code", "text", True,  True,  False),
    ("name",         "text", True,  False, False),
    ("category",     "text", True,  True,  False),   # CATEGORIES key
    ("subcategory",  "text", False, True,  False),
]

SERVICE_STANDARD_PROPERTIES = [
    # Targets are AGREED with the municipality, never assumed. All clocks run
    # from the FIRST REPORT, not from assignment — otherwise slow triage hides
    # inside the SLA.
    ("standard_code",  "text",    True,  True,  False),
    ("ack_hours",      "integer", True,  False, False),
    ("action_hours",   "integer", True,  False, False),
    ("resolve_hours",  "integer", True,  False, False),
    ("status",         "text",    False, True,  False),   # proposed / agreed
]

# ── Citizen ──────────────────────────────────────────────────────────────────

CITIZEN_PROPERTIES = [
    # Pseudonymous: a keyed hash of the channel address. Analytics and repeat-
    # reporter detection key on this, never on the phone number.
    ("citizen_ref",        "text",      True,  True,  False),
    ("channel",            "text",      True,  True,  False),
    ("channel_address",    "text",      True,  False, True),    # phone / WhatsApp id — PII
    ("preferred_language", "text",      False, True,  False),
    ("consent_version",    "text",      True,  False, False),   # privacy notice accepted
    ("consent_at",         "timestamp", True,  False, False),
    ("updates_opt_in",     "boolean",   False, False, False),
]

# ── Cases ────────────────────────────────────────────────────────────────────

COMPLAINT_PROPERTIES = [
    ("complaint_number",      "text",      True,  True,  False),   # JL-2026-000184 — read down a phone
    ("channel",               "text",      True,  True,  False),
    ("received_at",           "timestamp", True,  True,  False),
    # Free text can name people and addresses, so it is PII. Category,
    # location and timings are what analytics need, and those are not.
    ("raw_text",              "text",      False, False, True),
    ("language",              "text",      False, True,  False),
    ("category",              "text",      False, True,  False),
    ("subcategory",           "text",      False, True,  False),
    ("location_text",         "text",      False, False, False),
    ("latitude",              "numeric",   False, False, False),
    ("longitude",             "numeric",   False, False, False),
    ("problem_started_at",    "timestamp", False, True,  False),   # resident-reported onset
    ("triage_state",          "text",      True,  True,  False),
    # What the classifier proposed and how sure it was. A suggestion, not a
    # decision: linking to an incident is a separate, audited human-or-rule act.
    # PII: the suggestion carries a translated summary of the resident's own
    # words, which can name people and places as readily as raw_text does. The
    # non-personal parts a general role needs (category, subcategory,
    # confidence) live in their own columns.
    ("suggested",             "jsonb",     False, False, True),
    ("classifier_confidence", "numeric",   False, False, False),
]

INCIDENT_PROPERTIES = [
    ("incident_number",    "text",      True,  True,  False),
    ("title",              "text",      True,  False, False),
    ("category",           "text",      True,  True,  False),
    ("subcategory",        "text",      False, True,  False),
    ("severity",           "text",      True,  True,  False),
    ("problem_started_at", "timestamp", False, True,  False),   # earliest onset across complaints
    ("first_reported_at",  "timestamp", True,  True,  False),   # the SLA clock starts HERE
    ("complaint_count",    "integer",   True,  False, False),
    ("case_state",         "text",      True,  True,  False),
    ("service_state",      "text",      True,  True,  False),
    ("assigned_at",        "timestamp", False, True,  False),
    ("acknowledged_at",    "timestamp", False, True,  False),
    ("acknowledged_by",    "text",      False, False, False),
    ("ack_due_at",         "timestamp", False, True,  False),
    ("action_due_at",      "timestamp", False, True,  False),
    ("resolve_due_at",     "timestamp", False, True,  False),
    ("closed_at",          "timestamp", False, True,  False),
    ("closure_outcome",    "text",      False, True,  False),
    ("closure_note",       "text",      False, False, False),
    ("confirmed_at",       "timestamp", False, True,  False),
    ("reopen_count",       "integer",   True,  False, False),
    ("escalation_level",   "integer",   True,  True,  False),
]

ESCALATION_PROPERTIES = [
    ("escalation_number", "text",      True,  True,  False),
    ("level",             "integer",   True,  True,  False),
    ("trigger_rule",      "text",      True,  True,  False),   # ack_overdue / action_overdue / resolve_overdue / manual
    ("reason",            "text",      True,  False, False),
    ("escalated_at",      "timestamp", True,  True,  False),
]

INTERVENTION_PROPERTIES = [
    ("intervention_number", "text",      True,  True,  False),
    ("description",         "text",      True,  False, False),
    ("recorded_by",         "text",      True,  False, False),
    ("started_at",          "timestamp", True,  True,  False),
    ("completed_at",        "timestamp", False, True,  False),
]

EXTERNAL_REFERENCE_PROPERTIES = [
    # The City's own references survive alongside ours — the platform must
    # never create a competing case history.
    ("system",       "text",      True,  True,  False),   # EXTERNAL_SYSTEMS
    ("reference",    "text",      True,  True,  False),
    ("subject_type", "text",      True,  True,  False),   # complaint / incident (polymorphic soft ref)
    ("subject_id",   "text",      True,  True,  False),
    ("recorded_at",  "timestamp", True,  False, False),
]

EVIDENCE_PROPERTIES = [
    ("evidence_ref",  "text",      True,  True,  False),
    ("kind",          "text",      True,  True,  False),   # EVIDENCE_KINDS
    ("storage_uri",   "text",      True,  False, True),    # media can identify people
    ("sha256",        "text",      True,  False, False),   # integrity: what was submitted is what is stored
    ("subject_type",  "text",      True,  True,  False),   # complaint / intervention / incident
    ("subject_id",    "text",      True,  True,  False),
    ("submitted_by",  "text",      True,  False, False),   # citizen / official
    ("captured_at",   "timestamp", False, False, False),
    # A perceptual fingerprint (e.g. a difference hash) computed by the caller,
    # so near-identical photos — cropped, resized, recompressed — can be found.
    ("perceptual_hash", "text",    False, True,  False),
    # Set when a closure photo needs a person to look at it (e.g. it closely
    # resembles another case's photo). A flag for review, never a verdict.
    ("review_flag",   "text",      False, True,  False),
    # Who added it (the authenticated actor), so a reviewer is never the person
    # whose work is being reviewed.
    ("added_by",      "text",      False, True,  False),
    ("review_outcome", "text",     False, True,  False),   # accepted / rejected
    ("reviewed_by",   "text",      False, True,  False),
    ("reviewed_at",   "timestamp", False, True,  False),
    ("review_note",   "text",      False, False, False),
]

FEEDBACK_PROPERTIES = [
    # The resident's verdict on a closure. The only path to service_state
    # `confirmed` — officials cannot confirm their own work.
    ("restored",    "boolean",   True,  True,  False),
    ("rating",      "integer",   False, True,  False),   # 1..5
    ("comment",     "text",      False, False, True),
    ("received_at", "timestamp", True,  True,  False),
]

SERVICE_VISIT_PROPERTIES = [
    # QR / short-code check-in at the door, check-out on leaving. Objective
    # waiting times from everyone who visits — not just from the angriest.
    ("visit_token",            "text",      True,  True,  False),
    ("arrived_at",             "timestamp", True,  True,  False),
    ("left_at",                "timestamp", False, True,  False),
    # Door to door. Not pure queueing time — but measured identically at every
    # facility, which is what makes facilities comparable.
    ("minutes_on_site",        "integer",   False, False, False),
    ("outcome",                "text",      False, True,  False),   # VISIT_OUTCOMES
    ("rating",                 "integer",   False, False, False),
    ("counters_open_observed", "integer",   False, False, False),
    ("purpose",                "text",      False, True,  False),
]

CONDUCT_REPORT_PROPERTIES = [
    ("report_number",  "text",      True,  True,  False),
    ("classification", "text",      True,  True,  False),   # CONDUCT_CLASSIFICATIONS
    ("narrative",      "text",      True,  False, True),    # allegations are PII
    ("reported_at",    "timestamp", True,  True,  False),
    ("state",          "text",      True,  True,  False),   # CONDUCT_STATES
    ("referred_to",    "text",      False, True,  False),   # the investigative function, e.g. a forensic unit
    ("referral_ref",   "text",      False, False, False),
    ("referred_at",    "timestamp", False, False, False),
    # The investigators' conclusion, recorded after referral (record_conduct_outcome).
    ("outcome",             "text",      False, True,  False),   # CONDUCT_OUTCOMES
    ("outcome_ref",         "text",      False, False, False),   # the investigators' own case reference
    ("outcome_summary",     "text",      False, False, True),    # can describe a person: PII
    ("outcome_recorded_at", "timestamp", False, False, False),
]

INDEX_SNAPSHOT_PROPERTIES = [
    # One published row of the Citizen Service Performance Index: one subject,
    # one level, one period, one METHOD VERSION. Published figures are
    # immutable — a revised method is a new version, never an overwrite — so a
    # trend line only ever compares like with like.
    ("snapshot_key",   "text",      True,  True,  False),   # level:subject:period_start:method
    ("level",          "text",      True,  True,  False),   # facility / ward / region / department
    ("subject_code",   "text",      True,  True,  False),
    ("period_start",   "date",      True,  True,  False),
    ("period_end",     "date",      True,  True,  False),
    ("method_version", "text",      True,  True,  False),
    ("accessibility",  "numeric",   False, False, False),   # 0–100, NULL = insufficient data
    ("responsiveness", "numeric",   False, False, False),
    ("resolution",     "numeric",   False, False, False),
    ("reliability",    "numeric",   False, False, False),
    ("experience",     "numeric",   False, False, False),
    ("composite",      "numeric",   False, True,  False),
    # Sample sizes, uncertainty bands, exposure-normalised diagnostics, weight
    # sensitivity and gaming flags — the numbers that make the score arguable.
    ("detail",         "jsonb",     True,  False, False),
    ("computed_at",    "timestamp", True,  False, False),
]


FIELD_CHECK_PROPERTIES = [
    # A closure no resident answered, drawn at random for a field inspection.
    # Silence is not evidence either way: a sample of silent closures, checked
    # on the ground, estimates how many of a unit's silent closures were really
    # fixed. A unit that closes unfixed work lowers its own estimate.
    ("check_number",  "text",      True,  True,  False),
    ("sample_month",  "date",      True,  True,  False),   # the month the draw belongs to
    ("reason",        "text",      True,  False, False),   # e.g. "random sample of unanswered closures (10%)"
    ("drawn_at",      "timestamp", True,  True,  False),
    ("drawn_by",      "text",      True,  False, False),
    ("verdict",       "text",      False, True,  False),   # FIELD_VERDICTS; NULL until inspected
    ("checked_by",    "text",      False, True,  False),
    ("checked_at",    "timestamp", False, True,  False),
    ("note",          "text",      False, False, False),
]


NOTIFICATION_PROPERTIES = [
    # The outbox. A message that leaves the platform is a RECORD first, written
    # by an audited action; a dispatcher sends it afterwards and records each
    # attempt. So "did we ask the resident?" is answerable, a restart loses
    # nothing, and a retry never double-sends (the key is the idempotency key).
    ("notification_key",    "text",      True,  True,  False),
    ("purpose",             "text",      True,  True,  False),   # NOTIFICATION_PURPOSES
    ("channel",             "text",      True,  True,  False),   # whatsapp / sms / email
    ("template",            "text",      False, False, False),   # an approved WhatsApp template, if one is needed
    ("body",                "text",      True,  False, True),    # can carry a personal link: PII
    ("address",             "text",      False, False, True),    # phone or email: PII
    ("status",              "text",      True,  True,  False),   # NOTIFICATION_STATES
    ("attempts",            "integer",   True,  False, False),
    ("last_error",          "text",      False, False, False),
    ("queued_at",           "timestamp", True,  True,  False),
    ("sent_at",             "timestamp", False, True,  False),
    ("answered_at",         "timestamp", False, True,  False),
    ("provider_message_id", "text",      False, True,  False),
    ("subject_number",      "text",      False, True,  False),   # the incident it concerns, if any
]


OBJECT_TYPES = (
    # (api_name, tier, properties)
    # Reference structure comes from the municipality's own registers —
    # required, because nothing routes without it.
    ("portfolio",          SourceTier.REQUIRED_EXTERNAL, PORTFOLIO_PROPERTIES),
    ("department",         SourceTier.REQUIRED_EXTERNAL, DEPARTMENT_PROPERTIES),
    ("org_unit",           SourceTier.REQUIRED_EXTERNAL, ORG_UNIT_PROPERTIES),
    ("region",             SourceTier.REQUIRED_EXTERNAL, REGION_PROPERTIES),
    ("ward",               SourceTier.REQUIRED_EXTERNAL, WARD_PROPERTIES),
    ("facility",           SourceTier.REQUIRED_EXTERNAL, FACILITY_PROPERTIES),
    ("service",            SourceTier.REQUIRED_EXTERNAL, SERVICE_PROPERTIES),
    ("service_standard",   SourceTier.REQUIRED_EXTERNAL, SERVICE_STANDARD_PROPERTIES),
    ("role_position",      SourceTier.REQUIRED_EXTERNAL, ROLE_POSITION_PROPERTIES),
    # Useful, but the platform runs without them at lower fidelity.
    ("asset",              SourceTier.DEGRADABLE,        ASSET_PROPERTIES),
    ("contractor",         SourceTier.DEGRADABLE,        CONTRACTOR_PROPERTIES),
    ("official",           SourceTier.OPTIONAL_ENRICHMENT,OFFICIAL_PROPERTIES),
    # The platform IS the system of record for everything citizens generate.
    ("citizen",            SourceTier.PACK_NATIVE,       CITIZEN_PROPERTIES),
    ("complaint",          SourceTier.PACK_NATIVE,       COMPLAINT_PROPERTIES),
    ("incident",           SourceTier.PACK_NATIVE,       INCIDENT_PROPERTIES),
    ("escalation",         SourceTier.PACK_NATIVE,       ESCALATION_PROPERTIES),
    ("intervention",       SourceTier.PACK_NATIVE,       INTERVENTION_PROPERTIES),
    ("external_reference", SourceTier.PACK_NATIVE,       EXTERNAL_REFERENCE_PROPERTIES),
    ("evidence",           SourceTier.PACK_NATIVE,       EVIDENCE_PROPERTIES),
    ("feedback",           SourceTier.PACK_NATIVE,       FEEDBACK_PROPERTIES),
    ("service_visit",      SourceTier.PACK_NATIVE,       SERVICE_VISIT_PROPERTIES),
    ("conduct_report",     SourceTier.PACK_NATIVE,       CONDUCT_REPORT_PROPERTIES),
    ("index_snapshot",     SourceTier.PACK_NATIVE,       INDEX_SNAPSHOT_PROPERTIES),
    ("notification",       SourceTier.PACK_NATIVE,       NOTIFICATION_PROPERTIES),
    ("field_check",        SourceTier.PACK_NATIVE,       FIELD_CHECK_PROPERTIES),
)

# Every FK sits on the MANY side. (api_name, from_type [one], to_type [many], fk)
LINKS = (
    # governance → organisation: political oversight vs administrative line
    ("portfolio_departments",   "portfolio",     "department",     "portfolio_id"),
    ("department_units",        "department",    "org_unit",       "department_id"),
    ("unit_positions",          "org_unit",      "role_position",  "org_unit_id"),
    ("position_officials",      "role_position", "official",       "role_position_id"),
    # geography
    ("region_wards",            "region",        "ward",           "region_id"),
    ("ward_facilities",         "ward",          "facility",       "ward_id"),
    ("ward_assets",             "ward",          "asset",          "ward_id"),
    ("region_units",            "region",        "org_unit",       "region_id"),
    # who runs a facility, who delivers a service, and to what standard
    ("unit_facilities",         "org_unit",      "facility",       "operating_unit_id"),
    ("department_services",     "department",    "service",        "department_id"),
    ("standard_services",       "service_standard", "service",     "service_standard_id"),
    # citizen → complaint → incident (many complaints, ONE incident)
    ("citizen_complaints",      "citizen",       "complaint",      "citizen_id"),
    ("incident_complaints",     "incident",      "complaint",      "incident_id"),
    ("facility_complaints",     "facility",      "complaint",      "facility_id"),
    ("ward_complaints",         "ward",          "complaint",      "ward_id"),
    # the incident is where operational responsibility attaches
    ("service_incidents",       "service",       "incident",       "service_id"),
    ("facility_incidents",      "facility",      "incident",       "facility_id"),
    ("ward_incidents",          "ward",          "incident",       "ward_id"),
    ("asset_incidents",         "asset",         "incident",       "asset_id"),
    ("unit_incidents",          "org_unit",      "incident",       "assigned_unit_id"),
    # accountability trail
    ("incident_escalations",    "incident",      "escalation",     "incident_id"),
    ("position_escalations",    "role_position", "escalation",     "escalated_to_id"),
    ("incident_interventions",  "incident",      "intervention",   "incident_id"),
    ("contractor_interventions","contractor",    "intervention",   "contractor_id"),
    ("incident_feedback",       "incident",      "feedback",       "incident_id"),
    ("citizen_feedback",        "citizen",       "feedback",       "citizen_id"),
    # visits
    ("facility_visits",         "facility",      "service_visit",  "facility_id"),
    ("citizen_visits",          "citizen",       "service_visit",  "citizen_id"),
    # conduct — restricted. Naming an official is possible, never required.
    ("complaint_conduct",       "complaint",     "conduct_report", "complaint_id"),
    ("facility_conduct",        "facility",      "conduct_report", "facility_id"),
    ("official_conduct",        "official",      "conduct_report", "official_id"),
    # the outbox
    ("incident_notifications",  "incident",      "notification",   "incident_id"),
    ("citizen_notifications",   "citizen",       "notification",   "citizen_id"),
    # field spot-checks of unanswered closures
    ("incident_field_checks",   "incident",      "field_check",    "incident_id"),
)

SEQUENCES = (
    "mu_complaint_seq", "mu_incident_seq", "mu_escalation_seq",
    "mu_intervention_seq", "mu_conduct_seq", "mu_evidence_seq", "mu_field_check_seq",
)


# --- action params schemas ---------------------------------------------------

_categories = list(CATEGORIES)
_subcategories = sorted({s for subs in CATEGORIES.values() for s in subs})

REGISTER_COMPLAINT_PARAMS = {
    "type": "object",
    "required": ["channel", "channel_address", "consent_version"],
    "properties": {
        "channel":            {"type": "string", "enum": list(CHANNELS)},
        "channel_address":    {"type": "string", "minLength": 3},
        # No complaint without the privacy notice the resident accepted.
        "consent_version":    {"type": "string", "minLength": 1},
        "updates_opt_in":     {"type": "boolean"},
        "language":           {"type": "string"},
        "raw_text":           {"type": "string"},
        "category":           {"type": "string", "enum": _categories},
        "subcategory":        {"type": "string", "enum": _subcategories},
        "location_text":      {"type": "string"},
        "latitude":           {"type": "number", "minimum": -90, "maximum": 90},
        "longitude":          {"type": "number", "minimum": -180, "maximum": 180},
        "facility_code":      {"type": "string"},
        "ward_number":        {"type": "string"},
        "problem_started_at": {"type": "string", "format": "date-time"},
        "received_at":        {"type": "string", "format": "date-time"},
        "suggested":          {"type": "object"},
        "classifier_confidence": {"type": "number", "minimum": 0, "maximum": 1},
    },
    "additionalProperties": False,
}

TRIAGE_COMPLAINT_PARAMS = {
    # Either link to an existing incident, or open a new one. Exactly one.
    "type": "object",
    "required": ["complaint_number"],
    "properties": {
        "complaint_number": {"type": "string"},
        "incident_number":  {"type": "string"},
        "new_incident": {
            "type": "object",
            "required": ["title", "category", "service_code", "severity"],
            "properties": {
                "title":         {"type": "string", "minLength": 1},
                "category":      {"type": "string", "enum": _categories},
                "subcategory":   {"type": "string", "enum": _subcategories},
                "service_code":  {"type": "string"},
                "severity":      {"type": "string", "enum": list(SEVERITIES)},
                "facility_code": {"type": "string"},
                "ward_number":   {"type": "string"},
                "asset_ref":     {"type": "string"},
            },
            "additionalProperties": False,
        },
    },
    "additionalProperties": False,
    "oneOf": [
        {"required": ["incident_number"], "not": {"required": ["new_incident"]}},
        {"required": ["new_incident"], "not": {"required": ["incident_number"]}},
    ],
}

FLAG_FOR_HUMAN_PARAMS = {
    "type": "object",
    "required": ["complaint_number", "reason"],
    "properties": {
        "complaint_number": {"type": "string"},
        "reason":           {"type": "string", "minLength": 1},
    },
    "additionalProperties": False,
}

ASSIGN_INCIDENT_PARAMS = {
    "type": "object",
    "required": ["incident_number", "unit_code"],
    "properties": {
        "incident_number": {"type": "string"},
        "unit_code":       {"type": "string"},
    },
    "additionalProperties": False,
}

ACKNOWLEDGE_INCIDENT_PARAMS = {
    "type": "object",
    "required": ["incident_number"],
    # No actor param — who acknowledged is the authenticated caller.
    "properties": {"incident_number": {"type": "string"}},
    "additionalProperties": False,
}

RECORD_INTERVENTION_PARAMS = {
    "type": "object",
    "required": ["incident_number", "description"],
    "properties": {
        "incident_number": {"type": "string"},
        "description":     {"type": "string", "minLength": 1},
        "contractor_code": {"type": "string"},
        "completed":       {"type": "boolean"},
    },
    "additionalProperties": False,
}

CLOSE_INCIDENT_PARAMS = {
    "type": "object",
    "required": ["incident_number", "outcome", "closure_note"],
    "properties": {
        "incident_number": {"type": "string"},
        "outcome":         {"type": "string", "enum": list(CLOSURE_OUTCOMES)},
        "closure_note":    {"type": "string", "minLength": 1},
        "evidence_refs":   {"type": "array", "items": {"type": "string"}},
    },
    "additionalProperties": False,
    # A closure claiming the problem is fixed must carry evidence. "resolved"
    # with nothing behind it is exactly the ticket-closing the platform exists
    # to stop.
    "allOf": [{
        "if": {"properties": {"outcome": {"const": "resolved"}}, "required": ["outcome"]},
        "then": {"required": ["evidence_refs"],
                 "properties": {"evidence_refs": {"minItems": 1}}},
    }],
}

RECORD_FEEDBACK_PARAMS = {
    "type": "object",
    "required": ["incident_number", "citizen_ref", "restored"],
    "properties": {
        "incident_number": {"type": "string"},
        "citizen_ref":     {"type": "string"},
        "restored":        {"type": "boolean"},
        "rating":          {"type": "integer", "minimum": 1, "maximum": 5},
        "comment":         {"type": "string"},
    },
    "additionalProperties": False,
}

ESCALATE_INCIDENT_PARAMS = {
    "type": "object",
    "required": ["incident_number", "level", "trigger_rule", "reason"],
    "properties": {
        "incident_number": {"type": "string"},
        "level":           {"type": "integer", "minimum": 1, "maximum": 4},
        "trigger_rule":    {"type": "string",
                            "enum": ["ack_overdue", "action_overdue", "resolve_overdue",
                                     "recurring", "manual"]},
        "reason":          {"type": "string", "minLength": 1},
        "as_of":           {"type": "string", "format": "date-time"},
    },
    "additionalProperties": False,
}

ADD_EVIDENCE_PARAMS = {
    "type": "object",
    "required": ["subject_type", "subject_number", "kind", "storage_uri", "sha256", "submitted_by"],
    "properties": {
        "subject_type":   {"type": "string", "enum": ["complaint", "incident", "intervention"]},
        "subject_number": {"type": "string"},
        "kind":           {"type": "string", "enum": list(EVIDENCE_KINDS)},
        "storage_uri":    {"type": "string", "minLength": 1},
        "sha256":         {"type": "string", "pattern": "^[0-9a-f]{64}$"},
        "submitted_by":   {"type": "string", "enum": ["citizen", "official"]},
        "captured_at":    {"type": "string", "format": "date-time"},
        "perceptual_hash": {"type": "string", "pattern": "^[0-9a-f]{16}$"},
        "review_flag":    {"type": "string", "maxLength": 200},
    },
    "additionalProperties": False,
}

RECORD_EXTERNAL_REFERENCE_PARAMS = {
    "type": "object",
    "required": ["subject_type", "subject_number", "system", "reference"],
    "properties": {
        "subject_type":   {"type": "string", "enum": ["complaint", "incident"]},
        "subject_number": {"type": "string"},
        "system":         {"type": "string", "enum": list(EXTERNAL_SYSTEMS)},
        "reference":      {"type": "string", "minLength": 1},
    },
    "additionalProperties": False,
}

CHECK_IN_VISIT_PARAMS = {
    "type": "object",
    "required": ["facility_code", "visit_token"],
    "properties": {
        "facility_code": {"type": "string"},
        "visit_token":   {"type": "string", "minLength": 6},
        "purpose":       {"type": "string"},
        "citizen_ref":   {"type": "string"},
        "arrived_at":    {"type": "string", "format": "date-time"},
    },
    "additionalProperties": False,
}

CHECK_OUT_VISIT_PARAMS = {
    "type": "object",
    "required": ["visit_token", "outcome"],
    "properties": {
        "visit_token":            {"type": "string"},
        "outcome":                {"type": "string", "enum": list(VISIT_OUTCOMES)},
        "rating":                 {"type": "integer", "minimum": 1, "maximum": 5},
        "counters_open_observed": {"type": "integer", "minimum": 0},
        "left_at":                {"type": "string", "format": "date-time"},
    },
    "additionalProperties": False,
}

FILE_CONDUCT_REPORT_PARAMS = {
    "type": "object",
    "required": ["classification", "narrative"],
    "properties": {
        "classification":   {"type": "string", "enum": list(CONDUCT_CLASSIFICATIONS)},
        "narrative":        {"type": "string", "minLength": 1},
        "complaint_number": {"type": "string"},
        "facility_code":    {"type": "string"},
        "employee_ref":     {"type": "string"},
    },
    "additionalProperties": False,
}

REFER_CONDUCT_REPORT_PARAMS = {
    "type": "object",
    "required": ["report_number", "referred_to"],
    "properties": {
        "report_number": {"type": "string"},
        "referred_to":   {"type": "string", "minLength": 1},
        "referral_ref":  {"type": "string"},
    },
    "additionalProperties": False,
}

RECORD_CONDUCT_OUTCOME_PARAMS = {
    "type": "object",
    "required": ["report_number", "outcome", "outcome_ref"],
    "properties": {
        "report_number": {"type": "string"},
        "outcome":       {"type": "string", "enum": list(CONDUCT_OUTCOMES)},
        "outcome_ref":   {"type": "string", "minLength": 1},
        "summary":       {"type": "string", "maxLength": 2000},
    },
    "additionalProperties": False,
}

_score = {"type": ["number", "null"], "minimum": 0, "maximum": 100}

RECORD_INDEX_SNAPSHOT_PARAMS = {
    "type": "object",
    "required": ["level", "subject_code", "period_start", "period_end", "method_version",
                 "accessibility", "responsiveness", "resolution", "reliability",
                 "experience", "composite", "detail"],
    "properties": {
        "level":          {"type": "string", "enum": ["facility", "ward", "region", "department"]},
        "subject_code":   {"type": "string", "minLength": 1},
        "period_start":   {"type": "string", "format": "date"},
        "period_end":     {"type": "string", "format": "date"},
        "method_version": {"type": "string", "minLength": 1},
        "accessibility":  _score, "responsiveness": _score, "resolution": _score,
        "reliability":    _score, "experience": _score, "composite": _score,
        "detail":         {"type": "object"},
    },
    "additionalProperties": False,
}

QUEUE_NOTIFICATION_PARAMS = {
    "type": "object",
    "required": ["notification_key", "purpose", "channel", "body"],
    "properties": {
        "notification_key": {"type": "string", "minLength": 8},
        "purpose":          {"type": "string", "enum": list(NOTIFICATION_PURPOSES)},
        "channel":          {"type": "string", "enum": list(NOTIFICATION_CHANNELS)},
        "body":             {"type": "string", "minLength": 1, "maxLength": 4096},
        "template":         {"type": "string"},
        "incident_number":  {"type": "string"},
        "citizen_ref":      {"type": "string"},
        "address":          {"type": "string"},
    },
    "additionalProperties": False,
}

RECORD_DELIVERY_PARAMS = {
    "type": "object",
    "required": ["notification_key", "outcome"],
    "properties": {
        "notification_key":    {"type": "string"},
        "outcome":             {"type": "string", "enum": ["sent", "failed", "answered", "expired"]},
        "provider_message_id": {"type": "string"},
        "error":               {"type": "string", "maxLength": 500},
    },
    "additionalProperties": False,
}

REVIEW_CLOSURE_PARAMS = {
    "type": "object",
    "required": ["incident_number", "evidence_ref", "outcome"],
    "properties": {
        "incident_number": {"type": "string"},
        "evidence_ref":    {"type": "string"},
        "outcome":         {"type": "string", "enum": ["accepted", "rejected"]},
        "note":            {"type": "string", "maxLength": 1000},
    },
    "additionalProperties": False,
    # A rejection must say why: the team whose closure is reopened needs to know.
    "allOf": [{"if": {"properties": {"outcome": {"const": "rejected"}}, "required": ["outcome"]},
               "then": {"required": ["note"], "properties": {"note": {"minLength": 3}}}}],
}

RECORD_RATING_PARAMS = {
    "type": "object",
    "required": ["incident_number", "citizen_ref", "rating"],
    "properties": {
        "incident_number": {"type": "string"},
        "citizen_ref":     {"type": "string"},
        "rating":          {"type": "integer", "minimum": 1, "maximum": 5},
    },
    "additionalProperties": False,
}

DRAW_FIELD_CHECK_PARAMS = {
    "type": "object",
    "required": ["incident_number", "sample_month", "reason"],
    "properties": {
        "incident_number": {"type": "string"},
        "sample_month":    {"type": "string", "format": "date"},
        "reason":          {"type": "string", "minLength": 3, "maxLength": 200},
    },
    "additionalProperties": False,
}

RECORD_FIELD_CHECK_PARAMS = {
    "type": "object",
    "required": ["check_number", "verdict"],
    "properties": {
        "check_number": {"type": "string"},
        "verdict":      {"type": "string", "enum": list(FIELD_VERDICTS)},
        "note":         {"type": "string", "maxLength": 1000},
    },
    "additionalProperties": False,
    # "Not fixed" reopens someone's closure: the team needs to know what was found.
    "allOf": [{"if": {"properties": {"verdict": {"const": "not_fixed"}}, "required": ["verdict"]},
               "then": {"required": ["note"], "properties": {"note": {"minLength": 3}}}}],
}

# (api_name, schema, pii_params, proposer_role, side_effect)
ACTIONS = (
    ("register_complaint", REGISTER_COMPLAINT_PARAMS,
     ["channel_address", "raw_text"], None,
     "Register a citizen complaint with a quotable reference, consent recorded"),
    ("triage_complaint", TRIAGE_COMPLAINT_PARAMS, [], None,
     "Link a complaint to an existing incident, or open a new incident for it"),
    ("flag_complaint_for_human", FLAG_FOR_HUMAN_PARAMS, [], None,
     "Send a complaint the classifier is unsure of to the human triage queue"),
    ("assign_incident", ASSIGN_INCIDENT_PARAMS, [], None,
     "Assign an incident to a responsible unit and start its SLA clocks"),
    ("acknowledge_incident", ACKNOWLEDGE_INCIDENT_PARAMS, [], None,
     "The responsible unit acknowledges an assigned incident"),
    ("record_intervention", RECORD_INTERVENTION_PARAMS, [], None,
     "Record corrective action taken on an incident"),
    ("close_incident", CLOSE_INCIDENT_PARAMS, [], None,
     "Close an incident with a coded outcome; 'resolved' requires evidence"),
    ("record_feedback", RECORD_FEEDBACK_PARAMS, ["comment"], None,
     "A resident confirms or disputes that the service was restored"),
    ("escalate_incident", ESCALATE_INCIDENT_PARAMS, [], None,
     "Escalate an incident up the accountability ladder"),
    ("add_evidence", ADD_EVIDENCE_PARAMS, ["storage_uri"], None,
     "Attach hashed evidence to a complaint, incident or intervention"),
    ("record_external_reference", RECORD_EXTERNAL_REFERENCE_PARAMS, [], None,
     "Record the municipality's own reference for a case"),
    ("check_in_visit", CHECK_IN_VISIT_PARAMS, [], None,
     "A resident checks in at a facility (QR / short code)"),
    ("check_out_visit", CHECK_OUT_VISIT_PARAMS, [], None,
     "A resident checks out, recording outcome and wait"),
    ("file_conduct_report", FILE_CONDUCT_REPORT_PARAMS, ["narrative", "employee_ref"], None,
     "File a restricted conduct report (service failure / conduct / corruption indicator)"),
    # Referral to investigators is restricted to integrity officers.
    ("refer_conduct_report", REFER_CONDUCT_REPORT_PARAMS, [], "integrity_officer",
     "Refer a conduct report to the municipality's investigative function"),
    ("record_conduct_outcome", RECORD_CONDUCT_OUTCOME_PARAMS, ["summary"], "integrity_officer",
     "Record what the investigative function concluded on a referred report; the platform never concludes"),
    ("queue_notification", QUEUE_NOTIFICATION_PARAMS, ["body", "address"], None,
     "Queue an outbound message (the outbox record); a dispatcher sends it"),
    ("record_delivery", RECORD_DELIVERY_PARAMS, [], None,
     "Record a send attempt, a reply or an expiry for a queued message"),
    ("review_closure_evidence", REVIEW_CLOSURE_PARAMS, [], "closure_reviewer",
     "A supervisor accepts or rejects a flagged closure photo; rejecting reopens the case"),
    ("record_rating", RECORD_RATING_PARAMS, [], None,
     "A resident rates the service after confirming or disputing a fix"),
    ("draw_field_check", DRAW_FIELD_CHECK_PARAMS, [], None,
     "Draw an unanswered closure into the month's random field sample"),
    ("record_field_check", RECORD_FIELD_CHECK_PARAMS, [], "closure_reviewer",
     "Record what a field inspection found on a sampled closure; not fixed reopens the case"),
    ("record_index_snapshot", RECORD_INDEX_SNAPSHOT_PARAMS, [], None,
     "Publish one immutable Citizen Service Performance Index row"),
)


# --- loader ------------------------------------------------------------------

def load(conn):
    """Idempotently load the municipal pack's registry rows and sequences."""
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

    for seq in SEQUENCES:
        cur.execute(f"CREATE SEQUENCE IF NOT EXISTS {seq}")

    for api_name, schema, pii_params, proposer_role, side_effect in ACTIONS:
        cur.execute(
            "INSERT INTO action_type (api_name, applies_to_type, params_schema, function_ref, "
            "requires_approval, approver_role, proposer_role, pii_params, side_effect) "
            "VALUES (%s, NULL, %s, %s, false, NULL, %s, %s, %s) "
            "ON CONFLICT (api_name) DO UPDATE SET params_schema=EXCLUDED.params_schema, "
            "function_ref=EXCLUDED.function_ref, proposer_role=EXCLUDED.proposer_role, "
            "pii_params=EXCLUDED.pii_params, side_effect=EXCLUDED.side_effect",
            (api_name, json.dumps(schema), api_name, proposer_role,
             json.dumps(pii_params), side_effect))
