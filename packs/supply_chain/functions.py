"""Supply-chain domain functions — the alert queue's write path.

Every one of these runs through the engine's gate: locked, re-validated against
current state, mutated, and audited in the same transaction. Nothing here does
external I/O — the e-mail that carries an instruction is sent by the caller after
the transaction commits, because a mail server's latency has no business being
held under a row lock.
"""

import datetime

from psycopg.rows import tuple_row
from psycopg.types.json import Json

from ontology_engine.errors import RevalidationError
from ontology_engine.functions import Mutation, register_function

from .pack import ALERT_STATES  # noqa: F401  (documents the state vocabulary)


def _row(cur, table, key_col, key):
    cur.execute(f"SELECT * FROM {table} WHERE {key_col} = %s", (key,))
    return cur.fetchone()


def _next_number(cur, sequence, prefix):
    cur.execute("SELECT nextval(%s) AS n", (sequence,))
    return f"{prefix}-{cur.fetchone()['n']:06d}"


@register_function("raise_alert")
class RaiseAlert:
    """Create an alert. Nothing to lock — a create has no before-image."""

    def lock_targets(self, params):
        return []

    def apply(self, cur, locked, params, invocation_id=None, actor=None):
        # The Tier 1 invariant, enforced where it cannot be routed around. The
        # params schema already demands a non-empty string; this catches the
        # whitespace-only case, which is the shape it actually arrives in when a
        # caller is filling a required field to get past validation.
        if not (params.get("recommendation") or "").strip():
            raise RevalidationError(
                "an alert may not be raised without a concrete recommendation — "
                "an alert with no action path is a design defect, not a feature")

        # A detection sweep is re-runnable by design — the same at-risk position
        # is still at risk tomorrow. Without this guard a weekly sweep would
        # raise the same alert every run, and a queue that repeats itself is a
        # queue people stop reading. Enforced HERE rather than only in the
        # detector, because the detector is not the only caller.
        target_id = params.get("raised_on_id")
        if target_id:
            cur.execute(
                "SELECT alert_number FROM sc_alert WHERE alert_class = %s "
                "  AND raised_on_id = %s AND state <> 'resolved' LIMIT 1",
                (params["alert_class"], target_id))
            existing = cur.fetchone()
            if existing:
                raise RevalidationError(
                    f"{params['alert_class']} is already open on that object as "
                    f"{existing['alert_number']} — one live alert per condition")

        number = _next_number(cur, "alert_number_seq", "ALT")
        cur.execute(
            "INSERT INTO sc_alert (alert_number, alert_class, severity, state, "
            "  raised_on_type, raised_on_id, raised_at, summary, recommendation, "
            "  value_at_risk, context) "
            "VALUES (%s,%s,%s,'open',%s,%s,now(),%s,%s,%s,%s) RETURNING *",
            (number, params["alert_class"], params.get("severity", "medium"),
             params.get("raised_on_type"), params.get("raised_on_id"),
             params["summary"], params["recommendation"].strip(),
             params.get("value_at_risk"), Json(params.get("context") or {})))
        after = cur.fetchone()
        return [Mutation("alert", after["id"], None, dict(after))]


@register_function("acknowledge_alert")
class AcknowledgeAlert:
    def lock_targets(self, params):
        return [("sc_alert", "alert_number", params["alert_number"])]

    def apply(self, cur, locked, params, invocation_id=None, actor=None):
        before = locked[("sc_alert", params["alert_number"])]
        if before is None:
            raise RevalidationError(f"no alert {params['alert_number']!r}")
        if before["state"] != "open":
            # Not an error in the abstract, but it IS a re-validation failure:
            # the world moved between reading the queue and acting on it.
            raise RevalidationError(
                f"alert {params['alert_number']} is {before['state']}, not open")

        # The authenticated caller, never a name from params. A caller-supplied
        # name lets the alert claim one person while audit_log records another,
        # and then the two disagree with no way to tell which is true.
        cur.execute(
            "UPDATE sc_alert SET state='acknowledged', acknowledged_at=now(), "
            "acknowledged_by=%s WHERE id=%s RETURNING *",
            (actor, before["id"]))
        return [Mutation("alert", before["id"], dict(before), dict(cur.fetchone()))]


