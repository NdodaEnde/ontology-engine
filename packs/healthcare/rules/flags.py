"""Case-finding rules in the engine (step 4c; ADR-004, migration path step 2).

evaluate_changed() finds the patients whose records changed since its last
run (object_history, step 4b), builds their facts (loader.py), runs the
vendored rules (case_finding.py), and records the outcome through ONE governed
action, record_case_findings, so every flag raised, changed or resolved has an
audit row with the rules as its actor:

  * a finding with no open flag for that rule raises one;
  * a finding whose open flag says something different updates it;
  * an open flag whose rule no longer fires is resolved.

SHADOW MODE. SurgiScan keeps raising its own flags (clinical_flags table)
until these match them patient by patient; only then does its UI read flags
from the engine (ADR-004). Nothing here notifies anyone.
"""

import datetime as dt
import json

from psycopg.rows import dict_row
from psycopg.types.json import Json

from ontology_engine import engine
from ontology_engine.errors import RevalidationError
from ontology_engine.functions import Mutation, register_function

from . import case_finding as cf
from .loader import load_facts, rule_now

ACTION = "record_case_findings"
ACTOR = "rules:case_finding"
CURSOR = "case_finding"
WATCHED = ("patient", "observation", "condition", "medication")
FIELDS = ("rule_version", "strength", "title", "summary", "recommended_action",
          "evidence", "latest_evidence_at")

PARAMS_SCHEMA = {
    "type": "object",
    "required": ["patient_id", "findings", "evaluated_at"],
    "properties": {
        "patient_id": {"type": "string"},
        "evaluated_at": {"type": "string"},
        "findings": {"type": "array", "items": {
            "type": "object",
            "required": ["rule_id", "rule_version", "strength", "title", "summary",
                         "recommended_action", "evidence", "latest_evidence_at"],
        }},
    },
    "additionalProperties": False,
}


def declare_action(cur):
    cur.execute(
        "INSERT INTO action_type (api_name, applies_to_type, params_schema, function_ref, "
        "requires_approval, approver_role, pii_params, side_effect) "
        "VALUES (%s, NULL, %s, %s, false, NULL, %s, "
        "'Record what the case-finding rules found for one patient') "
        "ON CONFLICT (api_name) DO UPDATE SET params_schema=EXCLUDED.params_schema, "
        "function_ref=EXCLUDED.function_ref, pii_params=EXCLUDED.pii_params",
        (ACTION, json.dumps(PARAMS_SCHEMA), ACTION, json.dumps(["findings"])))


def _jsonable(value):
    return json.loads(json.dumps(value, default=lambda o: o.isoformat()
                                 if isinstance(o, (dt.datetime, dt.date)) else str(o)))


def _finding(f: cf.Finding) -> dict:
    return _jsonable({"rule_id": f.rule_id, "rule_version": f.rule_version,
                      "strength": f.strength, "title": f.title, "summary": f.summary,
                      "recommended_action": f.recommended_action, "evidence": f.evidence,
                      "latest_evidence_at": f.latest_evidence_at})


def _utc(value):
    """A moment as an aware UTC datetime. The rules speak naive UTC; the
    database hands back aware times; comparing them needs one convention."""
    if value is None:
        return None
    if isinstance(value, str):
        value = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if value.tzinfo is None:
        value = value.replace(tzinfo=dt.timezone.utc)
    return value.astimezone(dt.timezone.utc)


def _unchanged(prior, finding):
    for key in FIELDS:
        a, b = prior.get(key), finding[key]
        if key == "latest_evidence_at":
            a, b = _utc(a), _utc(b)
        if a != b:
            return False
    return True


