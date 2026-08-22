"""Operating theatre booking — the Clinix CIO demo pack extension.

Governed by docs/design/theatre-booking-demo-plan.md. The design bet, stated
once: theatre booking's core hazard is the DOUBLE-BOOKING RACE, and the engine
already owns the mechanism — every booking action locks the THEATRE row
`FOR UPDATE`, so all writes into one theatre serialize, and the overlap check
inside `apply` reads CURRENT state. Two schedulers fighting for one slot get
exactly one booking and one refusal that names the conflict AND offers the
day's free gaps — "the system does not just say no; it says why, and offers
Thursday 08:00".

POPIA posture (the bed-model trick again): scheduling is OPERATIONAL — times,
theatre, status, urgency, readiness flags are unmasked, so a booking clerk and
a utilisation analyst work the whole board without seeing who anyone is.
Identity stays behind the patient link; `procedure_text` and `surgeon` are
masked from app_read. THE BOARD WORKS MASKED.

Deliberately absent, per the plan's §7 and the two feedback rounds: staff
availability (no roster feed = a demo lie), equipment objects (the same
overlap invariant twice — pilot scope), any optimiser, any surgeon ranking.
"""

import datetime
import json

from psycopg.rows import dict_row

from ontology_engine.errors import RevalidationError, ValidationError
from ontology_engine.functions import Mutation, register_function

# Coded vocabularies — a reason is DATA, not a Post-it. Closed sets, like the
# supply-chain closures: an uncoded reason cannot be counted, and counting
# cancellations is half the demo's ROI story.
CANCEL_REASONS = ("patient_unfit", "patient_no_show", "authorisation_declined",
                  "surgeon_unavailable", "theatre_unavailable",
                  "emergency_bump", "admin_error")
DELAY_REASONS = ("surgeon_late", "equipment_missing", "previous_case_overran",
                 "patient_late", "authorisation_pending", "staffing")
AUTH_STATUSES = ("pending", "approved", "not_required")

ACTIVE_STATUSES = ("scheduled", "in_progress")   # what an overlap check sees
DAY_START, DAY_END = datetime.time(6, 0), datetime.time(20, 0)

# (api_name, data_type, required, indexed, pii)
THEATRE_PROPERTIES = [
    ("theatre_code", "text",    True,  True,  False),   # natural key
    ("name",         "text",    False, False, False),
    ("discipline",   "text",    False, True,  False),
    ("status",       "text",    False, True,  False),   # open | cleaning | closed
    ("active",       "boolean", False, False, False),
]

CASE_PROPERTIES = [
    ("case_number",          "text",      True,  True,  False),  # natural key
    # Denormalized beside the FK (the water_ops sample_number precedent) so
    # board lanes and row scoping can key on the code.
    ("theatre_code",         "text",      False, True,  False),
    ("starts_at",            "timestamp", True,  True,  False),
    ("ends_at",              "timestamp", True,  False, False),
    ("status",               "text",      False, True,  False),
    ("urgency",              "text",      False, True,  False),  # elective | emergency
    ("procedure_text",       "text",      False, False, True),   # special personal
    ("surgeon",              "text",      False, False, True),   # staff-personal
    ("cancellation_reason",  "text",      False, True,  False),  # coded => operational
    ("delay_reason",         "text",      False, True,  False),  # coded => operational
    ("authorisation_status", "text",      False, True,  False),
    ("consent_ok",           "boolean",   False, False, False),
    ("bloods_ok",            "boolean",   False, False, False),
    ("preop_ok",             "boolean",   False, False, False),
    ("actual_starts_at",     "timestamp", False, False, False),
    ("actual_ends_at",       "timestamp", False, False, False),
    # planned-vs-actual as a chartable number: aggregates sum and count, and
    # a sum of minutes by theatre is an honest overrun picture
    ("overrun_minutes",      "numeric",   False, False, False),
]

_BOOK_PARAMS = {
    "type": "object",
    "properties": {
        "case_number":          {"type": "string"},
        "theatre_code":         {"type": "string"},
        "patient_id":           {"type": "string"},
        "starts_at":            {"type": "string"},
        "ends_at":              {"type": "string"},
        "procedure_text":       {"type": "string"},
        "surgeon":              {"type": "string"},
        "authorisation_status": {"type": "string", "enum": list(AUTH_STATUSES)},
        "consent_ok":           {"type": "boolean"},
        "bloods_ok":            {"type": "boolean"},
        "preop_ok":             {"type": "boolean"},
    },
    "required": ["case_number", "theatre_code", "patient_id",
                 "starts_at", "ends_at"],
    "additionalProperties": False,
}

