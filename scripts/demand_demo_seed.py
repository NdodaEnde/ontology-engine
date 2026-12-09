"""Seed the district demand demo: four SYNTHETIC OR Tambo projects, three BOQs,
their MTEF allocations, and three users, in a database of its own.

    ./.venv/bin/python scripts/demand_demo_seed.py

Every run starts clean: the demo database is dropped and rebuilt, so a
rehearsal that confirmed half the review queue does not spoil the next one.
Nothing here is client data; the BOQs are the prototype's synthetic samples.

Users (password for all: demo-password):
    analyst    no roles: browses, confirms lines, proposes changes
    qs         quantity_surveyor: approves a reclassification
    director   infrastructure_director: approves a stage move
"""

import csv
import os
import pathlib
import sys
import tempfile
import urllib.parse

import psycopg
from psycopg.rows import dict_row

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import packs.infrastructure_demand.functions  # noqa: F401,E402  registers the actions
from ontology_engine import auth  # noqa: E402
from ontology_engine.generator import apply_plan, build_plan  # noqa: E402
from ontology_engine.ingest import sync  # noqa: E402
from packs.infrastructure_demand import pack  # noqa: E402
from packs.infrastructure_demand.functions import classify_pending_lines  # noqa: E402

ADMIN_URL = os.environ.get("DATABASE_URL", "postgresql://postgres:postgres@127.0.0.1:54322/postgres")
DEMO_DB = os.environ.get("OE_DEMAND_DEMO_DB", "ddi_demo")
SAMPLES = ROOT / "packs" / "infrastructure_demand" / "data" / "samples"
PASSWORD = "demo-password"

MUNICIPALITIES = [("EC154", "Port St Johns LM"), ("EC155", "Nyandeni LM"),
                  ("EC156", "Mhlontlo LM"), ("EC157", "King Sabata Dalindyebo LM")]

PROJECTS = [  # register row, BOQ file or None, {FY: allocation}
    ({"ProjectRef": "SYN-W-001", "Name": "SYNTHETIC Ward 14 village water reticulation phase 2",
      "MDBCode": "EC156", "ProjectType": "water_reticulation", "ImplementingAgent": "OR Tambo DM",
      "FundingSource": "MIG", "Stage": "approved", "StartDate": "2027-07-01", "EndDate": "2028-08-31"},
     "SYNTHETIC_water_reticulation_ward14.xlsx", {"2027/28": 11_000_000, "2028/29": 2_500_000}),
    ({"ProjectRef": "SYN-R-002", "Name": "SYNTHETIC Access road upgrade (8.5 km gravel)",
      "MDBCode": "EC155", "ProjectType": "gravel_road", "ImplementingAgent": "Nyandeni LM",
      "FundingSource": "MIG", "Stage": "tendered", "StartDate": "2027-10-01", "EndDate": "2028-06-30"},
     "SYNTHETIC_gravel_access_road.xlsx", {"2027/28": 9_500_000}),
    ({"ProjectRef": "SYN-S-003", "Name": "SYNTHETIC Village school 4-classroom block and ablutions",
      "MDBCode": "EC157", "ProjectType": "school_building", "ImplementingAgent": "EC Department of Education",
      "FundingSource": "Provincial (EIG)", "Stage": "awarded", "StartDate": "2028-01-15", "EndDate": "2028-12-15"},
     "SYNTHETIC_classroom_block.xlsx", {"2027/28": 1_200_000, "2028/29": 3_800_000}),
    ({"ProjectRef": "SYN-B-004", "Name": "SYNTHETIC Regional bulk water scheme phase 3 (no BOQ yet)",
      "MDBCode": "EC154", "ProjectType": "bulk_water", "ImplementingAgent": "OR Tambo DM",
      "FundingSource": "RBIG", "Stage": "planned", "StartDate": "2028-07-01", "EndDate": "2030-06-30"},
     None, {"2028/29": 40_000_000, "2029/30": 65_000_000}),
]

USERS = [("analyst", []), ("qs", ["quantity_surveyor"]), ("director", ["infrastructure_director"])]


def demo_url() -> str:
    parts = urllib.parse.urlsplit(ADMIN_URL)
    return urllib.parse.urlunsplit(parts._replace(path=f"/{DEMO_DB}"))


def fresh_database():
    with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
        admin.execute(f'DROP DATABASE IF EXISTS "{DEMO_DB}" WITH (FORCE)')
        # template0, not template1: a template1 whose collation version drifted
        # from the OS (a Postgres image rebuilt on a newer libc) refuses to be
        # copied, and template0 carries no objects for that to matter to.
        admin.execute(f'CREATE DATABASE "{DEMO_DB}" TEMPLATE template0')


def main():
    fresh_database()
    conn = psycopg.connect(demo_url(), autocommit=True, row_factory=dict_row)
    conn.execute((ROOT / "db" / "fixtures.sql").read_text())
    pack.load(conn)
    apply_plan(conn, build_plan(conn))
    for code, name in MUNICIPALITIES:
        conn.execute("INSERT INTO idm_local_municipality (mdb_code, name) VALUES (%s, %s)", (code, name))
    for username, roles in USERS:
        conn.execute("INSERT INTO app_user (username) VALUES (%s) ON CONFLICT DO NOTHING", (username,))
        auth.set_password(conn, username, PASSWORD)
        for role in roles:
            conn.execute("INSERT INTO user_role (username, role) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                         (username, role))

    intake = pathlib.Path(tempfile.mkdtemp(prefix="ddi_demo_"))
    register = intake / "project_register.csv"
    with register.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(PROJECTS[0][0]))
        w.writeheader()
        w.writerows(p for p, _boq, _alloc in PROJECTS)
    pack.install_boq_source(conn, "ortdm_demo", {
        "projects": str(register),
        "documents": [{"path": str(SAMPLES / boq), "project_ref": p["ProjectRef"]}
                      for p, boq, _alloc in PROJECTS if boq],
    })
    for feed in ("projects", "documents", "lines"):
        print(f"   sync {feed:9}: {sync(conn, 'ortdm_demo', feed)['counts']}")
    print(f"   classified: {classify_pending_lines(conn, 'classifier.bot')}")

    # No funding feed exists yet (it waits on the district's MTEF extract), so
    # the demo's allocations are written directly.
    for p, _boq, alloc in PROJECTS:
        for fy, amount in alloc.items():
            conn.execute(
                "INSERT INTO idm_funding_allocation (project_id, project_ref, financial_year, "
                "funding_source, amount, allocation_status) "
                "SELECT id, project_ref, %s, %s, %s, 'mtef' FROM idm_project WHERE project_ref = %s",
                (fy, p["FundingSource"], amount, p["ProjectRef"]))

    print(f"""
Demand demo ready (database {DEMO_DB}; tests never touch it). SYNTHETIC data only.

   users (password: {PASSWORD}):  analyst · qs · director

   serve it:
     export DATABASE_URL={demo_url()}
     export OE_JWT_SECRET=demo-secret OE_PACKS=packs.infrastructure_demand.functions
     ./.venv/bin/python -m uvicorn ontology_engine.runtime.app:app --port 8077

   sign in at http://127.0.0.1:8077/console, then open http://127.0.0.1:8077/demand/
""")


if __name__ == "__main__":
    main()
