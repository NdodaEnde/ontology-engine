"""Facts for case_finding.py, built from the engine's own objects.

The rules are SurgiScan's, vendored unchanged; only this loader is new. It
reads one patient's observations, conditions and medications (wherever they
came from: SurgiScan over FHIR, a hospital's lab over HL7) and hands the rules
the same Facts SurgiScan's services/clinical_flags.py builds from its tables.

Three translations, each matching what SurgiScan's loader does:
  * Lab results are recognised by name in SurgiScan. Here a known LOINC code
    supplies the name the rules recognise; otherwise the display text is used.
  * SurgiScan's vitals-station HbA1c and glucose arrive as vital-sign
    observations (LOINC 4548-4, 15074-8) and are read the way SurgiScan reads
    its vitals row: glucose there is treated as fasting, as SurgiScan does.
  * A blood pressure arrives as two observations (8480-6 systolic, 8462-4
    diastolic) from one panel; they are paired back into one reading.

Not loaded yet: FINDRISC inputs (intake answers are not exported over FHIR),
so the diabetes-risk rule does not run in the engine.
"""

import dataclasses
import datetime as dt
from collections import defaultdict

from psycopg.rows import dict_row

from . import case_finding as cf

# LOINC -> the test name case_finding's lab parser recognises.
LAB_NAMES = {
    "4548-4": "HbA1c", "17856-6": "HbA1c", "59261-8": "HbA1c",
    "1558-6": "Fasting glucose", "76629-5": "Fasting glucose",
}
VITAL_HBA1C, VITAL_GLUCOSE = "4548-4", "15074-8"
SYSTOLIC, DIASTOLIC = "8480-6", "8462-4"


def _utc_naive(value):
    """The rules compare naive UTC (case_finding._parse_at drops the zone, it
    does not convert), so convert first: 08:00+02:00 is 06:00, not 08:00."""
    if isinstance(value, dt.datetime) and value.tzinfo is not None:
        return value.astimezone(dt.timezone.utc).replace(tzinfo=None)
    return value


def _iso(value):
    value = _utc_naive(value)
    return value.isoformat() if isinstance(value, (dt.datetime, dt.date)) else value


def _in_engine(m, row_id):
    """Evidence points at the engine's object, not a SurgiScan table."""
    return dataclasses.replace(m, table="observation", row_id=str(row_id))


def load_facts(conn, patient_id, now):
    """`now` is an aware datetime; the rules are given naive UTC (rule_now)."""
    cur = conn.cursor(row_factory=dict_row)
    since = now - cf.LOOKBACK
    facts = cf.Facts()

    obs = cur.execute(
        "SELECT id, source_ref, category, code, display, value_numeric, value_text, unit, "
        "       effective_at FROM observation "
        "WHERE patient_id = %s AND effective_at >= %s AND coalesce(status, 'final') <> 'cancelled'",
        (patient_id, since)).fetchall()
    bp = defaultdict(dict)
    for o in obs:
        code, at = o["code"], _iso(o["effective_at"])
        value = o["value_numeric"] if o["value_numeric"] is not None else o["value_text"]
        if o["category"] == "vital-signs":
            if code in (VITAL_HBA1C, VITAL_GLUCOSE):
                key = "hba1c" if code == VITAL_HBA1C else "blood_glucose_fasting"
                for m in cf.measurements_from_vitals({"id": o["id"], "measured_datetime": at, key: value}):
                    facts.measurements.append(_in_engine(m, o["id"]))
            elif code in (SYSTOLIC, DIASTOLIC):
                panel = (o["source_ref"] or str(o["id"])).rsplit("-", 2)[0]
                bp[panel]["bp_systolic" if code == SYSTOLIC else "bp_diastolic"] = value
                bp[panel].update(id=str(o["id"]), measured_datetime=at)
            continue
        m = cf.measurement_from_lab({
            "id": o["id"], "test_name": LAB_NAMES.get(code) or o["display"] or "",
            "result_value": o["value_text"], "result_numeric": o["value_numeric"],
            "units": o["unit"], "result_datetime": at})
        if m is not None:
            facts.measurements.append(_in_engine(m, o["id"]))
    for row in bp.values():
        if (reading := cf.bp_from_vitals(row)) is not None:
            facts.bp_readings.append(reading)

    conditions = cur.execute(
        "SELECT id, icd10_code, display, clinical_status, onset_at, recorded_at FROM condition "
        "WHERE patient_id = %s AND coalesce(clinical_status, 'active') NOT IN ('resolved', 'inactive')",
        (patient_id,)).fetchall()
    pregnancy_since = now - dt.timedelta(days=300)
    for c in conditions:
        ref = {"table": "condition", "row_id": str(c["id"]),
               "text": f"{c['icd10_code'] or ''} {c['display'] or ''}".strip()}
        if cf.is_diabetes_code(c["icd10_code"]) or (
                not c["icd10_code"] and cf.is_diabetes_text(c["display"])):
            facts.known_diabetes.append(ref)
        if cf.is_hypertension_code(c["icd10_code"]) or (
                not c["icd10_code"] and cf.is_hypertension_text(c["display"])):
            facts.known_hypertension.append(ref)
        when = c["onset_at"] or c["recorded_at"]
        if cf.is_pregnancy_code(c["icd10_code"]) and (when is None or when >= pregnancy_since):  # both aware
            facts.pregnant = True

    med_since = now - cf.MEDICINE_LOOKBACK
    for m in cur.execute(
            "SELECT id, name, atc_code, status, effective_at FROM medication "
            "WHERE patient_id = %s AND coalesce(status, 'active') NOT IN ('stopped', 'entered-in-error')",
            (patient_id,)).fetchall():
        current = m["status"] == "active"
        if not current and (m["effective_at"] is None or m["effective_at"] < med_since):
            continue
        at = None if current else _utc_naive(m["effective_at"])
        for hit, target in ((cf.medicine_match(m["name"], m["atc_code"]), facts.medicines),
                            (cf.bp_medicine_match(m["name"], m["atc_code"]), facts.bp_medicines)):
            if hit:
                target.append(cf.Medicine(name=m["name"] or "", agent=hit[0], drug_class=hit[1],
                                          table="medication", row_id=str(m["id"]), at=at))

    dob = cur.execute("SELECT date_of_birth FROM patient WHERE id = %s",
                      (patient_id,)).fetchone()
    if dob and dob["date_of_birth"]:
        born = dob["date_of_birth"]
        today = now.date()
        facts.age = today.year - born.year - ((today.month, today.day) < (born.month, born.day))
    return facts


def rule_now(now):
    """The `now` case_finding expects: naive UTC."""
    return _utc_naive(now)