_RESCHEDULE_PARAMS = {
    "type": "object",
    "properties": {
        "case_number":  {"type": "string"},
        "starts_at":    {"type": "string"},
        "ends_at":      {"type": "string"},
        "theatre_code": {"type": "string"},
        "delay_reason": {"type": "string", "enum": list(DELAY_REASONS)},
    },
    "required": ["case_number", "starts_at", "ends_at", "delay_reason"],
    "additionalProperties": False,
}

_CANCEL_PARAMS = {
    "type": "object",
    "properties": {
        "case_number": {"type": "string"},
        "reason":      {"type": "string", "enum": list(CANCEL_REASONS)},
    },
    "required": ["case_number", "reason"],
    "additionalProperties": False,
}

_THEATRE_STATUS_PARAMS = {
    "type": "object",
    "properties": {"theatre_code": {"type": "string"}},
    "required": ["theatre_code"],
    "additionalProperties": False,
}


# ── time helpers ─────────────────────────────────────────────────────────────
def _ts(value, field):
    """Parse to an AWARE datetime — the generated columns are timestamptz,
    and mixing naive params with aware rows is a TypeError at the worst
    moment. A naive input is taken as deployment-local time (astimezone on a
    naive datetime attaches the local zone)."""
    try:
        parsed = datetime.datetime.fromisoformat(str(value))
    except ValueError as e:
        raise ValidationError(f"{field}: {value!r} is not an ISO timestamp") from e
    return parsed.astimezone() if parsed.tzinfo is None else parsed


def _window(params):
    start, end = _ts(params["starts_at"], "starts_at"), _ts(params["ends_at"], "ends_at")
    if end <= start:
        raise ValidationError("ends_at must be after starts_at")
    if end - start > datetime.timedelta(hours=24):
        raise ValidationError("a case longer than 24 hours is a data error")
    return start, end


def _locked_theatre(locked, code):
    """The before-image of the theatre row the engine locked for us — the
    serialization point every booking write passes through."""
    row = locked.get(("theatre", code))
    if row is None:
        raise RevalidationError(f"no theatre {code!r}")
    if not row.get("active", True):
        raise RevalidationError(f"theatre {code!r} is not active")
    if (row.get("status") or "open") != "open":
        raise RevalidationError(
            f"theatre {code!r} is {row.get('status')} — not open for booking")
    return row


def _overlaps(cur, theatre_id, start, end, exclude_case=None):
    """Active cases intersecting [start, end) — end-exclusive, so back-to-back
    08:00–10:00 and 10:00–12:00 coexist."""
    cur.execute(
        """SELECT case_number, starts_at, ends_at, status, urgency
             FROM theatre_case
            WHERE theatre_id = %s AND status = ANY(%s)
              AND starts_at < %s AND ends_at > %s
              AND (%s::text IS NULL OR case_number <> %s)
            ORDER BY starts_at""",
        (theatre_id, list(ACTIVE_STATUSES), end, start, exclude_case, exclude_case))
    return cur.fetchall()


def _free_gaps(cur, theatre_id, day, duration, limit=2):
    """The refusal's better half: up to `limit` gaps on `day` that fit
    `duration`, so 'no' arrives with 'but 12:30 is free'."""
    lo = datetime.datetime.combine(day, DAY_START).astimezone()
    hi = datetime.datetime.combine(day, DAY_END).astimezone()
    cur.execute(
        """SELECT starts_at, ends_at FROM theatre_case
            WHERE theatre_id = %s AND status = ANY(%s)
              AND ends_at > %s AND starts_at < %s
            ORDER BY starts_at""",
        (theatre_id, list(ACTIVE_STATUSES), lo, hi))
    gaps, cursor = [], lo
    for row in cur.fetchall():
        if row["starts_at"] - cursor >= duration:
            gaps.append((cursor, row["starts_at"]))
        cursor = max(cursor, row["ends_at"])
    if hi - cursor >= duration:
        gaps.append((cursor, hi))
    return gaps[:limit]


def _refuse_overlap(cur, theatre_id, code, start, end, clashes):
    # Every time in the message renders DEPLOYMENT-LOCAL: rows come back in
    # the session zone (UTC), and a refusal quoting "11:45" for a 13:45 case
    # is worse than no message at all.
    local = lambda dt: dt.astimezone()  # noqa: E731
    named = ", ".join(
        f"{c['case_number']} ({local(c['starts_at']):%H:%M}–{local(c['ends_at']):%H:%M}, "
        f"{c['status']})"
        for c in clashes)
    gaps = _free_gaps(cur, theatre_id, start.date(), end - start)
    alternatives = ("; free that day: "
                    + ", ".join(f"{local(a):%H:%M}–{local(b):%H:%M}" for a, b in gaps)
                    ) if gaps else "; no gap that day fits this duration"
    raise RevalidationError(
        f"theatre {code!r} is taken {local(start):%Y-%m-%d %H:%M}–{local(end):%H:%M} "
        f"by {named}{alternatives}")


