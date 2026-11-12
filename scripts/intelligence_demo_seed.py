#!/usr/bin/env python
"""Stand up the intelligence-layer demo (the twin and Patient insights) in one command.

    export DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:54322/postgres
    ./.venv/bin/python scripts/intelligence_demo_seed.py

Everything is synthetic. It builds, in its own database (`twin_demo`):

  * Demo Hospital: three wards and about seven months of admissions, transfers
    and discharges that END TODAY, delivered through the HL7 ADT feed, so the
    Operational twin (Tools, then Operational twin) has a history to play
    forward. No bed numbers are recorded on the wards: the presenter types
    them, and the assistant asks for them instead of guessing.
  * Thandi Dlamini's chart, pushed as SurgiScan's own FHIR export: blood
    pressure over the past year, smoking status, BMI, an HbA1c with no
    diabetes diagnosis, two SurgiScan flags, and a chest X-ray with the AI's
    ranking of all 14 findings beside the doctor's reading. This is what
    Patient insights shows (Tools, then Patient insights).
  * Two logins with the same password:
        demo        a manager: wards and counts, no personal data
        clinician   cleared for personal data: the patient screens

It WIPES the demo database and rebuilds it, so re-run it before every demo:
the dates are relative to today and the risk rules look back from now.

`scripts/demo_seed.py` is a different stage (the Clinix ADT and theatre
walkthrough in DEMO.md); the two do not share a database.
"""

import copy
import datetime as dt
import json
import os
import pathlib
import random
import sys

import psycopg
from psycopg.rows import dict_row

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
os.environ.setdefault("OE_DEMO_DB", "twin_demo")

import demo_seed  # noqa: E402  the shared reset and demo-database helpers
from ontology_engine import auth  # noqa: E402
from ontology_engine.generator import apply_plan, build_plan  # noqa: E402
from ontology_engine.ingest.push import push  # noqa: E402
from packs.healthcare import adt_synthetic, clinical, imaging, pack, patient_risk  # noqa: E402
from packs.healthcare import occupancy as occ  # noqa: E402
from packs.healthcare.rules import flags  # noqa: E402
from packs.healthcare.rules.compare import compare  # noqa: E402

PASSWORD = os.environ.get("OE_DEMO_PASSWORD", "orbit-battery-9-staple")
USERS = [("demo", []), ("clinician", ["clinician", auth.PII_ROLE])]
WEEKS = 30                        # the twin trains on the last 180 days by default
PEOPLE = 150                      # inpatients, readmitted in turn: a patient list one page long
NOW = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)

WARDS = {  # code: (name, discipline, HL7 discipline code)
    "SURG3": ("Surgical 3", "Surgery", "SUR"),
    "ICU": ("Intensive care", "Critical care", "CRIT"),
    "MED1": ("Medical 1", "Medicine", "MED"),
}
SURNAMES = ("NKOSI", "MOLEFE", "NAIDOO", "BOTHA", "MAHLANGU", "PETERSEN", "ZULU", "SITHOLE",
            "VAN DER MERWE", "MOKOENA", "KHUMALO", "PILLAY", "NDLOVU", "JACOBS", "TSHABALALA")
GIVEN = (("SIPHO", "M"), ("THABO", "M"), ("JOHAN", "M"), ("BONGANI", "M"), ("RIAAN", "M"),
         ("KAGISO", "M"), ("NOMSA", "F"), ("LERATO", "F"), ("ANNELIE", "F"), ("PRIYA", "F"),
         ("ZANELE", "F"), ("FATIMA", "F"))


# ── Demo Hospital: ward history through the ADT feed ─────────────────────────
def hl7_time(when):
    return when.strftime("%Y%m%d%H%M%S")


def ward_history():
    """The planted-truth generator's history, moved so it ends now. Events
    still in the future are dropped, which leaves today's patients in their
    beds. The two encounters planted to test feed faults (one never closed,
    one recorded late) are left out: here they would only puzzle the room."""
    start = (NOW.replace(tzinfo=None, hour=0, minute=0, second=0)
             - dt.timedelta(weeks=WEEKS))
    events, _ = adt_synthetic.generate(start=start, weeks=WEEKS + 1)
    now = NOW.replace(tzinfo=None)
    return [e for e in events
            if e.occurred_at <= now and e.encounter not in ("E-UNCLOSED", "E-LATE")]


