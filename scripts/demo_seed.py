#!/usr/bin/env python
"""Stand up the hospital demo, end to end, in one command.

    export DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:54322/postgres
    ./.venv/bin/python scripts/demo_seed.py

What it builds — the Clinix pilot story in miniature:
  * the healthcare pack loaded, tables generated with RLS + PII masking
  * three wards with beds, and SIX patients admitted through a real HL7 ADT
    feed (the same pipeline a hospital's PAS would drive) — including one
    ward transfer and two discharges
  * prescribing gated: two proposals awaiting a pharmacist, one already
    approved so the audit trail has history
  * three users whose roles ARE the demo:
        clerk       no roles        sees operations, no personal data
        dr.mbeki    clinician+PII   proposes prescriptions
        dr.pillay   pharmacist+PII  approves them
    password for all three: demo-password

Idempotent-ish by reset: it WIPES demo data and rebuilds, so re-running gives a
clean stage every practice run. `--sync-again` skips the reset and re-runs the
ADT sync only — the idempotency beat for a technical audience (read N,
unchanged N, nothing duplicated).

The walkthrough that goes with this is DEMO.md.
"""

import argparse
import os
import pathlib
import sys
import tempfile
import urllib.parse

import psycopg
from psycopg.rows import dict_row

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import packs.healthcare.functions  # noqa: F401,E402  registers 'prescribe'
from ontology_engine import auth, proposals  # noqa: E402
from ontology_engine.generator import apply_plan, build_plan  # noqa: E402
from ontology_engine.ingest import sync  # noqa: E402
from packs.healthcare import pack  # noqa: E402

# The demo lives in ITS OWN DATABASE — the same isolation a client tenant gets.
# The test suite (which the verify gate runs after every working session)
# truncates users and demo tables in the default database, so sharing it meant
# the demo stage silently died every time verification ran. Separate database,
# problem structurally gone.
ADMIN_URL = os.environ.get("DATABASE_URL",
                           "postgresql://postgres:postgres@127.0.0.1:54322/postgres")
DEMO_DB = os.environ.get("OE_DEMO_DB", "progno_demo")


def demo_url() -> str:
    parts = urllib.parse.urlsplit(ADMIN_URL)
    return urllib.parse.urlunsplit(parts._replace(path=f"/{DEMO_DB}"))


def ensure_demo_database():
    with psycopg.connect(ADMIN_URL, autocommit=True, row_factory=dict_row) as admin:
        exists = admin.execute("SELECT 1 FROM pg_database WHERE datname = %s",
                               (DEMO_DB,)).fetchone()
        if not exists:
            admin.execute(f'CREATE DATABASE "{DEMO_DB}"')
            print(f"   created demo database {DEMO_DB!r}")


PASSWORD = "demo-password"

WARDS = [  # (code, name, discipline, bed_capacity, beds)
    ("WARD3", "Surgical Ward 3", "SUR", 24, ["301A", "301B", "302A", "302B"]),
    ("ICU",   "Intensive Care",  "CRIT", 8, ["ICU1", "ICU2", "ICU3"]),
    ("MAT",   "Maternity",       "OBS", 20, ["M01", "M02", "M03"]),
]

USERS = [  # (username, roles)
    ("clerk",     []),
    ("dr.mbeki",  ["clinician", auth.PII_ROLE]),
    ("dr.pillay", ["pharmacist", auth.PII_ROLE]),
    # the theatre demo's two hands: the clerk proposes, the matron approves
    ("clerk.sithole", []),
    ("matron",    ["theatre_matron", "approver"]),
]


def msh(event, control, when):
    return f"MSH|^~\\&|PAS|CLINIX|ONTOLOGY|PROGNOLABS|{when}||{event}|{control}|P|2.5"


def pv1(fields):
    parts = ["PV1"] + [""] * max(fields)
    for index, value in fields.items():
        parts[index] = value
    return "|".join(parts)


