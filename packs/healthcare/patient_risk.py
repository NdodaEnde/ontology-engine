"""The patient risk twin, first model: WHO 10-year CVD risk from the record.

cvd_risk.py is the arithmetic. This module decides what feeds it, from the
engine's own objects (wherever they came from), and shapes three answers:

  * NOW: the risk today, with every input shown, its value, date and source
    row, so a clinician can check it against the chart by hand.
  * WHAT IF: the same patient with one or more inputs changed (BP brought to
    130, stopped smoking, cholesterol treated): the twin's counterfactual.
  * HISTORY: the risk as it stood at each earlier BP reading, from the inputs
    known on that date: how the patient got here.

Inputs, and the choices made (each one shown in `method` in the answer):
  * SBP: the mean of the latest two readings within 12 months (one if only
    one). A single high reading should not set a 10-year risk.
  * Smoking: the latest smoking-status observation (LOINC 72166-2). "Former"
    counts as not smoking, as the WHO model's "current smoker" does. With no
    observation the risk is NOT computed: assuming non-smoking would understate
    it, and smoking roughly doubles risk in the model.
  * BMI: the latest BMI within 24 months, else weight and height measured on
    the same day.
  * Total cholesterol: the latest within 5 years. With it, the laboratory model
    runs; without it, the non-laboratory model (BMI).
  * Diabetes (laboratory model only): an active coded diagnosis. A
    glucose-lowering medicine with no diagnosis is reported as a caution, not
    assumed, because metformin is also prescribed for prediabetes.
  * Established CVD (coronary, cerebrovascular or peripheral arterial
    disease): the chart does not apply. The answer says so and computes
    nothing; WHO treats these people as high risk already.
  * Age outside 40-74: the chart does not cover it; nothing is computed.

Nothing is guessed. A missing input is listed under `missing` and the risk is
left out, so a model or a clinician sees why.
"""

import datetime as dt
import os
import re

from psycopg.rows import dict_row

from . import cvd_risk
from .rules import case_finding as cf

SYSTOLIC = "8480-6"
SMOKING = "72166-2"
BMI, WEIGHT, HEIGHT = "39156-5", "29463-7", "8302-2"
CHOLESTEROL_MMOL = ("14647-2",)
CHOLESTEROL_MG = ("2093-3",)
_CHOLESTEROL_TEXT = re.compile(r"^\s*(total\s+)?cholesterol(\s*,?\s*total)?\s*(\(.*\))?\s*$", re.I)

# Smoking answers: SNOMED CT and the LOINC answer list LL2201-3, plus the
# plain words SurgiScan records.
# Compared lower-cased.
SMOKER = {"77176002", "449868002", "428041000124106", "65568007", "la18976-3", "la18977-1",
          "current"}
NOT_SMOKER = {"8517006", "266919005", "la15920-4", "la18978-9", "former", "never"}

# Coronary heart disease, cerebrovascular disease (incl. TIA), peripheral
# arterial disease.
_ESTABLISHED_CVD = re.compile(r"^(I2[0-5]|I6[0-9]|G45|I70|I73\.9)", re.I)

SBP_WINDOW = dt.timedelta(days=365)
BMI_WINDOW = dt.timedelta(days=730)
CHOLESTEROL_WINDOW = dt.timedelta(days=5 * 365)
HISTORY_POINTS = 12

WHATIF_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "sbp": {"type": "number", "minimum": 80, "maximum": 250,
                "description": "systolic BP, mmHg"},
        "smoker": {"type": "boolean"},
        "bmi": {"type": "number", "minimum": 12, "maximum": 70},
        "total_cholesterol": {"type": "number", "minimum": 2, "maximum": 15,
                              "description": "mmol/L"},
    },
}

PARAMS = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "region": {"type": "string", "enum": list(cvd_risk.REGIONS),
                   "description": "WHO calibration region; default the deployment's"},
        "what_if": WHATIF_SCHEMA,
        "history": {"type": "boolean", "description": "include the risk at earlier readings"},
    },
}


def default_region():
    return os.environ.get("OE_CVD_REGION", "southern_ssa")


def _row(r, value, unit=None, **extra):
    return {"value": value, "unit": unit, "at": r["effective_at"].isoformat(),
            "observation_id": str(r["id"]), **extra}


def _numeric(r):
    if r["value_numeric"] is not None:
        return float(r["value_numeric"])
    try:
        return float(str(r["value_text"]).strip())
    except (TypeError, ValueError):
        return None