@register_function(ACTION)
class RecordCaseFindings:
    def lock_targets(self, params):
        return [("patient", "id", params["patient_id"])]

    def apply(self, cur, locked, params, invocation_id=None, actor=None):
        if locked[("patient", params["patient_id"])] is None:
            raise RevalidationError("patient not found")
        open_flags = {r["rule_id"]: r for r in cur.execute(
            "SELECT * FROM clinical_flag WHERE patient_id = %s AND status = 'open' FOR UPDATE",
            (params["patient_id"],)).fetchall()}
        at = params["evaluated_at"]
        out = []
        for f in params["findings"]:
            prior = open_flags.pop(f["rule_id"], None)
            if prior is None:
                row = cur.execute(
                    "INSERT INTO clinical_flag (patient_id, rule_id, rule_version, strength, title, "
                    "summary, recommended_action, evidence, latest_evidence_at, status, raised_at) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'open',%s) RETURNING *",
                    (params["patient_id"], f["rule_id"], f["rule_version"], f["strength"],
                     f["title"], f["summary"], f["recommended_action"], Json(f["evidence"]),
                     _utc(f["latest_evidence_at"]), at)).fetchone()
                out.append(Mutation("clinical_flag", row["id"], before=None, after=dict(row)))
                continue
            if _unchanged(prior, f):
                continue
            row = cur.execute(
                "UPDATE clinical_flag SET rule_version=%s, strength=%s, title=%s, summary=%s, "
                "recommended_action=%s, evidence=%s, latest_evidence_at=%s WHERE id=%s RETURNING *",
                (f["rule_version"], f["strength"], f["title"], f["summary"],
                 f["recommended_action"], Json(f["evidence"]), _utc(f["latest_evidence_at"]),
                 prior["id"])).fetchone()
            out.append(Mutation("clinical_flag", row["id"], before=dict(prior), after=dict(row)))
        for prior in open_flags.values():                   # the rule no longer fires
            row = cur.execute(
                "UPDATE clinical_flag SET status='resolved', resolved_at=%s WHERE id=%s RETURNING *",
                (at, prior["id"])).fetchone()
            out.append(Mutation("clinical_flag", row["id"], before=dict(prior), after=dict(row)))
        return out


def evaluate_patient(conn, patient_id, now):
    facts = load_facts(conn, patient_id, now)
    findings = cf.evaluate(facts, rule_now(now))
    engine.execute(conn, ACTION, {"patient_id": str(patient_id),
                                  "findings": [_finding(f) for f in findings],
                                  "evaluated_at": now.isoformat()}, ACTOR)
    return [f.rule_id for f in findings]


def evaluate_changed(conn, now=None, everyone=False):
    """Evaluate every patient whose record changed since the last run (or
    everyone: the rules' look-back windows move with the clock, so a daily
    full pass resolves flags whose evidence has aged out). Returns
    {patient_id: [rule ids that fired]}."""
    cur = conn.cursor(row_factory=dict_row)
    started = cur.execute("SELECT now() AS t").fetchone()["t"]
    now = now or started
    if everyone:
        patients = [r["id"] for r in cur.execute("SELECT id FROM patient").fetchall()]
    else:
        last = cur.execute("SELECT last_run_at FROM evaluation_cursor WHERE name = %s",
                           (CURSOR,)).fetchone()
        # A deleted patient has history and nothing left to evaluate.
        patients = [r["pid"] for r in cur.execute(
            "SELECT DISTINCT p.id AS pid FROM object_history h "
            "  JOIN patient p ON p.id::text = CASE WHEN h.table_name = 'patient' THEN h.object_id "
            "                                      ELSE h.state ->> 'patient_id' END "
            " WHERE h.table_name = ANY(%s) AND h.valid_from > %s",
            (list(WATCHED), last["last_run_at"] if last else dt.datetime.min.replace(
                tzinfo=dt.timezone.utc))).fetchall() if r["pid"]]
    results = {str(pid): evaluate_patient(conn, pid, now) for pid in patients}
    cur.execute(
        "INSERT INTO evaluation_cursor (name, last_run_at) VALUES (%s, %s) "
        "ON CONFLICT (name) DO UPDATE SET last_run_at = EXCLUDED.last_run_at",
        (CURSOR, started))
    return results