def adt_messages(include_day2: bool = True) -> str:
    """Two 'days' of feed. Day 1: six admissions — V1003 is in WARD3. Day 2:
    V1003 transfers to ICU and two patients discharge. Staging them lets the
    demo SHOW the movement happening instead of narrating invisible history."""
    patients = [
        # (file_no, surname, given, dob, sex, sa_id)
        ("MP-1001", "DLAMINI", "JANE",    "19750314", "F", "7503145012087"),
        ("MP-1002", "NCUBE",   "SIPHO",   "19801102", "M", "8011025800083"),
        ("MP-1003", "VAN WYK", "ANNELIE", "19920412", "F", "9204120450816"),
        ("MP-1004", "KHUMALO", "THABO",   "19680723", "M", "6807235123086"),
        ("MP-1005", "ADAMS",   "RUSHDA",  "19880229", "F", ""),
        ("MP-1006", "MOKOENA", "LERATO",  "19951130", "F", "9511300233083"),
    ]

    def pid(p):
        f, sur, giv, dob, sex, said = p
        return f"PID|1||{f}^^^CLINIX^MR||{sur}^{giv}||{dob}|{sex}|||||||||||{said}"

    def admit(ctrl, p, visit, loc, atype, disc, when):
        return "\r".join([msh("ADT^A01", ctrl, when), pid(p),
                          pv1({1: "1", 2: "I", 3: loc, 4: atype, 10: disc,
                               19: visit, 44: when})]) + "\r"

    m = []
    m.append(admit("D01", patients[0], "V1001", "WARD3^301^301A", "R", "SUR", "20260803073000"))
    m.append(admit("D02", patients[1], "V1002", "WARD3^301^301B", "E", "SUR", "20260804101500"))
    m.append(admit("D03", patients[2], "V1003", "WARD3^302^302A", "E", "SUR", "20260805221000"))
    m.append(admit("D04", patients[3], "V1004", "ICU^1^ICU1",     "E", "CRIT", "20260806031500"))
    m.append(admit("D05", patients[4], "V1005", "MAT^1^M01",      "R", "OBS", "20260807064500"))
    m.append(admit("D06", patients[5], "V1006", "MAT^1^M02",      "E", "OBS", "20260809183000"))
    if not include_day2:
        return "".join(m)
    # DAY 2 — V1003 deteriorates: transfer WARD3 -> ICU (the live beat)
    m.append("\r".join([msh("ADT^A02", "D07", "20260807091500"), pid(patients[2]),
                        pv1({1: "1", 2: "I", 3: "ICU^2^ICU2", 4: "E", 10: "CRIT",
                             19: "V1003"})]) + "\r")
    # two discharges home
    m.append("\r".join([msh("ADT^A03", "D08", "20260808110000"), pid(patients[0]),
                        pv1({1: "1", 2: "I", 3: "WARD3^301^301A", 10: "SUR",
                             19: "V1001", 36: "01", 45: "20260808110000"})]) + "\r")
    m.append("\r".join([msh("ADT^A03", "D09", "20260810093000"), pid(patients[4]),
                        pv1({1: "1", 2: "I", 3: "MAT^1^M01", 10: "OBS",
                             19: "V1005", 36: "01", 45: "20260810093000"})]) + "\r")
    return "".join(m)


HL7_PATH = pathlib.Path(tempfile.gettempdir()) / "progno_demo_adt.hl7"


def reset(conn):
    # Drop whatever the generator registered — a hand-list rots the moment a
    # pack declares a new type (it did: the theatre tables).
    for r in conn.execute("SELECT backing_table FROM generated_table").fetchall():
        conn.execute(f'DROP TABLE IF EXISTS "{r["backing_table"]}" CASCADE')
    for table in ("prescription", "encounter", "bed", "ward", "patient",
                  "theatre_case", "theatre"):
        conn.execute(f'DROP TABLE IF EXISTS "{table}" CASCADE')
    conn.execute("TRUNCATE proposal, audit_log, ingest_record, ingest_reject, ingest_run, "
                 "source_mapping, source_system, generated_table, schema_migration CASCADE")
    conn.execute("DELETE FROM view_type")
    conn.execute("DELETE FROM link_type")
    conn.execute("DELETE FROM property")
    conn.execute("DELETE FROM object_type")
    conn.execute("TRUNCATE app_user, user_role, row_scope_grant CASCADE")


def seed_reference(conn):
    for code, name, discipline, capacity, beds in WARDS:
        ward = conn.execute(
            "INSERT INTO ward (ward_code, name, discipline, bed_capacity) "
            "VALUES (%s,%s,%s,%s) RETURNING id", (code, name, discipline, capacity),
        ).fetchone()["id"]
        for bed in beds:
            conn.execute("INSERT INTO bed (bed_number, ward_id, active) VALUES (%s,%s,true)",
                         (bed, ward))


def install_and_sync(conn, include_day2=True):
    HL7_PATH.write_text(adt_messages(include_day2))
    pack.install_adt_source(conn, "clinix_pas", {"path": str(HL7_PATH)})
    for feed in ("patients", "encounters"):
        counts = sync(conn, "clinix_pas", feed)["counts"]
        print(f"   sync {feed:11}: {counts}")


def seed_users(conn):
    for username, roles in USERS:
        conn.execute("INSERT INTO app_user (username) VALUES (%s) ON CONFLICT DO NOTHING",
                     (username,))
        auth.set_password(conn, username, PASSWORD)
        for role in roles:
            conn.execute("INSERT INTO user_role (username, role) VALUES (%s,%s) "
                         "ON CONFLICT DO NOTHING", (username, role))