@register_function("issue_instruction")
class IssueInstruction:
    """Issue an instruction against an alert.

    The row this creates IS the outbox record for a human executor: it carries
    the invocation_id of this very action, so when a dispatcher is added later it
    inherits the identity rather than introducing a second one, and the audit
    trail already joins to it.
    """

    def lock_targets(self, params):
        # Lock the alert, not the instruction: the instruction does not exist
        # yet, and the alert is the row whose state we are reasoning about.
        return [("sc_alert", "alert_number", params["alert_number"])]

    def apply(self, cur, locked, params, invocation_id=None, actor=None):
        alert = locked[("sc_alert", params["alert_number"])]
        if alert is None:
            raise RevalidationError(f"no alert {params['alert_number']!r}")
        if alert["state"] == "resolved":
            raise RevalidationError(
                f"alert {params['alert_number']} is already resolved — "
                "issuing against it would produce work nobody needs")

        number = _next_number(cur, "instruction_number_seq", "INS")
        sla_hours = params.get("sla_hours", 48)
        ttl_hours = params.get("link_ttl_hours", 168)   # a week, so a weekend cannot expire it

        cur.execute(
            "INSERT INTO sc_instruction (instruction_number, invocation_id, action_api_name, "
            "  owner, owner_email, body, issued_at, sla_due_at, state, alert_id, "
            "  link_expires_at) "
            "VALUES (%s,%s,%s,%s,%s,%s, now(), now() + make_interval(hours => %s), "
            "        'issued', %s, now() + make_interval(hours => %s)) RETURNING *",
            (number, invocation_id, params.get("action_api_name"), params["owner"],
             params.get("owner_email"), params["body"], sla_hours, alert["id"],
             ttl_hours))
        after = cur.fetchone()
        return [Mutation("instruction", after["id"], None, dict(after))]


@register_function("close_instruction")
class CloseInstruction:
    """Close an instruction with its three-state outcome.

    This is the CONFIRMED transition of the cross-boundary state machine, with a
    human standing where the dispatcher will later stand. Exactly-once matters
    here for the same reason it matters there: a double-submitted closure form
    must not produce two closures and corrupt the adherence metric.
    """

    def lock_targets(self, params):
        return [("sc_instruction", "instruction_number", params["instruction_number"])]

    def apply(self, cur, locked, params, invocation_id=None, actor=None):
        before = locked[("sc_instruction", params["instruction_number"])]
        if before is None:
            raise RevalidationError(f"no instruction {params['instruction_number']!r}")
        if before["state"] != "issued":
            # The guard that makes a re-posted closure form harmless. The row is
            # held FOR UPDATE, so a concurrent second submission blocks here and
            # then loses on the re-read — it cannot interleave.
            raise RevalidationError(
                f"instruction {params['instruction_number']} is already closed "
                f"({before['outcome']}) — closures are recorded once")

        cur.execute(
            "UPDATE sc_instruction SET state='closed', outcome=%s, reason_code=%s, "
            "  variance_note=%s, closed_at=now(), closed_by=%s, link_used_at=now() "
            "WHERE id=%s RETURNING *",
            (params["outcome"], params.get("reason_code"),
             params.get("variance_note"), params["closed_by"], before["id"]))
        after = cur.fetchone()
        mutations = [Mutation("instruction", before["id"], dict(before), dict(after))]

        # An alert whose every instruction is closed is resolved. Done here, in
        # the same transaction, so the queue can never show an alert still open
        # with nothing outstanding against it.
        cur.execute(
            "SELECT count(*) AS open FROM sc_instruction "
            " WHERE alert_id = %s AND state <> 'closed'", (before["alert_id"],))
        if cur.fetchone()["open"] == 0 and before["alert_id"] is not None:
            cur.execute("SELECT * FROM sc_alert WHERE id = %s FOR UPDATE",
                        (before["alert_id"],))
            alert_before = cur.fetchone()
            if alert_before and alert_before["state"] != "resolved":
                cur.execute(
                    "UPDATE sc_alert SET state='resolved', resolved_at=now() "
                    "WHERE id=%s RETURNING *", (before["alert_id"],))
                mutations.append(Mutation("alert", before["alert_id"],
                                          dict(alert_before), dict(cur.fetchone())))
        return mutations


