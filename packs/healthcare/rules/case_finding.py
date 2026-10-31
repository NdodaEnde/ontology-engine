# Vendored verbatim from surgiscan backend/surgiscan/services/case_finding.py at 5c73bc1.
# ADR-004: rules are pure functions over facts, so moving them between
# runtimes changes only the loader (rules/loader.py). Do not edit here;
# change the rules in SurgiScan and re-vendor, until SurgiScan reads flags
# from the engine and its copy is retired.
"""Case finding: rules that read a patient's record and raise a suspicion.

Pure functions only. No database, no clock: callers pass the facts and `now`,
so every rule is unit-testable and its output is reproducible from evidence.
Persistence (flags, audit) lives in services/clinical_flags.py.

Diabetes rules, v1 (for review by the practice's clinical lead):

  * Diagnostic thresholds (SEMDSA 2017, aligned with WHO 2011 / ADA):
      HbA1c >= 6.5 % (48 mmol/mol), fasting plasma glucose >= 7.0 mmol/L.
    Without symptoms a diagnosis needs two abnormal results: on different
    days, or two different tests on the same day. One abnormal result is a
    prompt to repeat the test, not a diagnosis. Random glucose is not used.
  * Look-back: results from the last 24 months.
  * A later normal result of the same test supersedes a single abnormal one.
  * "Known diabetes": ICD-10 E10-E14 in diagnoses, the problem list or note
    codes, or a problem-list entry naming diabetes (not pre-/gestational).
  * Glucose-lowering medicine (ATC A10, or a known agent by name) without a
    coded diagnosis is a coding gap. Metformin alone counts only alongside an
    abnormal glycaemic result, because it is also prescribed for PCOS and
    pre-diabetes.

Hypertension rules, v1 (same review; see the section further down):

  * Raised: office BP >= 140/90 (systolic or diastolic). Severe: >= 180/110.
    A day's value is the mean of that day's readings.
  * Diagnosis needs raised BP on two or more days, with the mean of the last
    three days still raised. One raised day asks for a repeat reading; a
    later normal day supersedes it. A severe day stands on its own.
  * "Known hypertension": ICD-10 I10-I15, or a problem-list entry naming
    hypertension (not pulmonary, intracranial, portal or pregnancy).
  * Antihypertensive without a code is a coding gap. Classes used for other
    conditions (ACE inhibitors, ARBs, beta-blockers, spironolactone, alpha-
    blockers, methyldopa, hydralazine) count only alongside a raised reading.
  * Above target: known or treated hypertension with the last two BP days
    both >= 140/90.
  * Not applied under 18 (centile-based) or in pregnancy (separate pathway).

Units are normalised and implausible or unrecognised values are dropped
rather than guessed (fail closed): a flag must be explainable from its evidence.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta

HBA1C_DIABETES_PCT = 6.5
FPG_DIABETES_MMOL = 7.0
LOOKBACK = timedelta(days=730)
MEDICINE_LOOKBACK = timedelta(days=365)

UNDIAGNOSED = ("diabetes_undiagnosed", 1)
UNCODED = ("diabetes_uncoded", 1)

GLUCOSE_LOWERING = {
    "metformin": "biguanide",
    "gliclazide": "sulfonylurea", "glimepiride": "sulfonylurea", "glibenclamide": "sulfonylurea", "glipizide": "sulfonylurea",
    "sitagliptin": "DPP-4 inhibitor", "vildagliptin": "DPP-4 inhibitor", "saxagliptin": "DPP-4 inhibitor", "linagliptin": "DPP-4 inhibitor",
    "empagliflozin": "SGLT2 inhibitor", "dapagliflozin": "SGLT2 inhibitor", "canagliflozin": "SGLT2 inhibitor",
    "pioglitazone": "thiazolidinedione",
    "liraglutide": "GLP-1 agonist", "semaglutide": "GLP-1 agonist", "dulaglutide": "GLP-1 agonist", "exenatide": "GLP-1 agonist",
    "acarbose": "alpha-glucosidase inhibitor",
    "insulin": "insulin",
}
# Common SA brand names when only the trade name was captured.
BRANDS = {
    "glucophage": "metformin", "metored": "metformin", "diamicron": "gliclazide", "amaryl": "glimepiride",
    "januvia": "sitagliptin", "galvus": "vildagliptin", "trajenta": "linagliptin", "jardiance": "empagliflozin",
    "forxiga": "dapagliflozin", "ozempic": "semaglutide", "victoza": "liraglutide", "trulicity": "dulaglutide",
    "lantus": "insulin", "levemir": "insulin", "novorapid": "insulin", "humulin": "insulin", "actraphane": "insulin",
    "apidra": "insulin", "toujeo": "insulin", "tresiba": "insulin", "humalog": "insulin", "protaphane": "insulin",
}
_AGENT_RE = re.compile(r"\b(" + "|".join([*GLUCOSE_LOWERING, *BRANDS]) + r")", re.I)

_HBA1C_NAME = re.compile(r"(hb\s*a1c|\ba1c\b|glyc(?:osyl)?ated\s+ha?emoglobin|ha?emoglobin\s+a1c)", re.I)
_GLUCOSE_NAME = re.compile(r"(glucose|\bf[bp]g\b|\bfbs\b)", re.I)
_FASTING = re.compile(r"(fasting|\bf[bp]g\b|\bfbs\b)", re.I)
_NOT_FASTING = re.compile(r"(random|non[- ]?fasting|\b2\s*h|ogtt|tolerance|post[- ]?prandial|urine)", re.I)
_DIABETES_TEXT = re.compile(r"diabet", re.I)
_NOT_DIABETES_TEXT = re.compile(r"(pre[- ]?\s*diabet|gestational|insipidus|no\s+diabet|family\s+history)", re.I)
_DIABETES_ICD = re.compile(r"^E1[0-4]", re.I)


# ----------------------------------------------------------------- facts ---
@dataclass(frozen=True)
class Measurement:
    kind: str                 # 'hba1c' (%) | 'fpg' (mmol/L)
    value: float              # canonical unit
    at: datetime
    table: str                # 'lab_results' | 'vitals'
    row_id: str
    source_document_id: str | None = None
    original: str = ""        # as recorded, e.g. '53 mmol/mol'

    @property
    def abnormal(self) -> bool:
        return self.value >= (HBA1C_DIABETES_PCT if self.kind == "hba1c" else FPG_DIABETES_MMOL)

    def describe(self) -> str:
        label = "HbA1c" if self.kind == "hba1c" else "Fasting glucose"
        unit = "%" if self.kind == "hba1c" else "mmol/L"
        return f"{label} {self.value:.1f} {unit}".replace(" %", "%") + f" ({self.at:%d %b %Y})"


@dataclass(frozen=True)
class Medicine:
    name: str
    agent: str                # matched agent, e.g. 'metformin'
    drug_class: str
    table: str
    row_id: str
    at: datetime | None = None


@dataclass
class RiskInputs:
    """FINDRISC inputs. None means unknown, never 'no'."""
    age: int | None = None
    sex: str | None = None                      # 'male' | 'female' | other/None
    bmi: float | None = None
    waist_cm: float | None = None
    physically_active_daily: bool | None = None
    daily_fruit_veg: bool | None = None
    bp_medicine: bool | None = None
    history_high_glucose: bool | None = None
    family_history_diabetes: str | None = None  # 'none' | 'second_degree' | 'first_degree'
    sources: dict = field(default_factory=dict)  # item -> short provenance text
    as_of: datetime | None = None                # newest input, for dismissal stickiness


@dataclass(frozen=True)
class BPReading:
    systolic: int
    diastolic: int
    at: datetime
    row_id: str
    source_document_id: str | None = None


@dataclass
class Facts:
    measurements: list[Measurement] = field(default_factory=list)
    medicines: list[Medicine] = field(default_factory=list)
    known_diabetes: list[dict] = field(default_factory=list)   # [{table, row_id, text}]
    risk: RiskInputs | None = None
    bp_readings: list[BPReading] = field(default_factory=list)
    bp_medicines: list[Medicine] = field(default_factory=list)
    known_hypertension: list[dict] = field(default_factory=list)
    pregnant: bool = False
    age: int | None = None


@dataclass(frozen=True)
class Finding:
    rule_id: str
    rule_version: int
    strength: str
    title: str
    summary: str
    recommended_action: str
    evidence: list[dict]
    latest_evidence_at: datetime


# ------------------------------------------------------------- parsing ---
def _num(value) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    m = re.search(r"-?\d+(?:[.,]\d+)?", str(value))
    return float(m.group(0).replace(",", ".")) if m else None


def hba1c_percent(value: float | None, units: str | None) -> float | None:
    """HbA1c as NGSP %. Accepts % or IFCC mmol/mol; unitless values are read by range."""
    if value is None:
        return None
    u = (units or "").strip().lower()
    if "mmol/mol" in u or (not u and value >= 20):
        pct = value / 10.929 + 2.15
    elif u in ("", "%") or "percent" in u or u.startswith("%"):
        pct = value
    else:
        return None
    return round(pct, 2) if 3.0 <= pct <= 20.0 else None


def glucose_mmol(value: float | None, units: str | None) -> float | None:
    """Plasma glucose in mmol/L. Accepts mmol/L or mg/dL; unitless values are read by range."""
    if value is None:
        return None
    u = (units or "").strip().lower().replace(" ", "")
    if "mg/dl" in u or (not u and value > 40):
        mmol = value / 18.016
    elif u in ("", "mmol/l"):
        mmol = value
    else:
        return None
    return round(mmol, 2) if 1.0 <= mmol <= 40.0 else None


def _parse_at(value) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def measurement_from_lab(row: dict) -> Measurement | None:
    name = row.get("test_name") or ""
    at = _parse_at(row.get("result_datetime"))
    raw = row.get("result_numeric") if row.get("result_numeric") is not None else _num(row.get("result_value"))
    if at is None or raw is None:
        return None
    units = row.get("units")
    original = f"{row.get('result_value') or raw} {units or ''}".strip()
    common = {"at": at, "table": "lab_results", "row_id": row["id"], "source_document_id": row.get("source_document_id"), "original": original}
    if _HBA1C_NAME.search(name):
        pct = hba1c_percent(float(raw), units)
        return Measurement(kind="hba1c", value=pct, **common) if pct is not None else None
    if _GLUCOSE_NAME.search(name) and _FASTING.search(name) and not _NOT_FASTING.search(name):
        mmol = glucose_mmol(float(raw), units)
        return Measurement(kind="fpg", value=mmol, **common) if mmol is not None else None
    return None


def measurements_from_vitals(row: dict) -> list[Measurement]:
    at = _parse_at(row.get("measured_datetime"))
    if at is None:
        return []
    out = []
    common = {"at": at, "table": "vitals", "row_id": row["id"], "source_document_id": row.get("source_document_id")}
    pct = hba1c_percent(_num(row.get("hba1c")), None)
    if pct is not None:
        out.append(Measurement(kind="hba1c", value=pct, original=f"{row['hba1c']}", **common))
    mmol = glucose_mmol(_num(row.get("blood_glucose_fasting")), None)
    if mmol is not None:
        out.append(Measurement(kind="fpg", value=mmol, original=f"{row['blood_glucose_fasting']}", **common))
    return out


def medicine_match(name: str | None, atc: str | None = None) -> tuple[str, str] | None:
    m = _AGENT_RE.search(name or "")
    if m:
        agent = BRANDS.get(m.group(1).lower(), m.group(1).lower())
        return agent, GLUCOSE_LOWERING[agent]
    if (atc or "").upper().startswith("A10"):
        return (name or "glucose-lowering medicine").lower(), "ATC A10"
    return None


def is_diabetes_code(code: str | None) -> bool:
    return bool(code) and bool(_DIABETES_ICD.match(code.strip()))


def is_diabetes_text(text: str | None) -> bool:
    return bool(text) and bool(_DIABETES_TEXT.search(text)) and not _NOT_DIABETES_TEXT.search(text)


# --------------------------------------------------------------- rules ---
def _evidence(m: Measurement) -> dict:
    return {"kind": m.kind, "value": m.value, "unit": "%" if m.kind == "hba1c" else "mmol/L", "at": m.at.isoformat(),
            "table": m.table, "row_id": m.row_id, "source_document_id": m.source_document_id,
            "original": m.original, "abnormal": m.abnormal, "text": m.describe()}


def _recent(facts: Facts, now: datetime) -> list[Measurement]:
    return sorted((m for m in facts.measurements if now - LOOKBACK <= m.at <= now + timedelta(days=1)), key=lambda m: m.at)


def _superseded(m: Measurement, recent: list[Measurement]) -> bool:
    """A later normal result of the same test outweighs this single abnormal one."""
    return any(o.kind == m.kind and o.at > m.at and not o.abnormal for o in recent)


def undiagnosed_diabetes(facts: Facts, now: datetime) -> Finding | None:
    if facts.known_diabetes or facts.medicines:
        return None
    recent = _recent(facts, now)
    abnormal = [m for m in recent if m.abnormal]
    if not abnormal:
        return None

    days = {m.at.date() for m in abnormal}
    kinds_same_day = any(len({m.kind for m in abnormal if m.at.date() == d}) > 1 for d in days)
    if len(days) >= 2 or kinds_same_day:
        strength, action = "meets_criteria", "confirm_diagnosis"
        shown = abnormal
        summary = (f"{_join(m.describe() for m in shown)} meet the diagnostic criteria for diabetes "
                   f"(HbA1c ≥ {HBA1C_DIABETES_PCT}% or fasting glucose ≥ {FPG_DIABETES_MMOL} mmol/L, confirmed). "
                   "No diabetes diagnosis or glucose-lowering medicine is recorded.")
    else:
        latest = abnormal[-1]
        if _superseded(latest, recent):
            return None
        strength, action = "single_abnormal", "repeat_test"
        shown = [latest]
        summary = (f"{latest.describe()} is at or above the diagnostic threshold. Without symptoms, diabetes is "
                   "confirmed by a second abnormal result, so a repeat test is suggested. "
                   "No diabetes diagnosis or glucose-lowering medicine is recorded.")

    context = [m for m in recent if not m.abnormal][-2:]
    return Finding(
        rule_id=UNDIAGNOSED[0], rule_version=UNDIAGNOSED[1], strength=strength,
        title="Probable diabetes, not on the problem list" if strength == "meets_criteria" else "Raised glucose result, diabetes not excluded",
        summary=summary, recommended_action=action,
        evidence=[_evidence(m) for m in sorted(shown + context, key=lambda m: m.at)],
        latest_evidence_at=max(m.at for m in shown),
    )


def uncoded_diabetes(facts: Facts, now: datetime) -> Finding | None:
    if facts.known_diabetes:
        return None
    meds = [m for m in facts.medicines if m.at is None or m.at >= now - MEDICINE_LOOKBACK]
    if not meds:
        return None
    abnormal = [m for m in _recent(facts, now) if m.abnormal]
    if all(m.agent == "metformin" for m in meds) and not abnormal:
        return None

    names = sorted({m.name for m in meds})
    summary = (f"Prescribed {_join(names)} (glucose-lowering) but no diabetes diagnosis is coded. "
               "A coded diagnosis keeps the problem list accurate and is needed for chronic medicine "
               "(PMB Chronic Disease List) applications.")
    evidence = [{"kind": "medicine", "text": f"{m.name} ({m.drug_class})", "table": m.table, "row_id": m.row_id,
                 "at": m.at.isoformat() if m.at else None} for m in meds]
    evidence += [_evidence(m) for m in abnormal[-2:]]
    dated = [m.at for m in meds if m.at] + [m.at for m in abnormal]
    return Finding(
        rule_id=UNCODED[0], rule_version=UNCODED[1], strength="on_treatment",
        title="On diabetes medicine, diabetes not on the problem list",
        summary=summary, recommended_action="add_to_problem_list", evidence=evidence,
        latest_evidence_at=max(dated) if dated else now,
    )


# ------------------------------------------------- FINDRISC risk score ---
# Lindström & Tuomilehto, Diabetes Care 2003. Ten-year risk of type 2 diabetes
# from eight questions, no blood test. Missing answers give a score RANGE; the
# rule flags only when the lowest possible score is already high risk.
FINDRISC_FLAG_AT = 15
SCREEN_INTERVAL = timedelta(days=365)
RISK = ("diabetes_risk_high", 1)
FINDRISC_BANDS = ((7, "low", "about 1 in 100"), (12, "slightly elevated", "about 1 in 25"), (15, "moderate", "about 1 in 6"),
                  (21, "high", "about 1 in 3"), (27, "very high", "about 1 in 2"))

BP_LOWERING = {
    "amlodipine": "calcium-channel blocker", "nifedipine": "calcium-channel blocker", "felodipine": "calcium-channel blocker",
    "hydrochlorothiazide": "thiazide diuretic", "chlorthalidone": "thiazide diuretic", "indapamide": "thiazide diuretic",
    "enalapril": "ACE inhibitor", "lisinopril": "ACE inhibitor", "perindopril": "ACE inhibitor", "ramipril": "ACE inhibitor", "captopril": "ACE inhibitor",
    "losartan": "ARB", "valsartan": "ARB", "candesartan": "ARB", "irbesartan": "ARB", "telmisartan": "ARB",
    "atenolol": "beta-blocker", "bisoprolol": "beta-blocker", "carvedilol": "beta-blocker", "metoprolol": "beta-blocker", "nebivolol": "beta-blocker",
    "spironolactone": "aldosterone antagonist", "doxazosin": "alpha-blocker", "prazosin": "alpha-blocker",
    "methyldopa": "centrally acting", "hydralazine": "vasodilator",
}
BP_BRANDS = {
    "norvasc": "amlodipine", "pharmapress": "enalapril", "zestril": "lisinopril", "coversyl": "perindopril", "cozaar": "losartan",
    "tenormin": "atenolol", "concor": "bisoprolol", "natrilix": "indapamide", "aldactone": "spironolactone", "aldomet": "methyldopa",
    "ridaq": "hydrochlorothiazide",
}
# Prescribed almost only for blood pressure. The other classes also treat heart
# failure, angina, arrhythmia, kidney disease, prostate, acne or pregnancy.
BP_SPECIFIC = {"calcium-channel blocker", "thiazide diuretic"}
_BP_AGENT_RE = re.compile(r"\b(" + "|".join([*BP_LOWERING, *BP_BRANDS]) + r")", re.I)
_BP_ATC = ("C02", "C03", "C07", "C08", "C09")
_HYPERTENSION_ICD = re.compile(r"^I1[0-5]", re.I)
_HIGH_GLUCOSE_ICD = re.compile(r"^(R73|O24)", re.I)


def bp_medicine_match(name: str | None, atc: str | None = None) -> tuple[str, str] | None:
    m = _BP_AGENT_RE.search(name or "")
    if m:
        agent = BP_BRANDS.get(m.group(1).lower(), m.group(1).lower())
        return agent, BP_LOWERING[agent]
    if (atc or "").upper().startswith(_BP_ATC):
        return (name or "blood-pressure medicine").strip().lower(), f"ATC {atc.upper()[:3]}"
    return None


def is_antihypertensive(name: str | None, atc: str | None = None) -> bool:
    return bp_medicine_match(name, atc) is not None


def is_hypertension_code(code: str | None) -> bool:
    return bool(code) and bool(_HYPERTENSION_ICD.match(code.strip()))


def is_high_glucose_code(code: str | None) -> bool:
    """Raised glucose / pre-diabetes (R73) or diabetes in pregnancy (O24): 'ever had high blood sugar'."""
    return bool(code) and bool(_HIGH_GLUCOSE_ICD.match(code.strip()))


def _waist_points(waist: float, sex: str) -> int:
    low, high = (94, 102) if sex == "male" else (80, 88)
    return 0 if waist < low else 3 if waist <= high else 4


@dataclass(frozen=True)
class RiskScore:
    low: int                  # score if every unknown answer is the best case
    high: int                 # ... and the worst case
    items: list[dict]         # [{item, label, answer, points, max_points, source}]

    @property
    def complete(self) -> bool:
        return self.low == self.high

    @property
    def missing(self) -> list[str]:
        return [i["item"] for i in self.items if i["points"] is None]

    @staticmethod
    def band(score: int) -> tuple[str, str]:
        return next((name, odds) for upper, name, odds in FINDRISC_BANDS if score < upper)


def findrisc(r: RiskInputs) -> RiskScore | None:
    """FINDRISC as a range over unknown answers. None when age is unknown or under 18."""
    if r.age is None or r.age < 18:
        return None
    items = []

    def add(item, label, answer, points, max_points):
        items.append({"item": item, "label": label, "answer": answer, "points": points, "max_points": max_points,
                      "source": r.sources.get(item)})

    add("age", "Age", f"{r.age} years", 0 if r.age < 45 else 2 if r.age < 55 else 3 if r.age < 65 else 4, 4)
    add("bmi", "BMI", f"{r.bmi:.1f} kg/m²" if r.bmi else None, None if r.bmi is None else 0 if r.bmi < 25 else 1 if r.bmi <= 30 else 3, 3)
    if r.waist_cm is None:
        add("waist", "Waist circumference", None, None, 4)
    elif r.sex in ("male", "female"):
        add("waist", "Waist circumference", f"{r.waist_cm:.0f} cm", _waist_points(r.waist_cm, r.sex), 4)
    else:   # cut-offs are sex-specific; give the range between them
        pts = sorted({_waist_points(r.waist_cm, "male"), _waist_points(r.waist_cm, "female")})
        add("waist", "Waist circumference", f"{r.waist_cm:.0f} cm", pts[0] if len(pts) == 1 else None, 4)
    yn = lambda v: None if v is None else ("yes" if v else "no")  # noqa: E731
    add("activity", "30 min physical activity daily", yn(r.physically_active_daily),
        None if r.physically_active_daily is None else (0 if r.physically_active_daily else 2), 2)
    add("fruit_veg", "Vegetables or fruit every day", yn(r.daily_fruit_veg),
        None if r.daily_fruit_veg is None else (0 if r.daily_fruit_veg else 1), 1)
    add("bp_medicine", "Blood-pressure medicine", yn(r.bp_medicine), None if r.bp_medicine is None else (2 if r.bp_medicine else 0), 2)
    add("high_glucose", "Ever had high blood sugar", yn(r.history_high_glucose),
        None if r.history_high_glucose is None else (5 if r.history_high_glucose else 0), 5)
    fam = {"none": ("none", 0), "second_degree": ("grandparent, aunt, uncle or cousin", 3), "first_degree": ("parent, sibling or child", 5)}
    answer, pts = fam.get(r.family_history_diabetes, (None, None))
    add("family", "Family history of diabetes", answer, pts, 5)

    low = sum(i["points"] or 0 for i in items)
    high = sum(i["points"] if i["points"] is not None else i["max_points"] for i in items)
    return RiskScore(low=low, high=high, items=items)


def high_diabetes_risk(facts: Facts, now: datetime) -> Finding | None:
    if facts.risk is None or facts.known_diabetes or facts.medicines:
        return None
    recent_tests = [m for m in facts.measurements if m.at >= now - SCREEN_INTERVAL]
    if recent_tests:
        return None   # tested in the last year; the result rules handle abnormal values
    score = findrisc(facts.risk)
    if score is None or score.low < FINDRISC_FLAG_AT:
        return None

    name, odds = RiskScore.band(score.low)
    shown = f"{score.low}" if score.complete else f"at least {score.low}"
    summary = (f"FINDRISC diabetes risk score {shown} of 26 ({name} risk: {odds} develop type 2 diabetes within 10 years). "
               "No HbA1c or fasting glucose in the last 12 months; a screening test is suggested.")
    evidence = [{"kind": "risk_factor", "item": i["item"], "text": f"{i['label']}: {i['answer'] or 'not recorded'}",
                 "points": i["points"], "max_points": i["max_points"], "source": i["source"]} for i in score.items]
    return Finding(
        rule_id=RISK[0], rule_version=RISK[1], strength="very_high" if score.low >= 21 else "high",
        title="High diabetes risk, not tested in the last year", summary=summary, recommended_action="screening_test",
        evidence=evidence, latest_evidence_at=facts.risk.as_of or now,
    )


# --------------------------------------------------------- hypertension ---
# Office readings, adults (SA Hypertension Society 2014; WHO 2021 aligned).
# A day's value is the mean of that day's readings. Targets are for review.
BP_RAISED = (140, 90)
BP_SEVERE = (180, 110)
BP_TARGET = (140, 90)        # "at target" is below this
BP_LOOKBACK = timedelta(days=365)
BP_DIAGNOSIS_DAYS = 3        # the mean of the last three days decides

HTN_UNDIAGNOSED = ("hypertension_undiagnosed", 1)
HTN_UNCODED = ("hypertension_uncoded", 1)
HTN_ABOVE_TARGET = ("hypertension_above_target", 1)

_HYPERTENSION_TEXT = re.compile(r"(hypertensi|\bhtn\b|high\s+blood\s+pressure)", re.I)
_NOT_HYPERTENSION_TEXT = re.compile(
    r"(pulmonary|intracranial|portal|ocular|gestational|pregnan|eclampsia|white[- ]coat|no\s+hypertens|family\s+history)", re.I)
_PREGNANCY_ICD = re.compile(r"^(O\d|Z3[34])", re.I)


def is_hypertension_text(text: str | None) -> bool:
    return bool(text) and bool(_HYPERTENSION_TEXT.search(text)) and not _NOT_HYPERTENSION_TEXT.search(text)


def is_pregnancy_code(code: str | None) -> bool:
    """Pregnancy, childbirth and the puerperium (O00-O9A) or supervision of pregnancy (Z33-Z34)."""
    return bool(code) and bool(_PREGNANCY_ICD.match(code.strip()))


def bp_from_vitals(row: dict) -> BPReading | None:
    at = _parse_at(row.get("measured_datetime"))
    sys_, dia = _num(row.get("bp_systolic")), _num(row.get("bp_diastolic"))
    if at is None or sys_ is None or dia is None or not (60 <= sys_ <= 300 and 30 <= dia <= 200 and sys_ > dia):
        return None
    return BPReading(systolic=round(sys_), diastolic=round(dia), at=at, row_id=row["id"], source_document_id=row.get("source_document_id"))


def _at_or_above(bp: tuple[int, int], limit: tuple[int, int]) -> bool:
    return bp[0] >= limit[0] or bp[1] >= limit[1]


@dataclass(frozen=True)
class BPDay:
    readings: tuple[BPReading, ...]

    @property
    def bp(self) -> tuple[int, int]:
        n = len(self.readings)
        return round(sum(r.systolic for r in self.readings) / n), round(sum(r.diastolic for r in self.readings) / n)

    @property
    def at(self) -> datetime:
        return max(r.at for r in self.readings)

    @property
    def raised(self) -> bool:
        return _at_or_above(self.bp, BP_RAISED)

    @property
    def severe(self) -> bool:
        return _at_or_above(self.bp, BP_SEVERE)

    def describe(self) -> str:
        n = len(self.readings)
        return f"BP {self.bp[0]}/{self.bp[1]} ({self.at:%d %b %Y}{f', mean of {n} readings' if n > 1 else ''})"


def bp_days(readings: list[BPReading], now: datetime, lookback: timedelta) -> list[BPDay]:
    by_day: dict = {}
    for r in readings:
        if now - lookback <= r.at <= now + timedelta(days=1):
            by_day.setdefault(r.at.date(), []).append(r)
    return [BPDay(tuple(sorted(rs, key=lambda r: r.at))) for _, rs in sorted(by_day.items())]


def _mean_bp(days: list[BPDay]) -> tuple[int, int]:
    return round(sum(d.bp[0] for d in days) / len(days)), round(sum(d.bp[1] for d in days) / len(days))


def _bp_evidence(d: BPDay) -> dict:
    return {"kind": "bp", "systolic": d.bp[0], "diastolic": d.bp[1], "unit": "mmHg", "at": d.at.isoformat(), "table": "vitals",
            "row_id": d.readings[-1].row_id, "source_document_id": next((r.source_document_id for r in d.readings if r.source_document_id), None),
            "readings": len(d.readings), "abnormal": d.raised, "text": d.describe()}


def _med_evidence(meds: list[Medicine]) -> list[dict]:
    return [{"kind": "medicine", "text": f"{m.name} ({m.drug_class})", "table": m.table, "row_id": m.row_id,
             "at": m.at.isoformat() if m.at else None} for m in meds]


def _htn_applies(facts: Facts) -> bool:
    """Adult office thresholds only: not for children (centiles) or pregnancy (its own pathway)."""
    return not facts.pregnant and not (facts.age is not None and facts.age < 18)


def _current_bp_medicines(facts: Facts, now: datetime) -> list[Medicine]:
    return [m for m in facts.bp_medicines if m.at is None or m.at >= now - MEDICINE_LOOKBACK]


def undiagnosed_hypertension(facts: Facts, now: datetime) -> Finding | None:
    if facts.known_hypertension or _current_bp_medicines(facts, now) or not _htn_applies(facts):
        return None
    days = bp_days(facts.bp_readings, now, BP_LOOKBACK)
    raised = [d for d in days if d.raised]
    if not raised:
        return None
    latest, recent = days[-1], days[-BP_DIAGNOSIS_DAYS:]
    mean = _mean_bp(recent)
    tail = " No hypertension diagnosis or blood-pressure medicine is recorded."

    if latest.severe:
        strength, action, shown = "severe", "confirm_diagnosis", [latest]
        title = "Severely raised blood pressure, no hypertension recorded"
        summary = (f"{latest.describe()} is at or above {BP_SEVERE[0]}/{BP_SEVERE[1]}. At this level hypertension can be "
                   "diagnosed on one occasion, and the patient needs prompt assessment." + tail)
    elif len(raised) >= 2 and _at_or_above(mean, BP_RAISED):
        strength, action = "meets_criteria", "confirm_diagnosis"
        shown = sorted(set(raised[-BP_DIAGNOSIS_DAYS:]) | set(recent), key=lambda d: d.at)
        title = "Probable hypertension, not on the problem list"
        summary = (f"Blood pressure was raised on {len(raised)} days in the last 12 months, and the mean of the last "
                   f"{len(recent)} days is {mean[0]}/{mean[1]} (threshold {BP_RAISED[0]}/{BP_RAISED[1]})." + tail)
    elif latest.raised:
        strength, action = "single_raised", "repeat_bp"
        shown = [d for d in days if not d.raised][-2:] + [latest]
        title = "Raised blood pressure, hypertension not excluded"
        summary = (f"{latest.describe()} is at or above {BP_RAISED[0]}/{BP_RAISED[1]}. Hypertension is confirmed by raised "
                   "readings on separate days, so a repeat reading at another visit is suggested." + tail)
    else:
        return None   # the raised days are outweighed by later normal ones

    return Finding(
        rule_id=HTN_UNDIAGNOSED[0], rule_version=HTN_UNDIAGNOSED[1], strength=strength, title=title, summary=summary,
        recommended_action=action, evidence=[_bp_evidence(d) for d in shown], latest_evidence_at=max(d.at for d in shown),
    )


def uncoded_hypertension(facts: Facts, now: datetime) -> Finding | None:
    if facts.known_hypertension or not _htn_applies(facts):
        return None
    meds = _current_bp_medicines(facts, now)
    if not meds:
        return None
    raised = [d for d in bp_days(facts.bp_readings, now, LOOKBACK) if d.raised]
    if not raised and not any(m.drug_class in BP_SPECIFIC for m in meds):
        return None   # e.g. a beta-blocker alone may be for angina, arrhythmia or migraine

    names = sorted({m.name for m in meds})
    summary = (f"Prescribed {_join(names)} (blood-pressure lowering) but no hypertension diagnosis is coded. "
               "A coded diagnosis keeps the problem list accurate and is needed for chronic medicine "
               "(PMB Chronic Disease List) applications.")
    dated = [m.at for m in meds if m.at] + [d.at for d in raised[-2:]]
    return Finding(
        rule_id=HTN_UNCODED[0], rule_version=HTN_UNCODED[1], strength="on_treatment",
        title="On blood-pressure medicine, hypertension not on the problem list", summary=summary,
        recommended_action="add_to_problem_list", evidence=_med_evidence(meds) + [_bp_evidence(d) for d in raised[-2:]],
        latest_evidence_at=max(dated) if dated else now,
    )


def hypertension_above_target(facts: Facts, now: datetime) -> Finding | None:
    meds = _current_bp_medicines(facts, now)
    if not (facts.known_hypertension or meds) or not _htn_applies(facts):
        return None
    last = bp_days(facts.bp_readings, now, BP_LOOKBACK)[-2:]
    if len(last) < 2 or not all(_at_or_above(d.bp, BP_TARGET) for d in last):
        return None

    names = sorted({m.name for m in meds})
    treatment = f"On {_join(names)}." if names else "No blood-pressure medicine is recorded."
    summary = (f"The last two blood-pressure days, {last[0].describe()} and {last[1].describe()}, are both at or above the "
               f"target of below {BP_TARGET[0]}/{BP_TARGET[1]}. {treatment} A treatment review is suggested: adherence, "
               "dose, an added agent, or lifestyle.")
    return Finding(
        rule_id=HTN_ABOVE_TARGET[0], rule_version=HTN_ABOVE_TARGET[1], strength="severe" if last[-1].severe else "above_target",
        title="Blood pressure above target", summary=summary, recommended_action="review_treatment",
        evidence=[_bp_evidence(d) for d in last] + _med_evidence(meds), latest_evidence_at=last[-1].at,
    )


DIABETES_RULES = (undiagnosed_diabetes, uncoded_diabetes)
HYPERTENSION_RULES = (undiagnosed_hypertension, uncoded_hypertension, hypertension_above_target)


def family(rule_id: str) -> str:
    """'diabetes' | 'hypertension': rule ids are prefixed with the condition."""
    return rule_id.split("_", 1)[0]


def evaluate(facts: Facts, now: datetime) -> list[Finding]:
    findings = [f for rule in DIABETES_RULES if (f := rule(facts, now)) is not None]
    if not findings and (risk := high_diabetes_risk(facts, now)) is not None:
        findings.append(risk)   # risk only matters when there is nothing more definite about diabetes
    findings += [f for rule in HYPERTENSION_RULES if (f := rule(facts, now)) is not None]
    return findings


def _join(items) -> str:
    items = list(items)
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]
