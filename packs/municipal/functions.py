"""Municipal pack domain functions — the case lifecycle as audited actions.

Every state change a citizen, triager, official or the escalation sweep makes
goes through the action engine, so each one is locked, validated against
CURRENT state and audited in the same transaction. The lifecycle rules live
here, where no caller (API, console, LLM bridge, sweep) can route around them.

Lifecycle, on the INCIDENT (complaints only link to it):

    registered ─assign→ assigned ─acknowledge→ acknowledged ─intervene→ in_progress ─close→ closed
                                     └──────────── intervene ───────────┘                     │
                                                    in_progress ←── resident disputes ────────┘

and independently, service_state:

    unknown ─close(resolved)→ claimed_restored ─resident→ confirmed | disputed
"""

import datetime

from psycopg.types.json import Json

from ontology_engine.errors import RevalidationError, ValidationError
from ontology_engine.functions import Mutation, register_function

from .pseudonym import citizen_ref_for

OPEN_STATES = ("registered", "assigned", "acknowledged", "in_progress")


# --- helpers -----------------------------------------------------------------

def _year(cur):
    cur.execute("SELECT extract(year FROM now())::int AS y")
    return cur.fetchone()["y"]


def _number(cur, sequence, prefix, with_year=True):
    cur.execute("SELECT nextval(%s) AS n", (sequence,))
    n = cur.fetchone()["n"]
    return f"{prefix}-{_year(cur)}-{n:06d}" if with_year else f"{prefix}-{n:06d}"


def _id_by(cur, table, column, value, what):
    """Resolve a natural key to an id, or refuse. Unknown reference data is
    untrustworthy input — a complaint routed to a facility that does not exist
    is worse than one refused."""
    if value is None:
        return None
    cur.execute(f"SELECT id FROM {table} WHERE {column} = %s", (value,))
    row = cur.fetchone()
    if row is None:
        raise ValidationError(f"unknown {what} {value!r}")
    return row["id"]


def _due_dates(cur, service_id, first_reported_at):
    """SLA due times from the service's standard, measured from the FIRST
    REPORT. Not from assignment: a clock that starts at assignment lets slow
    triage disappear inside the SLA."""
    cur.execute(
        "SELECT st.ack_hours, st.action_hours, st.resolve_hours "
        "  FROM mu_service s JOIN mu_service_standard st ON st.id = s.service_standard_id "
        " WHERE s.id = %s", (service_id,))
    st = cur.fetchone()
    if st is None:
        return None, None, None
    h = datetime.timedelta(hours=1)
    return (first_reported_at + st["ack_hours"] * h,
            first_reported_at + st["action_hours"] * h,
            first_reported_at + st["resolve_hours"] * h)


def _require_open(incident):
    if incident["case_state"] == "closed":
        raise RevalidationError(f"incident {incident['incident_number']} is closed")


# --- intake ------------------------------------------------------------------

@register_function("register_complaint")
class RegisterComplaint:
    """Register what a resident reported. Creates the pseudonymous citizen on
    first contact — and only with the privacy-notice version they accepted."""

    def lock_targets(self, params):
        return []

    def apply(self, cur, locked, params, invocation_id=None, actor=None):
        mutations = []
        ref = citizen_ref_for(params["channel"], params["channel_address"])

        cur.execute("SELECT * FROM mu_citizen WHERE citizen_ref = %s FOR UPDATE", (ref,))
        citizen = cur.fetchone()
        if citizen is None:
            cur.execute(
                "INSERT INTO mu_citizen (citizen_ref, channel, channel_address, "
                "  preferred_language, consent_version, consent_at, updates_opt_in) "
                "VALUES (%s,%s,%s,%s,%s,now(),%s) RETURNING *",
                (ref, params["channel"], params["channel_address"], params.get("language"),
                 params["consent_version"], params.get("updates_opt_in", False)))
            citizen = cur.fetchone()
            mutations.append(Mutation("citizen", citizen["id"], None, dict(citizen)))
        elif citizen["consent_version"] != params["consent_version"]:
            # A newer notice accepted: the consent on record must be the latest.
            before = dict(citizen)
            cur.execute(
                "UPDATE mu_citizen SET consent_version=%s, consent_at=now() "
                "WHERE id=%s RETURNING *", (params["consent_version"], citizen["id"]))
            citizen = cur.fetchone()
            mutations.append(Mutation("citizen", citizen["id"], before, dict(citizen)))

        facility_id = _id_by(cur, "mu_facility", "facility_code",
                             params.get("facility_code"), "facility")
        ward_id = _id_by(cur, "mu_ward", "ward_number", params.get("ward_number"), "ward")
        if ward_id is None and facility_id is not None:
            cur.execute("SELECT ward_id FROM mu_facility WHERE id=%s", (facility_id,))
            ward_id = cur.fetchone()["ward_id"]

        number = _number(cur, "mu_complaint_seq", "C")
        cur.execute(
            "INSERT INTO mu_complaint (complaint_number, channel, received_at, raw_text, "
            "  language, category, subcategory, location_text, latitude, longitude, "
            "  problem_started_at, triage_state, suggested, classifier_confidence, "
            "  citizen_id, facility_id, ward_id) "
            "VALUES (%s,%s,COALESCE(%s::timestamptz, now()),%s,%s,%s,%s,%s,%s,%s,"
            "  %s::timestamptz,'pending',%s,%s,%s,%s,%s) RETURNING *",
            (number, params["channel"], params.get("received_at"), params.get("raw_text"),
             params.get("language"), params.get("category"), params.get("subcategory"),
             params.get("location_text"), params.get("latitude"), params.get("longitude"),
             params.get("problem_started_at"), Json(params.get("suggested") or {}),
             params.get("classifier_confidence"), citizen["id"], facility_id, ward_id))
        complaint = cur.fetchone()
        mutations.append(Mutation("complaint", complaint["id"], None, dict(complaint)))
        return mutations