def seed_governance(conn):
    """Prescribing becomes a gated clinical decision, with history."""
    conn.execute("UPDATE action_type SET requires_approval=true, approver_role='pharmacist', "
                 "proposer_role='clinician' WHERE api_name='prescribe'")
    pts = {r["file_number"]: str(r["id"])
           for r in conn.execute("SELECT id, file_number FROM patient").fetchall()}

    done = proposals.propose(conn, "prescribe", {
        "patient_id": pts["MP-1004"], "icd10_code": "I10",
        "drug_text": "Panado", "quantity": 30}, "dr.mbeki")
    proposals.approve(conn, done, "dr.pillay")

    for file_no, icd, drug in (("MP-1002", "E11.9", "Panado"),
                               ("MP-1003", "I10", "Adco-Dol")):
        proposals.propose(conn, "prescribe", {
            "patient_id": pts[file_no], "icd10_code": icd,
            "drug_text": drug, "quantity": 14}, "dr.mbeki")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--sync-again", action="store_true",
                   help="no reset; re-run the ADT sync to show idempotency")
    p.add_argument("--day1", action="store_true",
                   help="seed the stage with the ADMISSIONS only — V1003 sits in "
                        "WARD3, nobody discharged. The demo then runs --day2 live.")
    p.add_argument("--day2", action="store_true",
                   help="no reset: tonight's feed arrives — the transfer and two "
                        "discharges. Refresh the console and V1003 has moved to ICU.")
    args = p.parse_args()

    ensure_demo_database()
    conn = psycopg.connect(demo_url(), autocommit=True, row_factory=dict_row)

    if args.sync_again:
        print("Re-running the ADT feed (no reset):")
        for feed in ("patients", "encounters"):
            counts = sync(conn, "clinix_pas", feed)["counts"]
            print(f"   sync {feed:11}: {counts}")
        print("   nothing duplicated — the natural key converges.")
        return

    if args.day2:
        # Guard: firing day 2 onto a stage that is ALREADY at day 2 gives the
        # presenter no visible change and flip-flopping counts — the exact way
        # a live demo fizzles. Refuse loudly instead.
        stage = conn.execute("SELECT to_regclass('public.encounter') IS NOT NULL AS ok").fetchone()
        if not stage["ok"]:
            raise SystemExit("no stage found — run --day1 first")
        spoiled = conn.execute(
            "SELECT discharged_at IS NOT NULL AS d FROM encounter "
            "WHERE encounter_number = 'V1001'").fetchone()
        if spoiled and spoiled["d"]:
            raise SystemExit(
                "the stage is ALREADY at day 2 (V1001 is discharged, V1003 in ICU).\n"
                "For the live moment: run --day1, restart the server, then --day2.")
        # Launch this BEFORE the demo starts; it waits so the mid-demo action
        # is one keypress in a window that's already open. (Non-interactive
        # runs — pipes, scripts — skip the pause.)
        if sys.stdin.isatty():
            input("Ready. Press Enter when the room is watching, to deliver "
                  "tonight's feed ▶ ")
        print("Tonight's feed arrives (transfer + two discharges):")
        HL7_PATH.write_text(adt_messages(include_day2=True))
        for feed in ("patients", "encounters"):
            counts = sync(conn, "clinix_pas", feed)["counts"]
            print(f"   sync {feed:11}: {counts}")
        print("   refresh the console: V1003 is now in ICU; V1001 and V1005 are discharged.")
        return

    print("Building the demo stage:")
    # Fixtures first: on a freshly created demo database there is nothing to
    # reset yet, and the fixtures are idempotent either way.
    conn.execute(open(ROOT / "db" / "fixtures.sql").read())
    reset(conn)
    pack.load(conn)
    apply_plan(conn, build_plan(conn))
    print("   pack loaded, tables generated (RLS + masking applied)")
    seed_reference(conn)
    seed_users(conn)
    install_and_sync(conn, include_day2=not args.day1)

    # The theatre story: three weeks of engine-driven history with its planted
    # truths (contested slot free, the bump in the audit trail, T3's idle
    # Tuesdays), plus the at-risk forward week. Sign in as clerk.sithole /
    # matron and open the theatre_board view.
    from packs.healthcare import theatre_synthetic
    outcome = theatre_synthetic.seed(conn)
    print(f"   theatre story: {outcome}")
    seed_governance(conn)

    pending = conn.execute(
        "SELECT count(*) AS n FROM proposal WHERE status='pending'").fetchone()["n"]
    print(f"   proposals pending: {pending}   audit rows: "
          f"{conn.execute('SELECT count(*) AS n FROM audit_log').fetchone()['n']}")
    print(f"""
✅ demo ready.  (database: {DEMO_DB} — tests never touch it)

   users (password: {PASSWORD})
     clerk       operations view — no personal data
     dr.mbeki    clinician — proposes
     dr.pillay   pharmacist — approves

   serve it:
     export DATABASE_URL={demo_url()}
     export OE_JWT_SECRET=demo-secret OE_PACKS=packs.healthcare.functions
     ./.venv/bin/python -m uvicorn ontology_engine.runtime.app:app --port 8077

   console:  http://127.0.0.1:8077/console
   script:   DEMO.md
""")


if __name__ == "__main__":
    main()