def adt_messages(events):
    """One HL7 document per pass: admissions, then each round of transfers,
    then discharges. A transfer is only visible to the twin as a new version
    of the encounter, so it has to arrive after the admission it moves."""
    rng = random.Random(11)
    pool, person_of, ward_now, transfers_seen = [], {}, {}, {}
    passes = {}
    for n in range(1, PEOPLE + 1):
        given, sex = rng.choice(GIVEN)
        born = dt.date(1940 + rng.randrange(65), 1 + rng.randrange(12), 1 + rng.randrange(28))
        pool.append(f"PID|1||DH-{n:05d}^^^DEMOHOSP^MR||{rng.choice(SURNAMES)}^{given}"
                    f"||{born:%Y%m%d}|{sex}")

    def pid(encounter):
        # Taken in turn, so nobody is admitted again while still in a bed.
        if encounter not in person_of:
            person_of[encounter] = pool[len(person_of) % PEOPLE]
        return person_of[encounter]

    for i, e in enumerate(sorted(events, key=lambda e: (e.occurred_at, e.kind != occ.ADMIT))):
        when, control = hl7_time(e.occurred_at), f"T{i:06d}"
        if e.kind == occ.ADMIT:
            ward_now[e.encounter] = e.ward
            fields = {1: "1", 2: "I", 3: f"{e.ward}^^", 4: "E" if e.admission_type == "emergency" else "R",
                      10: WARDS[e.ward][2], 19: e.encounter, 44: when}
            event, key = "ADT^A01", (0, 0)
        elif e.kind == occ.TRANSFER:
            ward_now[e.encounter] = e.ward
            transfers_seen[e.encounter] = transfers_seen.get(e.encounter, 0) + 1
            fields = {1: "1", 2: "I", 3: f"{e.ward}^^", 10: WARDS[e.ward][2], 19: e.encounter}
            event, key = "ADT^A02", (1, transfers_seen[e.encounter])
        else:
            ward = ward_now[e.encounter]
            fields = {1: "1", 2: "I", 3: f"{ward}^^", 10: WARDS[ward][2], 19: e.encounter,
                      36: "01", 45: when}
            event, key = "ADT^A03", (2, 0)
        passes.setdefault(key, []).append(
            "\r".join([demo_seed.msh(event, control, when), pid(e.encounter), demo_seed.pv1(fields)]) + "\r")
    return ["".join(passes[k]) for k in sorted(passes)]


def seed_hospital(conn):
    for code, (name, discipline, _) in WARDS.items():
        conn.execute("INSERT INTO ward (ward_code, name, discipline) VALUES (%s,%s,%s)",
                     (code, name, discipline))
    pack.install_adt_source(conn, "demo_hospital_pas", {})
    events = ward_history()
    for document in adt_messages(events):
        report = push(conn, "demo_hospital_pas", document)
        rejected = sum(r["counts"].get("rejected", 0) for r in report.values())
        if rejected:
            raise SystemExit(f"the ADT feed rejected {rejected} records: {report}")
    return events


# ── Thandi: SurgiScan's FHIR export, re-dated to the last year ───────────────
PATIENT = "Patient/11111111-1111-4111-8111-111111111111"
AI_REPORT = "88888888-8888-4888-8888-888888888882"
FIXTURES = ROOT / "tests" / "fixtures"
# How often each finding appears among the model's validation X-rays
# (diagnosis-service weights/densenet121_nih14_v21.calibration.json), and the
# chance the AI gives it on this synthetic film.
AI_FINDINGS = {  # finding: (usual rate, chance on this film)
    "Cardiomegaly": (0.0201, 0.34), "Effusion": (0.0987, 0.59), "Atelectasis": (0.1013, 0.22),
    "Edema": (0.0140, 0.03), "Consolidation": (0.0293, 0.05), "Infiltration": (0.1530, 0.21),
    "Pneumonia": (0.0106, 0.012), "Mass": (0.0462, 0.04), "Pleural_Thickening": (0.0295, 0.02),
    "Nodule": (0.0528, 0.03), "Pneumothorax": (0.0278, 0.01), "Emphysema": (0.0118, 0.005),
    "Fibrosis": (0.0159, 0.006), "Hernia": (0.0022, 0.001),
}
MODEL_VERSION = "densenet121-nih14-v21"


def ago(days, hours=0):
    return (NOW - dt.timedelta(days=days, hours=hours)).isoformat()