@register_function("flag_complaint_for_human")
class FlagComplaintForHuman:
    """Uncertain routing goes to a person, never silently to a department."""

    def lock_targets(self, params):
        return [("mu_complaint", "complaint_number", params["complaint_number"])]

    def apply(self, cur, locked, params, invocation_id=None, actor=None):
        c = locked[("mu_complaint", params["complaint_number"])]
        if c is None:
            raise RevalidationError("complaint not found")
        if c["triage_state"] == "linked":
            raise RevalidationError("complaint is already linked to an incident")
        suggested = dict(c["suggested"] or {})
        suggested["human_review_reason"] = params["reason"]
        cur.execute(
            "UPDATE mu_complaint SET triage_state='needs_human', suggested=%s "
            "WHERE id=%s RETURNING *", (Json(suggested), c["id"]))
        after = cur.fetchone()
        return [Mutation("complaint", after["id"], dict(c), dict(after))]


@register_function("triage_complaint")
class TriageComplaint:
    """Link a complaint to the incident it reports — an existing one, or a new
    one opened here. This is the step that turns 300 messages into the one
    failure they describe."""

    def lock_targets(self, params):
        targets = [("mu_complaint", "complaint_number", params["complaint_number"])]
        if params.get("incident_number"):
            targets.append(("mu_incident", "incident_number", params["incident_number"]))
        return targets

    def apply(self, cur, locked, params, invocation_id=None, actor=None):
        c = locked[("mu_complaint", params["complaint_number"])]
        if c is None:
            raise RevalidationError("complaint not found")
        if c["incident_id"] is not None:
            raise RevalidationError("complaint is already linked to an incident")

        onset = c["problem_started_at"] or c["received_at"]
        mutations = []

        if params.get("incident_number"):
            inc = locked[("mu_incident", params["incident_number"])]
            if inc is None:
                raise RevalidationError("incident not found")
            # A fresh report of a "fixed" problem is a new incident, so that
            # recurrence on the same asset/facility is countable — not a quiet
            # edit to history.
            _require_open(inc)
            first = min(inc["first_reported_at"], c["received_at"])
            started = min(x for x in (inc["problem_started_at"], onset) if x is not None)
            ack, act, res = _due_dates(cur, inc["service_id"], first)
            cur.execute(
                "UPDATE mu_incident SET complaint_count = complaint_count + 1, "
                "  first_reported_at=%s, problem_started_at=%s, "
                "  ack_due_at=COALESCE(%s, ack_due_at), action_due_at=COALESCE(%s, action_due_at), "
                "  resolve_due_at=COALESCE(%s, resolve_due_at) "
                "WHERE id=%s RETURNING *", (first, started, ack, act, res, inc["id"]))
            after = cur.fetchone()
            mutations.append(Mutation("incident", after["id"], dict(inc), dict(after)))
            incident_id = after["id"]
        else:
            n = params["new_incident"]
            service_id = _id_by(cur, "mu_service", "service_code", n["service_code"], "service")
            facility_id = _id_by(cur, "mu_facility", "facility_code",
                                 n.get("facility_code"), "facility") or c["facility_id"]
            ward_id = _id_by(cur, "mu_ward", "ward_number",
                             n.get("ward_number"), "ward") or c["ward_id"]
            asset_id = _id_by(cur, "mu_asset", "asset_ref", n.get("asset_ref"), "asset")
            ack, act, res = _due_dates(cur, service_id, c["received_at"])
            number = _number(cur, "mu_incident_seq", "INC")
            cur.execute(
                "INSERT INTO mu_incident (incident_number, title, category, subcategory, "
                "  severity, problem_started_at, first_reported_at, complaint_count, "
                "  case_state, service_state, ack_due_at, action_due_at, resolve_due_at, "
                "  reopen_count, escalation_level, service_id, facility_id, ward_id, asset_id) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,1,'registered','unknown',%s,%s,%s,0,0,%s,%s,%s,%s) "
                "RETURNING *",
                (number, n["title"], n["category"], n.get("subcategory"), n["severity"],
                 onset, c["received_at"], ack, act, res,
                 service_id, facility_id, ward_id, asset_id))
            after = cur.fetchone()
            mutations.append(Mutation("incident", after["id"], None, dict(after)))
            incident_id = after["id"]

        cur.execute(
            "UPDATE mu_complaint SET incident_id=%s, triage_state='linked' "
            "WHERE id=%s RETURNING *", (incident_id, c["id"]))
        c_after = cur.fetchone()
        mutations.append(Mutation("complaint", c_after["id"], dict(c), dict(c_after)))
        return mutations


