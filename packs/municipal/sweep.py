"""The escalation sweep — deterministic rules, run on a schedule.

AI interprets complaints; it never decides who is accountable or when. The
ladder is plain rules over the SLA due times the incident already carries:

    level 1  ack_overdue      not acknowledged by ack_due_at      → supervisor
    level 2  action_overdue   no action (still assigned/acknowledged/
                              unassigned) by action_due_at        → operational manager
    level 3  resolve_overdue  not closed by resolve_due_at        → director

An incident jumps straight to the highest rung it qualifies for, and each rung
fires once (escalate_incident refuses a level already reached), so the sweep is
safely re-runnable. Every escalation is an audited action like any other.
"""

from ontology_engine import engine
from ontology_engine.errors import RevalidationError

RULES = (
    # (level, rule, predicate over the incident at as_of)
    (3, "resolve_overdue",
     "case_state <> 'closed' AND resolve_due_at < %(as_of)s"),
    (2, "action_overdue",
     "case_state IN ('registered','assigned','acknowledged') AND action_due_at < %(as_of)s"),
    (1, "ack_overdue",
     "acknowledged_at IS NULL AND case_state <> 'closed' AND ack_due_at < %(as_of)s"),
)


def due_escalations(conn, as_of):
    """[(incident_number, level, rule)] — the highest rung each open incident
    has reached and not yet been escalated to."""
    out = {}
    for level, rule, predicate in RULES:
        rows = conn.execute(
            f"SELECT incident_number FROM mu_incident "
            f" WHERE {predicate} AND escalation_level < %(level)s",
            {"as_of": as_of, "level": level}).fetchall()
        for r in rows:
            out.setdefault(r["incident_number"], (level, rule))   # highest first
    return sorted((num, lvl, rule) for num, (lvl, rule) in out.items())


def run(conn, actor="system.escalation", *, as_of):
    """Escalate everything due. Returns (escalated, skipped) — a skip means the
    world moved between reading and locking (another sweep, or someone acted)."""
    escalated, skipped = [], []
    for number, level, rule in due_escalations(conn, as_of):
        try:
            engine.execute(conn, "escalate_incident", {
                "incident_number": number, "level": level, "trigger_rule": rule,
                "reason": f"{rule.replace('_', ' ')} as of {as_of:%Y-%m-%d %H:%M}",
                "as_of": as_of.isoformat(),
            }, actor)
            escalated.append((number, level, rule))
        except RevalidationError as e:
            skipped.append((number, str(e)))
    return escalated, skipped
