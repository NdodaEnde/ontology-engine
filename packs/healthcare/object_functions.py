"""The healthcare pack's functions on objects (ontology_engine/object_functions.py):
read-only questions a clinician, a manager, the console or an LLM can ask of
one ward or one patient, answered as the caller.
"""

import datetime as dt

from ontology_engine.object_functions import declare_function, register_object_function
from ontology_engine.runtime.repository import NotFound

from . import imaging, patient_risk, twin
from .rules import case_finding as cf
from .rules.flags import _finding
from .rules.compare import compare
from .rules.loader import load_facts, rule_now

WHATIF_PARAMS = {
    "type": "object",
    "required": ["beds"],
    "properties": {
        "beds": {"type": "integer", "minimum": 1, "maximum": 500,
                 "description": "beds the ward has today"},
        "scenario": {"type": "object", "additionalProperties": False, "properties": {
            "beds": {"type": "integer", "minimum": 1, "maximum": 500},
            "arrival_factor": {"type": "number", "minimum": 0.1, "maximum": 5},
            "los_factor": {"type": "number", "minimum": 0.1, "maximum": 5}}},
        "horizon_days": {"type": "integer", "minimum": 1, "maximum": 90},
        "train_days": {"type": "integer", "minimum": 14, "maximum": 730},
    },
    "additionalProperties": False,
}


def declare(cur):
    declare_function(
        cur, "ward_census_now", function_ref="ward_census_now", applies_to_type="ward",
        params_schema={"type": "object", "additionalProperties": False},
        description="How many patients are in this ward now, by admission type")
    declare_function(
        cur, "ward_whatif", function_ref="ward_whatif", applies_to_type="ward",
        params_schema=WHATIF_PARAMS,
        description=("Play this ward forward from its own history and compare today's beds "
                     "with a scenario (more beds, more arrivals, shorter stays): occupancy, "
                     "hours full, arrivals finding no bed. Statistical; names no patient"))
    declare_function(
        cur, "case_findings", function_ref="case_findings", applies_to_type="patient",
        params_schema={"type": "object", "additionalProperties": False},
        description=("What the hypertension and diabetes case-finding rules find for this "
                     "patient now, with the evidence. Not stored; open flags are clinical_flag"),
        requires_pii=True)
    declare_function(
        cur, "patient_cvd_risk", function_ref="patient_cvd_risk", applies_to_type="patient",
        params_schema=patient_risk.PARAMS,
        description=("This patient's WHO 2019 10-year risk of heart attack or stroke, with every "
                     "input, its date and source; optionally what it would be with BP, smoking, "
                     "BMI or cholesterol changed (what_if), and how it moved over earlier "
                     "readings (history). Lists missing inputs instead of guessing; does not "
                     "apply to established cardiovascular disease or ages outside 40-74"),
        requires_pii=True)
    declare_function(
        cur, "flag_agreement", function_ref="flag_agreement",
        params_schema={"type": "object", "additionalProperties": False},
        description=("Shadow mode: per case-finding rule, how many patients the engine and "
                     "SurgiScan both flag, and how many only one of them does. Counts for "
                     "everyone; the differing patients' ids only for a PII-cleared caller"))
    declare_function(
        cur, "patient_imaging", function_ref="patient_imaging", applies_to_type="patient",
        params_schema={"type": "object", "additionalProperties": False},
        description=("This patient's imaging studies, the chest X-ray AI's second read of each "
                     "image (all 14 findings ranked by chance against the usual rate, model "
                     "version, or why it refused) and doctors' readings, with where the AI ranked "
                     "what the doctor found. The AI flags nothing and cannot rule out disease; "
                     "the doctor's reading is the diagnosis"),
        requires_pii=True)


def _ward_code(call, ward_id):
    row = call.conn.execute("SELECT ward_code FROM ward WHERE id::text = %s", (str(ward_id),)).fetchone()
    if row is None:
        raise NotFound(f"ward {ward_id} not found")
    return row[0] if not isinstance(row, dict) else row["ward_code"]


@register_object_function("ward_census_now")
def ward_census_now(call, ward_id, params):
    rows = call.conn.execute(
        "SELECT coalesce(admission_type, 'unknown') AS t, count(*) AS n FROM encounter "
        "WHERE ward_id::text = %s AND admitted_at IS NOT NULL AND discharged_at IS NULL "
        "GROUP BY 1 ORDER BY 1", (str(ward_id),)).fetchall()
    by_type = {(r[0] if not isinstance(r, dict) else r["t"]): (r[1] if not isinstance(r, dict) else r["n"])
               for r in rows}
    return {"ward": _ward_code(call, ward_id), "patients": sum(by_type.values()),
            "by_admission_type": by_type}


@register_object_function("ward_whatif")
def ward_whatif(call, ward_id, params):
    now = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None, microsecond=0)
    train = (now - dt.timedelta(days=params.get("train_days", 180)), now)
    horizon = (now, now + dt.timedelta(days=params.get("horizon_days", 14)))
    events = twin.events_from_engine(call.conn, call.role, call.actor)
    result = twin.compare(events, ward=_ward_code(call, ward_id), beds=params["beds"],
                          scenario=params.get("scenario") or {}, train=train, horizon=horizon)
    for side in result.values():
        side.pop("median_occupancy_by_hour", None)     # a model or a client wants the summary
    return result


@register_object_function("case_findings")
def case_findings(call, patient_id, params):
    now = dt.datetime.now(dt.timezone.utc)
    facts = load_facts(call.conn, patient_id, now)
    return {"findings": [_finding(f) for f in cf.evaluate(facts, rule_now(now))],
            "evaluated_at": now.isoformat()}


@register_object_function("patient_cvd_risk")
def patient_cvd_risk(call, patient_id, params):
    return patient_risk.assess(call.conn, patient_id, now=dt.datetime.now(dt.timezone.utc),
                               region=params.get("region"), what_if=params.get("what_if"),
                               history=params.get("history", False))


@register_object_function("patient_imaging")
def patient_imaging(call, patient_id, params):
    return imaging.patient_imaging(call.conn, patient_id)


@register_object_function("flag_agreement")
def flag_agreement(call, _object_id, params):
    return {"rules": compare(call.conn, with_patients=call.role == "app_pii")}