# --- the accountability loop -------------------------------------------------

@register_function("assign_incident")
class AssignIncident:
    def lock_targets(self, params):
        return [("mu_incident", "incident_number", params["incident_number"])]

    def apply(self, cur, locked, params, invocation_id=None, actor=None):
        inc = locked[("mu_incident", params["incident_number"])]
        if inc is None:
            raise RevalidationError("incident not found")
        _require_open(inc)
        unit_id = _id_by(cur, "mu_org_unit", "unit_code", params["unit_code"], "org unit")
        # Reassignment resets acknowledgement: the new unit has not seen it yet.
        # The SLA clock does NOT reset — it belongs to the resident, not the unit.
        cur.execute(
            "UPDATE mu_incident SET assigned_unit_id=%s, assigned_at=now(), "
            "  case_state = CASE WHEN case_state = 'in_progress' THEN case_state ELSE 'assigned' END, "
            "  acknowledged_at = CASE WHEN case_state = 'in_progress' THEN acknowledged_at END, "
            "  acknowledged_by = CASE WHEN case_state = 'in_progress' THEN acknowledged_by END "
            "WHERE id=%s RETURNING *", (unit_id, inc["id"]))
        after = cur.fetchone()
        return [Mutation("incident", after["id"], dict(inc), dict(after))]


@register_function("acknowledge_incident")
class AcknowledgeIncident:
    def lock_targets(self, params):
        return [("mu_incident", "incident_number", params["incident_number"])]

    def apply(self, cur, locked, params, invocation_id=None, actor=None):
        inc = locked[("mu_incident", params["incident_number"])]
        if inc is None:
            raise RevalidationError("incident not found")
        if inc["case_state"] != "assigned":
            raise RevalidationError(
                f"only an assigned incident can be acknowledged (state: {inc['case_state']})")
        cur.execute(
            "UPDATE mu_incident SET case_state='acknowledged', acknowledged_at=now(), "
            "  acknowledged_by=%s WHERE id=%s RETURNING *", (actor, inc["id"]))
        after = cur.fetchone()
        return [Mutation("incident", after["id"], dict(inc), dict(after))]


@register_function("record_intervention")
class RecordIntervention:
    def lock_targets(self, params):
        return [("mu_incident", "incident_number", params["incident_number"])]

    def apply(self, cur, locked, params, invocation_id=None, actor=None):
        inc = locked[("mu_incident", params["incident_number"])]
        if inc is None:
            raise RevalidationError("incident not found")
        _require_open(inc)
        if inc["assigned_unit_id"] is None:
            raise RevalidationError("assign the incident before recording work on it")
        contractor_id = _id_by(cur, "mu_contractor", "contractor_code",
                               params.get("contractor_code"), "contractor")
        number = _number(cur, "mu_intervention_seq", "INT")
        cur.execute(
            "INSERT INTO mu_intervention (intervention_number, description, recorded_by, "
            "  started_at, completed_at, incident_id, contractor_id) "
            "VALUES (%s,%s,%s,now(),CASE WHEN %s THEN now() END,%s,%s) RETURNING *",
            (number, params["description"], actor, bool(params.get("completed")),
             inc["id"], contractor_id))
        iv = cur.fetchone()
        # Acting on an incident IS acknowledging it — but the timestamp records
        # when that first happened, so a late acknowledgement still reads late.
        cur.execute(
            "UPDATE mu_incident SET case_state='in_progress', "
            "  acknowledged_at=COALESCE(acknowledged_at, now()), "
            "  acknowledged_by=COALESCE(acknowledged_by, %s) WHERE id=%s RETURNING *",
            (actor, inc["id"]))
        after = cur.fetchone()
        return [Mutation("intervention", iv["id"], None, dict(iv)),
                Mutation("incident", after["id"], dict(inc), dict(after))]


@register_function("close_incident")
class CloseIncident:
    """Close the CASE. Whether the SERVICE is restored is not the closer's call:
    a 'resolved' closure moves service_state only to `claimed_restored`."""

    def lock_targets(self, params):
        return [("mu_incident", "incident_number", params["incident_number"])]

    def apply(self, cur, locked, params, invocation_id=None, actor=None):
        inc = locked[("mu_incident", params["incident_number"])]
        if inc is None:
            raise RevalidationError("incident not found")
        _require_open(inc)
        if inc["assigned_unit_id"] is None:
            raise RevalidationError("an unassigned incident cannot be closed")

        refs = params.get("evidence_refs") or []
        if refs:
            # Evidence must belong to THIS incident (directly, or via its
            # interventions) — a photo from another case proves nothing here.
            cur.execute(
                "SELECT evidence_ref FROM mu_evidence e WHERE e.evidence_ref = ANY(%s) AND ("
                "  (e.subject_type='incident' AND e.subject_id = %s) OR "
                "  (e.subject_type='intervention' AND e.subject_id IN "
                "     (SELECT id::text FROM mu_intervention WHERE incident_id = %s)))",
                (refs, str(inc["id"]), inc["id"]))
            found = {r["evidence_ref"] for r in cur.fetchall()}
            missing = sorted(set(refs) - found)
            if missing:
                raise RevalidationError(
                    f"evidence not attached to this incident: {', '.join(missing)}")

        service_state = "claimed_restored" if params["outcome"] == "resolved" else inc["service_state"]
        cur.execute(
            "UPDATE mu_incident SET case_state='closed', closed_at=now(), closure_outcome=%s, "
            "  closure_note=%s, service_state=%s WHERE id=%s RETURNING *",
            (params["outcome"], params["closure_note"], service_state, inc["id"]))
        after = cur.fetchone()
        return [Mutation("incident", after["id"], dict(inc), dict(after))]