def instruction_metrics(conn, *, since=None):
    """The pilot's measurement base, computed from the instruction log alone.

    Adherence, time-to-resolution and value actioned all come out of the same
    table with no hand assembly — which is the point. A measured pilot whose
    numbers need a spreadsheet to reconstruct is not measured, it is asserted.

    Row factory is pinned rather than inherited: callers hand in whatever
    connection they have, and these queries read by position.
    """
    cur = conn.cursor(row_factory=tuple_row)
    where = "WHERE issued_at >= %s" if since else ""
    args = (since,) if since else ()

    cur.execute(
        f"""SELECT count(*) FILTER (WHERE state = 'closed')                      AS closed,
                   count(*)                                                      AS issued,
                   count(*) FILTER (WHERE outcome = 'executed_as_instructed')    AS as_instructed,
                   count(*) FILTER (WHERE outcome = 'executed_with_variance')    AS with_variance,
                   count(*) FILTER (WHERE outcome = 'not_executed')              AS not_executed,
                   avg(extract(epoch FROM (closed_at - issued_at)) / 3600.0)
                       FILTER (WHERE state = 'closed')                           AS avg_hours,
                   count(*) FILTER (WHERE state = 'closed' AND closed_at > sla_due_at) AS breached
              FROM sc_instruction {where}""", args)
    closed, issued, as_instructed, with_variance, not_executed, avg_hours, breached = \
        cur.fetchone()

    cur.execute(
        f"""SELECT reason_code, outcome, count(*) FROM sc_instruction
             {where + (' AND ' if where else 'WHERE ')} reason_code IS NOT NULL
            GROUP BY reason_code, outcome ORDER BY count(*) DESC""", args)
    reasons = [{"reason_code": r, "outcome": o, "count": c} for r, o, c in cur.fetchall()]

    return {
        "issued": issued,
        "closed": closed,
        "outstanding": issued - closed,
        # Adherence is measured over CLOSED instructions. Dividing by issued would
        # let an unclosed backlog masquerade as non-adherence, which is a different
        # failure with a different owner — and Tier 2 turns on telling them apart.
        "adherence": (as_instructed / closed) if closed else None,
        "as_instructed": as_instructed,
        "with_variance": with_variance,
        "not_executed": not_executed,
        "avg_hours_to_close": float(avg_hours) if avg_hours is not None else None,
        "sla_breached": breached,
        "variance_reasons": reasons,
    }


def value_actioned(conn) -> float:
    """Expiry-risk value actioned — rand value of alerts whose instructions were
    actually carried out. Counts an alert once, however many instructions it
    spawned, and only where at least one closure reports execution."""
    cur = conn.cursor(row_factory=tuple_row)
    cur.execute(
        """SELECT coalesce(sum(a.value_at_risk), 0) FROM sc_alert a
            WHERE a.alert_class = 'expiry_risk'
              AND EXISTS (SELECT 1 FROM sc_instruction i
                           WHERE i.alert_id = a.id
                             AND i.outcome IN ('executed_as_instructed',
                                               'executed_with_variance'))""")
    return float(cur.fetchone()[0])


__all__ = ["instruction_metrics", "value_actioned", "datetime"]