def entry(resource):
    return {"resource": resource,
            "request": {"method": "PUT", "url": f"{resource['resourceType']}/{resource['id']}"}}


def observation(rid, days, loinc, text, category="vital-signs", **value):
    return entry({"resourceType": "Observation", "id": rid, "status": "final",
                  "subject": {"reference": PATIENT}, "effectiveDateTime": ago(days),
                  "category": [{"coding": [{"code": category}]}],
                  "code": {"coding": [{"system": "http://loinc.org", "code": loinc}], "text": text},
                  **value})


def blood_pressure(rid, days, systolic, diastolic):
    part = lambda code, v: {"code": {"coding": [{"system": "http://loinc.org", "code": code}]},  # noqa: E731
                            "valueQuantity": {"value": v, "unit": "mm[Hg]"}}
    return observation(rid, days, "85354-9", "Blood pressure",
                       component=[part("8480-6", systolic), part("8462-4", diastolic)])


def chart_entries():
    """Her chart and SurgiScan's two flags, every clinical date 20 days ago,
    then the history the risk card draws: BP rising over a year (the latest
    two average 153), smoking recorded ten months ago, BMI 31.6 then 33.4."""
    doc = json.loads((FIXTURES / "surgiscan_flags_bundle.json").read_text())
    out = []
    for e in doc["entry"]:
        r = e["resource"]
        for key in ("effectiveDateTime", "onsetDateTime", "recordedDate"):
            if key in r:
                r[key] = ago(20)
        if r["resourceType"] == "Encounter":
            r["period"]["start"] = ago(20)
        if r["resourceType"] == "Flag":          # raised 20 days ago; the dismissed one closed a day later
            closed = "end" in r["period"]
            r["period"] = {"start": ago(20), **({"end": ago(19)} if closed else {})}
        if r["id"].endswith("-smoking-status"):
            r["effectiveDateTime"] = ago(300)
        out.append(e)
    out += [blood_pressure(f"demo-bp-{d}", d, s, dia)
            for d, s, dia in ((330, 136, 86), (240, 142, 90), (150, 146, 92), (80, 150, 94), (5, 156, 98))]
    out += [observation(f"demo-bmi-{d}", d, "39156-5", "Body mass index",
                        valueQuantity={"value": v, "unit": "kg/m2"})
            for d, v in ((340, 31.6), (20, 33.4))]
    return out


def imaging_entries():
    """The chest X-ray from SurgiScan's imaging export, moved to twelve days
    ago, with the AI's read replaced by a full ranking of all 14 findings."""
    doc = json.loads((FIXTURES / "surgiscan_imaging_bundle.json").read_text())
    shift = (NOW - dt.timedelta(days=12)).replace(hour=9, minute=0, second=0) - dt.datetime(
        2026, 10, 20, 9, 0, tzinfo=dt.timezone.utc)
    moved = lambda text: (dt.datetime.fromisoformat(text) + shift).isoformat()  # noqa: E731
    kept = [e for e in doc["entry"]
            if e["resource"]["resourceType"] in ("ImagingStudy", "DiagnosticReport")
            or e["resource"]["id"].startswith("88888888-8888-4888-8888-888888888884-")]
    template = next(e for e in doc["entry"] if e["resource"]["id"] == f"{AI_REPORT}-Effusion")
    out = []
    for e in kept:
        r = e["resource"]
        for key in ("effectiveDateTime", "started"):
            if key in r:
                r[key] = moved(r[key])
        if r["id"] == AI_REPORT:
            ranked = sorted(AI_FINDINGS.items(), key=lambda kv: -kv[1][1] / kv[1][0])
            r["code"]["coding"][0]["version"] = MODEL_VERSION
            r["result"] = [{"reference": f"Observation/{AI_REPORT}-{name}"} for name in AI_FINDINGS]
            r["conclusion"] = (
                "Ranked, not flagged. Furthest above the usual rate: "
                + "; ".join(f"{name.replace('_', ' ')} {chance:.0%} ({chance / usual:.1f}× usual)"
                            for name, (usual, chance) in ranked[:3])
                + ". This AI cannot confirm a normal X-ray or rule out disease.")
        out.append(e)
    at = next(e["resource"]["effectiveDateTime"] for e in out if e["resource"]["id"] == AI_REPORT)
    for name, (usual, chance) in AI_FINDINGS.items():
        finding = copy.deepcopy(template)
        r = finding["resource"]
        r["id"] = f"{AI_REPORT}-{name}"
        r["effectiveDateTime"] = at
        r["code"]["coding"][0].update(code=name, display=name.replace("_", " "))
        r["valueQuantity"] = {"value": chance}
        r["referenceRange"][0]["high"]["value"] = usual
        finding["request"]["url"] = f"Observation/{r['id']}"
        finding.pop("fullUrl", None)
        out.append(finding)
    return out