@register_function("record_feedback")
class RecordFeedback:
    """The resident's verdict on a closure — the only path to `confirmed`, and a
    dispute reopens the case. Only a resident who reported this incident can
    give it."""

    def lock_targets(self, params):
        return [("mu_incident", "incident_number", params["incident_number"])]

    def apply(self, cur, locked, params, invocation_id=None, actor=None):
        inc = locked[("mu_incident", params["incident_number"])]
        if inc is None:
            raise RevalidationError("incident not found")
        if inc["case_state"] != "closed":
            raise RevalidationError("feedback verifies a closure; this incident is not closed")
        cur.execute(
            "SELECT ci.id FROM mu_citizen ci JOIN mu_complaint co ON co.citizen_id = ci.id "
            " WHERE ci.citizen_ref = %s AND co.incident_id = %s LIMIT 1",
            (params["citizen_ref"], inc["id"]))
        row = cur.fetchone()
        if row is None:
            raise RevalidationError("only a resident who reported this incident can verify it")

        cur.execute(
            "INSERT INTO mu_feedback (restored, rating, comment, received_at, incident_id, citizen_id) "
            "VALUES (%s,%s,%s,now(),%s,%s) RETURNING *",
            (params["restored"], params.get("rating"), params.get("comment"), inc["id"], row["id"]))
        fb = cur.fetchone()

        if params["restored"]:
            cur.execute(
                "UPDATE mu_incident SET service_state='confirmed', confirmed_at=now() "
                "WHERE id=%s RETURNING *", (inc["id"],))
        else:
            # Disputed: the case reopens. closed_at/outcome leave the row but
            # not the record — the audit trail holds the closure that failed.
            cur.execute(
                "UPDATE mu_incident SET service_state='disputed', case_state='in_progress', "
                "  reopen_count = reopen_count + 1, closed_at=NULL, closure_outcome=NULL, "
                "  confirmed_at=NULL WHERE id=%s RETURNING *", (inc["id"],))
        after = cur.fetchone()
        return [Mutation("feedback", fb["id"], None, dict(fb)),
                Mutation("incident", after["id"], dict(inc), dict(after))]


@register_function("escalate_incident")
class EscalateIncident:
    """Move an incident up the ladder to the position holding that tier for the
    responsible department. Escalation targets a ROLE, never a named person."""

    def lock_targets(self, params):
        return [("mu_incident", "incident_number", params["incident_number"])]

    def apply(self, cur, locked, params, invocation_id=None, actor=None):
        inc = locked[("mu_incident", params["incident_number"])]
        if inc is None:
            raise RevalidationError("incident not found")
        _require_open(inc)
        level = params["level"]
        if level <= inc["escalation_level"]:
            # Idempotent per rung: the sweep runs repeatedly and must not stack
            # duplicate escalations on the same incident.
            raise RevalidationError(
                f"incident already escalated to level {inc['escalation_level']}")

        # Prefer the assigned unit's position at this tier, else any unit in the
        # department that delivers the service.
        cur.execute(
            "SELECT rp.id FROM mu_role_position rp "
            "  JOIN mu_org_unit u ON u.id = rp.org_unit_id "
            "  JOIN mu_service s ON s.department_id = u.department_id "
            " WHERE s.id = %s AND rp.escalation_tier = %s "
            " ORDER BY (u.id IS NOT DISTINCT FROM %s) DESC, rp.position_code LIMIT 1",
            (inc["service_id"], level, inc["assigned_unit_id"]))
        target = cur.fetchone()

        number = _number(cur, "mu_escalation_seq", "ESC")
        cur.execute(
            "INSERT INTO mu_escalation (escalation_number, level, trigger_rule, reason, "
            "  escalated_at, incident_id, escalated_to_id) "
            "VALUES (%s,%s,%s,%s,COALESCE(%s::timestamptz, now()),%s,%s) RETURNING *",
            (number, level, params["trigger_rule"], params["reason"], params.get("as_of"),
             inc["id"], target["id"] if target else None))
        esc = cur.fetchone()
        cur.execute("UPDATE mu_incident SET escalation_level=%s WHERE id=%s RETURNING *",
                    (level, inc["id"]))
        after = cur.fetchone()
        return [Mutation("escalation", esc["id"], None, dict(esc)),
                Mutation("incident", after["id"], dict(inc), dict(after))]


# --- evidence & references ---------------------------------------------------

_SUBJECT_TABLES = {
    "complaint":    ("mu_complaint", "complaint_number"),
    "incident":     ("mu_incident", "incident_number"),
    "intervention": ("mu_intervention", "intervention_number"),
}