def _case_columns(params, theatre, start, end, urgency):
    return {
        "case_number": params["case_number"],
        "theatre_id": theatre["id"],
        "theatre_code": theatre["theatre_code"],
        "patient_id": params["patient_id"],
        "starts_at": start, "ends_at": end,
        "status": "scheduled", "urgency": urgency,
        "procedure_text": params.get("procedure_text"),
        "surgeon": params.get("surgeon"),
        "authorisation_status": params.get("authorisation_status", "pending"),
        "consent_ok": params.get("consent_ok", False),
        "bloods_ok": params.get("bloods_ok", False),
        "preop_ok": params.get("preop_ok", False),
    }


def _insert_case(cur, columns):
    cols = list(columns)
    cur.execute(
        f"INSERT INTO theatre_case ({', '.join(cols)}) "
        f"VALUES ({', '.join(['%s'] * len(cols))}) RETURNING *",
        [columns[c] for c in cols])
    return cur.fetchone()


# ── the actions ──────────────────────────────────────────────────────────────
@register_function("book_case")
class BookCase:
    """Elective booking. The theatre row is the lock; the overlap check runs
    against CURRENT state under it — the race's loser gets the named refusal
    with alternatives, never a second booking."""

    urgency = "elective"

    def lock_targets(self, params):
        return [("theatre", "theatre_code", params["theatre_code"])]

    def apply(self, cur, locked, params, invocation_id=None, actor=None):
        start, end = _window(params)
        theatre = _locked_theatre(locked, params["theatre_code"])
        if self.urgency == "elective" and start < datetime.datetime.now().astimezone():
            raise RevalidationError("an elective booking cannot start in the past")
        clashes = _overlaps(cur, theatre["id"], start, end)
        if clashes:
            _refuse_overlap(cur, theatre["id"], theatre["theatre_code"],
                            start, end, clashes)
        row = _insert_case(cur, _case_columns(params, theatre, start, end,
                                              self.urgency))
        return [Mutation("theatre_case", row["case_number"],
                         before=None, after=dict(row))]


@register_function("emergency_book")
class EmergencyBook(BookCase):
    """An emergency that DISPLACES electives — which is why this action is
    gated: the displacement is a human (theatre matron) decision, made through
    the proposal store, revalidated at approval time. Overlapping SCHEDULED
    electives are cancelled (reason 'emergency_bump') in the SAME invocation
    as the new booking — one id ties the bump to what bumped it. A case
    already in progress, or another emergency, is never displaced."""

    urgency = "emergency"

    def apply(self, cur, locked, params, invocation_id=None, actor=None):
        start, end = _window(params)
        theatre = _locked_theatre(locked, params["theatre_code"])
        clashes = _overlaps(cur, theatre["id"], start, end)
        undisplaceable = [c for c in clashes
                          if c["status"] != "scheduled" or c["urgency"] == "emergency"]
        if undisplaceable:
            _refuse_overlap(cur, theatre["id"], theatre["theatre_code"],
                            start, end, undisplaceable)

        mutations = []
        for victim in clashes:
            cur.execute(
                """UPDATE theatre_case
                      SET status = 'cancelled', cancellation_reason = 'emergency_bump'
                    WHERE case_number = %s RETURNING *""",
                (victim["case_number"],))
            after = cur.fetchone()
            mutations.append(Mutation("theatre_case", victim["case_number"],
                                      before=dict(victim), after=dict(after)))
        row = _insert_case(cur, _case_columns(params, theatre, start, end,
                                              self.urgency))
        mutations.append(Mutation("theatre_case", row["case_number"],
                                  before=None, after=dict(row)))
        return mutations