def seed_thandi(conn):
    clinical.install_fhir_source(conn, "surgiscan", {})
    bundle = {"resourceType": "Bundle", "type": "transaction",
              "entry": chart_entries() + imaging_entries()}
    report = push(conn, "surgiscan", json.dumps(bundle))
    rejected = {feed: r["counts"]["rejected"] for feed, r in report.items() if r["counts"].get("rejected")}
    if rejected:
        raise SystemExit(f"SurgiScan's export was rejected in part: {rejected}")
    flags.evaluate_changed(conn)
    return str(conn.execute(
        "SELECT id FROM patient WHERE source_ref = %s", (PATIENT.split("/")[1],)).fetchone()["id"])


def seed_users(conn):
    for username, roles in USERS:
        conn.execute("INSERT INTO app_user (username) VALUES (%s) ON CONFLICT DO NOTHING", (username,))
        auth.set_password(conn, username, PASSWORD)
        for role in roles:
            conn.execute("INSERT INTO user_role (username, role) VALUES (%s,%s) "
                         "ON CONFLICT DO NOTHING", (username, role))


def main():
    demo_seed.ensure_demo_database()
    url = demo_seed.demo_url()
    conn = psycopg.connect(url, autocommit=True, row_factory=dict_row)
    print(f"Building the intelligence demo in {demo_seed.DEMO_DB!r}:")
    conn.execute((ROOT / "db" / "fixtures.sql").read_text())
    demo_seed.reset(conn)
    conn.execute("DELETE FROM evaluation_cursor")
    pack.load(conn)
    apply_plan(conn, build_plan(conn), allow_backfill=True)
    seed_users(conn)

    events = seed_hospital(conn)
    in_beds = {r["ward_code"]: r["n"] for r in conn.execute(
        "SELECT w.ward_code, count(*) AS n FROM encounter e JOIN ward w ON w.id = e.ward_id "
        "WHERE e.discharged_at IS NULL GROUP BY 1 ORDER BY 1").fetchall()}
    print(f"   Demo Hospital: {sum(e.kind == occ.ADMIT for e in events)} admissions over "
          f"{WEEKS} weeks, ending today; in beds now: {in_beds}")

    thandi = seed_thandi(conn)
    risk = patient_risk.assess(conn, thandi, now=NOW)
    whatif = patient_risk.assess(conn, thandi, now=NOW, what_if={"smoker": False, "sbp": 130})
    [study] = imaging.patient_imaging(conn, thandi)["studies"]
    comparison = study["images"][0]["comparison"]
    print(f"   Thandi Dlamini: 10-year risk {risk['risk']['percent']}% "
          f"(stops smoking and BP 130: {whatif['what_if']['risk']['percent']}%)")
    print(f"   her chest X-ray: the doctor found "
          + ", ".join(f"{f['finding']} (AI ranked it {f['rank']} of {comparison['of']})"
                      for f in comparison["doctor_found"])
          + f"; not looked for by the AI: {', '.join(comparison['not_looked_for_by_ai'])}")
    print(f"   flags, engine beside SurgiScan: {json.dumps(compare(conn))}")
    print(f"""
✅ intelligence demo ready.  (database: {demo_seed.DEMO_DB})

   logins (password: {PASSWORD})
     demo        manager: wards and counts, no personal data
     clinician   cleared: Patient insights

   serve it:
     export DATABASE_URL={url}
     export OE_JWT_SECRET=intelligence-demo-secret-of-32-bytes-or-more
     export OE_PACKS=packs.healthcare.functions,packs.healthcare.api
     ./.venv/bin/python -m uvicorn ontology_engine.runtime.app:app --port 18800

   console:           http://127.0.0.1:18800/console
   Operational twin:  http://127.0.0.1:18800/twin/      (Medical 1; type the beds, e.g. 6 against 10)
   Patient insights:  http://127.0.0.1:18800/insights/?patient={thandi}
""")


if __name__ == "__main__":
    main()