@register_function("add_evidence")
class AddEvidence:
    def lock_targets(self, params):
        return []

    def apply(self, cur, locked, params, invocation_id=None, actor=None):
        table, col = _SUBJECT_TABLES[params["subject_type"]]
        subject_id = _id_by(cur, table, col, params["subject_number"], params["subject_type"])
        if params["submitted_by"] == "official":
            # An official's evidence must be new: the same file already on record
            # — another case's closure photo, or the resident's own "before" photo
            # — proves nothing about this work. Residents may share a photo
            # (neighbours forward each other's), so the rule is for officials.
            cur.execute(
                "SELECT e.evidence_ref, e.subject_type, e.submitted_by, "
                "  COALESCE(i.incident_number, c.complaint_number, v.intervention_number) AS ref "
                "FROM mu_evidence e "
                "LEFT JOIN mu_incident i ON e.subject_type='incident' AND e.subject_id = i.id::text "
                "LEFT JOIN mu_complaint c ON e.subject_type='complaint' AND e.subject_id = c.id::text "
                "LEFT JOIN mu_intervention v ON e.subject_type='intervention' AND e.subject_id = v.id::text "
                "WHERE e.sha256 = %s LIMIT 1", (params["sha256"],))
            seen = cur.fetchone()
            if seen:
                whose = "a resident's photo" if seen["submitted_by"] == "citizen" else "evidence"
                raise RevalidationError(
                    f"this exact photo is already on record as {whose} on {seen['ref']} "
                    f"({seen['evidence_ref']}); a closure needs a new photo of the completed work")
        number = _number(cur, "mu_evidence_seq", "EVD", with_year=False)
        cur.execute(
            "INSERT INTO mu_evidence (evidence_ref, kind, storage_uri, sha256, subject_type, "
            "  subject_id, submitted_by, captured_at, perceptual_hash, review_flag, added_by) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s::timestamptz,%s,%s,%s) RETURNING *",
            (number, params["kind"], params["storage_uri"], params["sha256"],
             params["subject_type"], str(subject_id), params["submitted_by"],
             params.get("captured_at"), params.get("perceptual_hash"), params.get("review_flag"), actor))
        ev = cur.fetchone()
        return [Mutation("evidence", ev["id"], None, dict(ev))]


@register_function("record_external_reference")
class RecordExternalReference:
    def lock_targets(self, params):
        return []

    def apply(self, cur, locked, params, invocation_id=None, actor=None):
        table, col = _SUBJECT_TABLES[params["subject_type"]]
        subject_id = _id_by(cur, table, col, params["subject_number"], params["subject_type"])
        cur.execute(
            "SELECT 1 FROM mu_external_reference WHERE system=%s AND reference=%s "
            "  AND subject_type=%s AND subject_id=%s",
            (params["system"], params["reference"], params["subject_type"], str(subject_id)))
        if cur.fetchone():
            raise RevalidationError("that reference is already recorded on this case")
        cur.execute(
            "INSERT INTO mu_external_reference (system, reference, subject_type, subject_id, "
            "  recorded_at) VALUES (%s,%s,%s,%s,now()) RETURNING *",
            (params["system"], params["reference"], params["subject_type"], str(subject_id)))
        row = cur.fetchone()
        return [Mutation("external_reference", row["id"], None, dict(row))]


# --- facility visits ---------------------------------------------------------

@register_function("check_in_visit")
class CheckInVisit:
    def lock_targets(self, params):
        return []

    def apply(self, cur, locked, params, invocation_id=None, actor=None):
        facility_id = _id_by(cur, "mu_facility", "facility_code",
                             params["facility_code"], "facility")
        citizen_id = _id_by(cur, "mu_citizen", "citizen_ref",
                            params.get("citizen_ref"), "citizen")
        cur.execute("SELECT 1 FROM mu_service_visit WHERE visit_token=%s", (params["visit_token"],))
        if cur.fetchone():
            raise RevalidationError("visit token already used")
        cur.execute(
            "INSERT INTO mu_service_visit (visit_token, arrived_at, purpose, facility_id, citizen_id) "
            "VALUES (%s,COALESCE(%s::timestamptz, now()),%s,%s,%s) RETURNING *",
            (params["visit_token"], params.get("arrived_at"), params.get("purpose"),
             facility_id, citizen_id))
        v = cur.fetchone()
        return [Mutation("service_visit", v["id"], None, dict(v))]


@register_function("check_out_visit")
class CheckOutVisit:
    def lock_targets(self, params):
        return [("mu_service_visit", "visit_token", params["visit_token"])]

    def apply(self, cur, locked, params, invocation_id=None, actor=None):
        v = locked[("mu_service_visit", params["visit_token"])]
        if v is None:
            raise RevalidationError("visit not found")
        if v["left_at"] is not None:
            raise RevalidationError("visit already checked out")
        cur.execute(
            "UPDATE mu_service_visit SET left_at=COALESCE(%s::timestamptz, now()), outcome=%s, "
            "  rating=%s, counters_open_observed=%s, "
            "  minutes_on_site = GREATEST(0, round(extract(epoch FROM "
            "     COALESCE(%s::timestamptz, now()) - arrived_at) / 60))::int "
            "WHERE id=%s RETURNING *",
            (params.get("left_at"), params["outcome"], params.get("rating"),
             params.get("counters_open_observed"), params.get("left_at"), v["id"]))
        after = cur.fetchone()
        if after["left_at"] < after["arrived_at"]:
            raise ValidationError("check-out precedes check-in")
        return [Mutation("service_visit", after["id"], dict(v), dict(after))]