@register_function("reschedule_case")
class RescheduleCase:
    """Move a scheduled case — the safe what-if: try any slot, and the engine
    refuses what breaks, with the same named-conflict-plus-alternatives
    refusal as booking. Locks the case AND both theatres involved (the engine
    sorts lock order), revalidates at the NEW time against current state."""

    def lock_targets(self, params):
        targets = [("theatre_case", "case_number", params["case_number"])]
        if params.get("theatre_code"):
            targets.append(("theatre", "theatre_code", params["theatre_code"]))
        return targets

    def apply(self, cur, locked, params, invocation_id=None, actor=None):
        start, end = _window(params)
        case = locked.get(("theatre_case", params["case_number"]))
        if case is None:
            raise RevalidationError(f"no case {params['case_number']!r}")
        if case["status"] != "scheduled":
            raise RevalidationError(
                f"case {params['case_number']!r} is {case['status']} — only a "
                "scheduled case can be rescheduled")

        if params.get("theatre_code"):
            theatre = _locked_theatre(locked, params["theatre_code"])
        else:
            cur.execute("SELECT * FROM theatre WHERE id = %s", (case["theatre_id"],))
            theatre = cur.fetchone()

        clashes = _overlaps(cur, theatre["id"], start, end,
                            exclude_case=params["case_number"])
        if clashes:
            _refuse_overlap(cur, theatre["id"], theatre["theatre_code"],
                            start, end, clashes)
        cur.execute(
            """UPDATE theatre_case
                  SET starts_at = %s, ends_at = %s, theatre_id = %s,
                      theatre_code = %s, delay_reason = %s
                WHERE case_number = %s RETURNING *""",
            (start, end, theatre["id"], theatre["theatre_code"],
             params["delay_reason"], params["case_number"]))
        return [Mutation("theatre_case", params["case_number"],
                         before=dict(case), after=dict(cur.fetchone()))]


@register_function("cancel_case")
class CancelCase:
    """Cancel with a CODED reason — a cancellation is data, not a lost
    Post-it. Locks the case row so a concurrent transition serializes; frees
    the slot atomically (the overlap check only sees active statuses)."""

    def lock_targets(self, params):
        return [("theatre_case", "case_number", params["case_number"])]

    def apply(self, cur, locked, params, invocation_id=None, actor=None):
        case = locked.get(("theatre_case", params["case_number"]))
        if case is None:
            raise RevalidationError(f"no case {params['case_number']!r}")
        if case["status"] != "scheduled":
            raise RevalidationError(
                f"case {params['case_number']!r} is {case['status']} — only a "
                "scheduled case can be cancelled")
        cur.execute(
            """UPDATE theatre_case
                  SET status = 'cancelled', cancellation_reason = %s
                WHERE case_number = %s RETURNING *""",
            (params["reason"], params["case_number"]))
        return [Mutation("theatre_case", params["case_number"],
                         before=dict(case), after=dict(cur.fetchone()))]


class _TheatreStatus:
    frm = to = None

    def lock_targets(self, params):
        return [("theatre", "theatre_code", params["theatre_code"])]

    def apply(self, cur, locked, params, invocation_id=None, actor=None):
        theatre = locked.get(("theatre", params["theatre_code"]))
        if theatre is None:
            raise RevalidationError(f"no theatre {params['theatre_code']!r}")
        current = theatre.get("status") or "open"
        if current != self.frm:
            raise RevalidationError(
                f"theatre {params['theatre_code']!r} is {current}, not {self.frm}")
        cur.execute("UPDATE theatre SET status = %s WHERE theatre_code = %s "
                    "RETURNING *", (self.to, params["theatre_code"]))
        return [Mutation("theatre", params["theatre_code"],
                         before=dict(theatre), after=dict(cur.fetchone()))]


@register_function("lock_for_cleaning")
class LockForCleaning(_TheatreStatus):
    """open -> cleaning. The physical room and its twin change state together;
    booking revalidation refuses a theatre that is not open."""
    frm, to = "open", "cleaning"


@register_function("reopen_theatre")
class ReopenTheatre(_TheatreStatus):
    """cleaning -> open."""
    frm, to = "cleaning", "open"