class Record:
    """One patient's rows, read once; inputs are then derived as of any date."""

    def __init__(self, conn, patient_id):
        cur = conn.cursor(row_factory=dict_row)
        self.patient = cur.execute("SELECT date_of_birth, sex FROM patient WHERE id::text = %s",
                                   (str(patient_id),)).fetchone() or {}
        self.obs = cur.execute(
            "SELECT id, code, display, value_numeric, value_text, value_code, unit, effective_at "
            "FROM observation WHERE patient_id::text = %s AND effective_at IS NOT NULL "
            "AND coalesce(status, 'final') NOT IN ('cancelled', 'entered-in-error') "
            "ORDER BY effective_at DESC", (str(patient_id),)).fetchall()
        self.conditions = cur.execute(
            "SELECT id, icd10_code, display, onset_at, recorded_at FROM condition "
            "WHERE patient_id::text = %s "
            "AND coalesce(clinical_status, 'active') NOT IN ('resolved', 'inactive', 'entered-in-error')",
            (str(patient_id),)).fetchall()
        self.medicines = cur.execute(
            "SELECT id, name, atc_code FROM medication WHERE patient_id::text = %s "
            "AND coalesce(status, 'active') = 'active'", (str(patient_id),)).fetchall()

    def _before(self, at, codes=None, since=None, match=None):
        for r in self.obs:
            if r["effective_at"] > at or (since is not None and r["effective_at"] < since):
                continue
            if (codes and r["code"] in codes) or (match and match(r)):
                yield r

    def sbp_dates(self, now):
        seen = []
        for r in self._before(now, {SYSTOLIC}):
            if _numeric(r) is not None and r["effective_at"] not in seen:
                seen.append(r["effective_at"])
        return seen

    def _conditions_by(self, at, pattern=None, test=None):
        out = []
        for c in self.conditions:
            when = c["onset_at"] or c["recorded_at"]
            if when is not None and when > at:
                continue
            code = (c["icd10_code"] or "").strip()
            if (pattern and pattern.match(code)) or (test and test(c)):
                out.append({"condition_id": str(c["id"]),
                            "text": f"{code} {c['display'] or ''}".strip()})
        return out

    def inputs(self, at, region):
        """Every input as known at `at` (aware datetime), with where it came from."""
        used, missing, cautions = {}, [], []

        cvd = self._conditions_by(at, _ESTABLISHED_CVD)
        if cvd:
            return {"applicable": False, "reason": "established cardiovascular disease",
                    "evidence": cvd}

        born, sex = self.patient.get("date_of_birth"), (self.patient.get("sex") or "").lower()
        sex = {"m": "male", "f": "female"}.get(sex, sex)
        if born is None:
            missing.append("date of birth")
        else:
            d = at.date()
            age = d.year - born.year - ((d.month, d.day) < (born.month, born.day))
            if not cvd_risk.MIN_AGE <= age <= cvd_risk.MAX_AGE:
                return {"applicable": False,
                        "reason": f"age {age}: the WHO chart covers 40 to 74"}
            used["age"] = {"value": age, "unit": "years"}
        if sex not in ("male", "female"):
            missing.append("sex")
        else:
            used["sex"] = {"value": sex}

        sbp = [r for r in self._before(at, {SYSTOLIC}, at - SBP_WINDOW) if _numeric(r) is not None][:2]
        if sbp:
            used["sbp"] = {"value": round(sum(_numeric(r) for r in sbp) / len(sbp), 1),
                           "unit": "mmHg", "readings": [_row(r, _numeric(r)) for r in sbp],
                           "method": "mean of the latest two readings within 12 months"}
        else:
            missing.append("systolic BP in the last 12 months")

        smoking = next(self._before(at, {SMOKING}), None)
        answer = None
        if smoking is not None:
            for v in (smoking["value_code"], smoking["value_text"]):
                v = (v or "").strip().lower()
                answer = True if v in SMOKER else False if v in NOT_SMOKER else None
                if answer is not None:
                    break
        if answer is None:
            missing.append("smoking status")
        else:
            used["smoker"] = _row(smoking, answer,
                                  method="current smoker; former counts as not smoking")

        chol = next((r for r in self._before(
            at, None, at - CHOLESTEROL_WINDOW,
            lambda r: (r["code"] in CHOLESTEROL_MMOL + CHOLESTEROL_MG
                       or (not r["code"] and _CHOLESTEROL_TEXT.match(r["display"] or "")))
            and _numeric(r) is not None)), None)
        if chol is not None:
            v, unit = _numeric(chol), (chol["unit"] or "").lower()
            if chol["code"] in CHOLESTEROL_MG or "mg" in unit:
                v = round(v / 38.67, 2)                  # mg/dL -> mmol/L
            used["total_cholesterol"] = _row(chol, v, "mmol/L")
            dm = self._conditions_by(at, test=lambda c: cf.is_diabetes_code(c["icd10_code"]) or (
                not c["icd10_code"] and cf.is_diabetes_text(c["display"])))
            used["diabetes"] = {"value": bool(dm), "evidence": dm,
                                "method": "an active coded diagnosis"}
            if not dm:
                on = [m["name"] for m in self.medicines if cf.medicine_match(m["name"], m["atc_code"])]
                if on:
                    cautions.append(f"on {', '.join(on)} with no diabetes diagnosis: if diabetic, "
                                    "this risk is too low")
        else:
            bmi = next((r for r in self._before(at, {BMI}, at - BMI_WINDOW) if _numeric(r)), None)
            if bmi is not None:
                used["bmi"] = _row(bmi, round(_numeric(bmi), 1), "kg/m2")
            else:
                w = next((r for r in self._before(at, {WEIGHT}, at - BMI_WINDOW) if _numeric(r)), None)
                h = w and next((r for r in self._before(at, {HEIGHT}, at - BMI_WINDOW)
                                if _numeric(r) and r["effective_at"].date() == w["effective_at"].date()), None)
                if w and h:
                    metres = _numeric(h) / 100 if _numeric(h) > 3 else _numeric(h)
                    used["bmi"] = {"value": round(_numeric(w) / metres ** 2, 1), "unit": "kg/m2",
                                   "at": w["effective_at"].isoformat(),
                                   "method": "weight and height measured the same day",
                                   "observation_ids": [str(w["id"]), str(h["id"])]}
                else:
                    missing.append("total cholesterol (5 years) or BMI (2 years)")
        return {"applicable": True, "used": used, "missing": missing, "cautions": cautions,
                "region": region}