# --- conduct (restricted) ----------------------------------------------------

@register_function("file_conduct_report")
class FileConductReport:
    """Record an allegation. The platform records and refers; it never
    concludes. Naming an official is possible, never required."""

    def lock_targets(self, params):
        return []

    def apply(self, cur, locked, params, invocation_id=None, actor=None):
        complaint_id = _id_by(cur, "mu_complaint", "complaint_number",
                              params.get("complaint_number"), "complaint")
        facility_id = _id_by(cur, "mu_facility", "facility_code",
                             params.get("facility_code"), "facility")
        official_id = _id_by(cur, "mu_official", "employee_ref",
                             params.get("employee_ref"), "official")
        if facility_id is None and complaint_id is not None:
            cur.execute("SELECT facility_id FROM mu_complaint WHERE id=%s", (complaint_id,))
            facility_id = cur.fetchone()["facility_id"]
        number = _number(cur, "mu_conduct_seq", "CR")
        cur.execute(
            "INSERT INTO mu_conduct_report (report_number, classification, narrative, "
            "  reported_at, state, complaint_id, facility_id, official_id) "
            "VALUES (%s,%s,%s,now(),'received',%s,%s,%s) RETURNING *",
            (number, params["classification"], params["narrative"],
             complaint_id, facility_id, official_id))
        r = cur.fetchone()
        return [Mutation("conduct_report", r["id"], None, dict(r))]


@register_function("refer_conduct_report")
class ReferConductReport:
    def lock_targets(self, params):
        return [("mu_conduct_report", "report_number", params["report_number"])]

    def apply(self, cur, locked, params, invocation_id=None, actor=None):
        r = locked[("mu_conduct_report", params["report_number"])]
        if r is None:
            raise RevalidationError("conduct report not found")
        if r["state"] != "received":
            raise RevalidationError(f"report is already {r['state']}")
        cur.execute(
            "UPDATE mu_conduct_report SET state='referred', referred_to=%s, referral_ref=%s, "
            "  referred_at=now() WHERE id=%s RETURNING *",
            (params["referred_to"], params.get("referral_ref"), r["id"]))
        after = cur.fetchone()
        return [Mutation("conduct_report", after["id"], dict(r), dict(after))]


@register_function("record_conduct_outcome")
class RecordConductOutcome:
    """Record the investigative function's conclusion on a report it was sent.

    The platform records findings; it never makes them. So an outcome needs a
    report that was referred, and the investigators' own case reference, and
    it is recorded once: a changed conclusion is the investigators' to make,
    through their own process, not an edit here."""

    def lock_targets(self, params):
        return [("mu_conduct_report", "report_number", params["report_number"])]

    def apply(self, cur, locked, params, invocation_id=None, actor=None):
        r = locked[("mu_conduct_report", params["report_number"])]
        if r is None:
            raise RevalidationError("conduct report not found")
        if r["state"] != "referred":
            raise RevalidationError(
                "an outcome can only be recorded on a report referred to the investigative function "
                f"(this one is {r['state']})")
        cur.execute(
            "UPDATE mu_conduct_report SET state='closed', outcome=%s, outcome_ref=%s, outcome_summary=%s, "
            "  outcome_recorded_at=now() WHERE id=%s RETURNING *",
            (params["outcome"], params["outcome_ref"], params.get("summary"), r["id"]))
        after = cur.fetchone()
        return [Mutation("conduct_report", after["id"], dict(r), dict(after))]


# --- the index ---------------------------------------------------------------

@register_function("record_index_snapshot")
class RecordIndexSnapshot:
    """Publish one index row. Immutable: the same subject, level, period and
    method can be published once. Correcting a published figure means a new
    method version, so nobody can quietly improve last quarter's score."""

    def lock_targets(self, params):
        return []

    def apply(self, cur, locked, params, invocation_id=None, actor=None):
        key = ":".join((params["level"], params["subject_code"], params["period_start"],
                        params["method_version"]))
        cur.execute("SELECT 1 FROM mu_index_snapshot WHERE snapshot_key=%s", (key,))
        if cur.fetchone():
            raise RevalidationError(f"index snapshot {key} is already published")
        if params["period_end"] <= params["period_start"]:
            raise ValidationError("period_end must be after period_start")
        cur.execute(
            "INSERT INTO mu_index_snapshot (snapshot_key, level, subject_code, period_start, "
            "  period_end, method_version, accessibility, responsiveness, resolution, "
            "  reliability, experience, composite, detail, computed_at) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,now()) RETURNING *",
            (key, params["level"], params["subject_code"], params["period_start"],
             params["period_end"], params["method_version"], params["accessibility"],
             params["responsiveness"], params["resolution"], params["reliability"],
             params["experience"], params["composite"], Json(params["detail"])))
        row = cur.fetchone()
        return [Mutation("index_snapshot", row["id"], None, dict(row))]


# --- the outbox ----------------------------------------------------------------

PHONE_CHANNELS = ("whatsapp", "sms", "ussd", "voice")