# ── declarations (called from pack.load) ─────────────────────────────────────
def declare(cur, upsert_object_type, upsert_property, patient_id):
    theatre_id = upsert_object_type(cur, "theatre", "theatre")
    for p in THEATRE_PROPERTIES:
        upsert_property(cur, theatre_id, *p)
    case_id = upsert_object_type(cur, "theatre_case", "theatre_case")
    for p in CASE_PROPERTIES:
        upsert_property(cur, case_id, *p)

    for api_name, from_id, to_id, fk in (
        ("theatre_cases",         theatre_id, case_id, "theatre_id"),
        ("patient_theatre_cases", patient_id, case_id, "patient_id"),
    ):
        cur.execute("DELETE FROM link_type WHERE api_name = %s", (api_name,))
        cur.execute(
            "INSERT INTO link_type (api_name, from_type, to_type, cardinality, "
            "join_mechanism, fk_property) VALUES (%s,%s,%s,'one_to_many','fk_column',%s)",
            (api_name, from_id, to_id, fk))

    actions = [
        ("book_case", _BOOK_PARAMS, "book_case", False, None,
         ["procedure_text", "surgeon"],
         "Book an elective theatre case (refused with alternatives on conflict)"),
        ("emergency_book", _BOOK_PARAMS, "emergency_book", True, "theatre_matron",
         ["procedure_text", "surgeon"],
         "Emergency booking that displaces electives — matron approval required"),
        ("reschedule_case", _RESCHEDULE_PARAMS, "reschedule_case", False, None, [],
         "Move a scheduled case (coded delay reason; revalidated at the new time)"),
        ("cancel_case", _CANCEL_PARAMS, "cancel_case", False, None, [],
         "Cancel a scheduled case with a coded reason"),
        ("lock_for_cleaning", _THEATRE_STATUS_PARAMS, "lock_for_cleaning",
         False, None, [], "Take a theatre out of booking for cleaning"),
        ("reopen_theatre", _THEATRE_STATUS_PARAMS, "reopen_theatre",
         False, None, [], "Return a cleaned theatre to booking"),
    ]
    for api, schema, ref, gated, approver, pii, side_effect in actions:
        cur.execute(
            "INSERT INTO action_type (api_name, params_schema, function_ref, "
            "requires_approval, approver_role, pii_params, side_effect) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s) "
            "ON CONFLICT (api_name) DO UPDATE SET params_schema=EXCLUDED.params_schema, "
            "function_ref=EXCLUDED.function_ref, requires_approval=EXCLUDED.requires_approval, "
            "approver_role=EXCLUDED.approver_role, pii_params=EXCLUDED.pii_params, "
            "side_effect=EXCLUDED.side_effect",
            (api, json.dumps(schema), ref, gated, approver, json.dumps(pii),
             side_effect))

    # The pack ships its screens — the twin, the at-risk queue, the schedule,
    # the analytics. All operational columns: THE BOARD WORKS MASKED.
    from ontology_engine.views import declare_view
    declare_view(
        cur.connection, "theatre_board", "Theatre board", "board",
        pack_id="healthcare",
        description="Today's twin of the theatres — laned by room, masked-safe.",
        panels=[{
            "object_type": "theatre_case", "group_by": "theatre_code",
            "time_column": "starts_at", "end_column": "ends_at",
            "sort_by": "starts_at", "sort_desc": False,
            "columns": ["case_number", ("starts_at", "start"), ("ends_at", "end"),
                        "status", "urgency", "authorisation_status"],
            "filters": {"urgency": None},
            "actions": [("book_case", "Book"), ("reschedule_case", "Move"),
                        ("cancel_case", "Cancel"), ("emergency_book", "Emergency")],
        }])
    declare_view(
        cur.connection, "at_risk_cases", "At-risk cases", "queue",
        pack_id="healthcare",
        description="Scheduled cases whose authorisation is still pending.",
        panels=[{
            "object_type": "theatre_case",
            "sort_by": "starts_at", "sort_desc": False,
            "columns": ["case_number", "theatre_code", ("starts_at", "start"),
                        "authorisation_status", "consent_ok", "bloods_ok", "preop_ok"],
            "filters": {"authorisation_status": "pending", "status": "scheduled"},
        }])
    declare_view(
        cur.connection, "theatre_schedule", "Theatre schedule", "timeline",
        pack_id="healthcare",
        description="Every case as booked, newest context first.",
        panels=[{
            "object_type": "theatre_case", "time_column": "starts_at",
            "columns": ["case_number", "theatre_code", ("starts_at", "start"),
                        ("ends_at", "end"), "status", "urgency", "delay_reason"],
            "filters": {"theatre_code": None, "status": None},
        }])
    declare_view(
        cur.connection, "theatre_analytics", "Theatre analytics", "queue",
        pack_id="healthcare",
        description="Utilisation by theatre and volume per day — never by surgeon.",
        panels=[
            {"object_type": "theatre_case", "title": "Cases by theatre",
             "chart": {"kind": "bar", "dimension": "theatre_code", "agg": "count"}},
            {"object_type": "theatre_case", "title": "Cases per day",
             "chart": {"kind": "line", "dimension": "starts_at",
                       "agg": "count", "bucket": "day"}},
            {"object_type": "theatre_case", "title": "Cancellations by reason",
             "filters": {"status": "cancelled"},
             "chart": {"kind": "bar", "dimension": "cancellation_reason",
                       "agg": "count"}},
            {"object_type": "theatre_case", "title": "Overrun minutes by theatre",
             "filters": {"status": "completed"},
             "chart": {"kind": "bar", "dimension": "theatre_code",
                       "agg": "sum", "value": "overrun_minutes"}},
        ])