def score(inputs, overrides=None):
    """Risk from derived inputs, with any what-if overrides applied."""
    v = {k: x["value"] for k, x in inputs["used"].items()}
    v.update(overrides or {})
    if "total_cholesterol" in (overrides or {}) and "diabetes" not in v:
        return None               # the non-lab path has no diabetes status to pair it with
    risk, model = cvd_risk.ten_year_risk(
        sex=v["sex"], age=v["age"], sbp=v["sbp"], smoker=v["smoker"], region=inputs["region"],
        total_cholesterol=v.get("total_cholesterol"), diabetes=v.get("diabetes"),
        bmi=v.get("bmi"))
    percent = round(risk * 100, 1)
    return {"percent": percent, "band": cvd_risk.band(percent),
            "model": "WHO 2019 laboratory" if model == "lab" else "WHO 2019 non-laboratory"}


def assess(conn, patient_id, *, now, region=None, what_if=None, history=False):
    region = region or default_region()
    record = Record(conn, patient_id)
    inputs = record.inputs(now, region)
    out = {"assessed_at": now.isoformat(), "region": region, **inputs}
    if not inputs["applicable"] or inputs["missing"]:
        return out
    out["risk"] = score(inputs)
    out["meaning"] = ("chance of a heart attack or stroke in the next 10 years, "
                      f"for people like this patient in the {region.replace('_', ' ')} region")
    if what_if:
        changed = score(inputs, what_if)
        out["what_if"] = {"changes": what_if, "risk": changed,
                          "absolute_change": None if changed is None else
                          round(changed["percent"] - out["risk"]["percent"], 1)}
        if changed is None:
            out["what_if"]["note"] = ("cholesterol changes the laboratory model, which needs "
                                      "a cholesterol result on record first")
        elif "bmi" in what_if and "total_cholesterol" in inputs["used"]:
            out["what_if"]["note"] = "BMI is not in the laboratory model, so it changes nothing here"
    if history:
        points = []
        for at in record.sbp_dates(now)[1:]:
            past = record.inputs(at, region)
            if past["applicable"] and not past["missing"]:
                points.append({"at": at.isoformat(), **score(past)})
            if len(points) == HISTORY_POINTS:
                break
        out["history"] = points
    return out