@register_function("queue_notification")
class QueueNotification:
    """Write the outbox record. Sending is the dispatcher's job, after commit —
    nothing slow happens under a lock, and a message is never 'sent' that was
    not first recorded. The key is the idempotency key: queueing the same
    message twice is refused, so a retried action cannot double-send."""

    def lock_targets(self, params):
        return []

    def apply(self, cur, locked, params, invocation_id=None, actor=None):
        cur.execute("SELECT 1 FROM mu_notification WHERE notification_key=%s", (params["notification_key"],))
        if cur.fetchone():
            raise RevalidationError(f"notification {params['notification_key']} is already queued")
        incident_id = _id_by(cur, "mu_incident", "incident_number", params.get("incident_number"), "incident")
        citizen = None
        if params.get("citizen_ref"):
            cur.execute("SELECT id, channel, channel_address FROM mu_citizen WHERE citizen_ref=%s",
                        (params["citizen_ref"],))
            citizen = cur.fetchone()
            if citizen is None:
                raise ValidationError(f"unknown citizen {params['citizen_ref']!r}")
        address = params.get("address")
        if not address and citizen and params["channel"] in ("whatsapp", "sms") \
                and citizen["channel"] in PHONE_CHANNELS:
            address = citizen["channel_address"]
        if not address:
            raise ValidationError("a notification needs an address, or a citizen reachable on that channel")
        cur.execute(
            "INSERT INTO mu_notification (notification_key, purpose, channel, template, body, address, "
            "  status, attempts, queued_at, subject_number, incident_id, citizen_id) "
            "VALUES (%s,%s,%s,%s,%s,%s,'queued',0,now(),%s,%s,%s) RETURNING *",
            (params["notification_key"], params["purpose"], params["channel"], params.get("template"),
             params["body"], address, params.get("incident_number"), incident_id,
             citizen["id"] if citizen else None))
        row = cur.fetchone()
        return [Mutation("notification", row["id"], None, dict(row))]


@register_function("record_delivery")
class RecordDelivery:
    """One attempt, reply or expiry. 'answered' closes a question; a message
    already answered or expired is final."""

    def lock_targets(self, params):
        return [("mu_notification", "notification_key", params["notification_key"])]

    def apply(self, cur, locked, params, invocation_id=None, actor=None):
        n = locked[("mu_notification", params["notification_key"])]
        if n is None:
            raise RevalidationError("notification not found")
        if n["status"] in ("answered", "expired"):
            raise RevalidationError(f"notification is already {n['status']}")
        outcome = params["outcome"]
        attempted = outcome in ("sent", "failed")
        cur.execute(
            "UPDATE mu_notification SET status=%s, attempts = attempts + %s, "
            "  sent_at = CASE WHEN %s = 'sent' THEN now() ELSE sent_at END, "
            "  answered_at = CASE WHEN %s = 'answered' THEN now() ELSE answered_at END, "
            "  provider_message_id = COALESCE(%s, provider_message_id), last_error = %s "
            "WHERE id=%s RETURNING *",
            (outcome, 1 if attempted else 0, outcome, outcome, params.get("provider_message_id"),
             params.get("error"), n["id"]))
        after = cur.fetchone()
        return [Mutation("notification", after["id"], dict(n), dict(after))]


@register_function("record_rating")
class RecordRating:
    """A resident's 1-5 rating, asked for after they confirmed or disputed a
    fix. It completes THEIR feedback on THIS incident; it cannot invent one and
    cannot be given twice."""

    def lock_targets(self, params):
        return [("mu_incident", "incident_number", params["incident_number"])]

    def apply(self, cur, locked, params, invocation_id=None, actor=None):
        inc = locked[("mu_incident", params["incident_number"])]
        if inc is None:
            raise RevalidationError("incident not found")
        cur.execute(
            "SELECT fb.* FROM mu_feedback fb JOIN mu_citizen ci ON ci.id = fb.citizen_id "
            "WHERE fb.incident_id=%s AND ci.citizen_ref=%s ORDER BY fb.received_at DESC LIMIT 1 FOR UPDATE",
            (inc["id"], params["citizen_ref"]))
        fb = cur.fetchone()
        if fb is None:
            raise RevalidationError("there is no feedback from this resident on this incident to rate")
        if fb["rating"] is not None:
            raise RevalidationError("this feedback has already been rated")
        cur.execute("UPDATE mu_feedback SET rating=%s WHERE id=%s RETURNING *", (params["rating"], fb["id"]))
        after = cur.fetchone()
        return [Mutation("feedback", after["id"], dict(fb), dict(after))]


@register_function("review_closure_evidence")
class ReviewClosureEvidence:
    """A supervisor's decision on a flagged closure photo.

    Accepted: the closure stands. Rejected: the case reopens (as a resident's
    dispute would), so a closure that a supervisor does not believe cannot keep
    counting as closed. The reviewer may not be the person who added the photo
    — separation of duties, enforced here rather than in a screen."""

    def lock_targets(self, params):
        return [("mu_incident", "incident_number", params["incident_number"]),
                ("mu_evidence", "evidence_ref", params["evidence_ref"])]

    def apply(self, cur, locked, params, invocation_id=None, actor=None):
        inc = locked[("mu_incident", params["incident_number"])]
        ev = locked[("mu_evidence", params["evidence_ref"])]
        if inc is None or ev is None:
            raise RevalidationError("incident or evidence not found")
        if ev["subject_type"] != "incident" or ev["subject_id"] != str(inc["id"]):
            raise RevalidationError("that evidence does not belong to this incident")
        if not ev["review_flag"]:
            raise RevalidationError("that evidence was not flagged for review")
        if ev["review_outcome"]:
            raise RevalidationError(f"already reviewed ({ev['review_outcome']} by {ev['reviewed_by']})")
        if ev["added_by"] and ev["added_by"] == actor:
            raise RevalidationError("a reviewer cannot review a closure photo they added themselves")
        cur.execute(
            "UPDATE mu_evidence SET review_outcome=%s, reviewed_by=%s, reviewed_at=now(), review_note=%s "
            "WHERE id=%s RETURNING *", (params["outcome"], actor, params.get("note"), ev["id"]))
        ev_after = cur.fetchone()
        mutations = [Mutation("evidence", ev_after["id"], dict(ev), dict(ev_after))]
        if params["outcome"] == "rejected" and inc["case_state"] == "closed":
            cur.execute(
                "UPDATE mu_incident SET case_state='in_progress', service_state='unknown', closed_at=NULL, "
                "  closure_outcome=NULL, confirmed_at=NULL, reopen_count = reopen_count + 1 "
                "WHERE id=%s RETURNING *", (inc["id"],))
            after = cur.fetchone()
            mutations.append(Mutation("incident", after["id"], dict(inc), dict(after)))
        return mutations


# --- field spot-checks of unanswered closures ---------------------------------

@register_function("draw_field_check")
class DrawFieldCheck:
    """Put one closure into a month's random field sample. Only a closure the
    City says is fixed and no resident has confirmed or disputed qualifies, and
    a closure is drawn at most once a month. Who draws, and how randomly, is
    the caller's job; this records the draw so it cannot be quietly redone."""

    def lock_targets(self, params):
        return [("mu_incident", "incident_number", params["incident_number"])]

    def apply(self, cur, locked, params, invocation_id=None, actor=None):
        inc = locked[("mu_incident", params["incident_number"])]
        if inc is None:
            raise RevalidationError("incident not found")
        if inc["case_state"] != "closed" or inc["service_state"] != "claimed_restored":
            raise RevalidationError("only a closure the City says is fixed, with no resident answer, can be sampled")
        month = datetime.date.fromisoformat(params["sample_month"])
        if month.day != 1:
            raise ValidationError("sample_month must be the first day of a month")
        cur.execute("SELECT 1 FROM mu_field_check WHERE incident_id=%s AND sample_month=%s",
                    (inc["id"], month))
        if cur.fetchone():
            raise RevalidationError("this closure is already in that month's sample")
        number = _number(cur, "mu_field_check_seq", "FCK")
        cur.execute(
            "INSERT INTO mu_field_check (check_number, sample_month, reason, drawn_at, drawn_by, incident_id) "
            "VALUES (%s,%s,%s,now(),%s,%s) RETURNING *",
            (number, month, params["reason"], actor, inc["id"]))
        row = cur.fetchone()
        return [Mutation("field_check", row["id"], None, dict(row))]


@register_function("record_field_check")
class RecordFieldCheck:
    """What an inspector found on the ground. Not fixed: the case reopens, as a
    resident's dispute would, and its deadline keeps running from the first
    report. Fixed: the closure stands; it is not a resident's confirmation, so
    service_state does not change. Nobody inspects a closure they made, and a
    verdict is recorded once."""

    def lock_targets(self, params):
        return [("mu_field_check", "check_number", params["check_number"])]

    def apply(self, cur, locked, params, invocation_id=None, actor=None):
        fc = locked[("mu_field_check", params["check_number"])]
        if fc is None:
            raise RevalidationError("field check not found")
        if fc["verdict"]:
            raise RevalidationError(f"already recorded ({fc['verdict']} by {fc['checked_by']})")
        cur.execute("SELECT * FROM mu_incident WHERE id=%s FOR UPDATE", (fc["incident_id"],))
        inc = cur.fetchone()
        cur.execute("SELECT 1 FROM audit_log WHERE action_api_name='close_incident' AND actor=%s "
                    "AND params->>'incident_number' = %s LIMIT 1", (actor, inc["incident_number"]))
        if cur.fetchone():
            raise RevalidationError("an inspector cannot check a closure they made themselves")
        cur.execute("UPDATE mu_field_check SET verdict=%s, checked_by=%s, checked_at=now(), note=%s "
                    "WHERE id=%s RETURNING *", (params["verdict"], actor, params.get("note"), fc["id"]))
        after = cur.fetchone()
        mutations = [Mutation("field_check", after["id"], dict(fc), dict(after))]
        if params["verdict"] == "not_fixed" and inc["case_state"] == "closed":
            cur.execute(
                "UPDATE mu_incident SET case_state='in_progress', service_state='unknown', closed_at=NULL, "
                "  closure_outcome=NULL, confirmed_at=NULL, reopen_count = reopen_count + 1 "
                "WHERE id=%s RETURNING *", (inc["id"],))
            inc_after = cur.fetchone()
            mutations.append(Mutation("incident", inc_after["id"], dict(inc), dict(inc_after)))
        return mutations
