"""Synthetic intake for the infrastructure-demand pack: a project register and
two small BOQ workbooks, written to a temp dir. Nothing here is client data.

The BOQs are shaped like real ones on purpose — title rows above the header,
a section heading, a parent clause whose sub-items only mean something joined
to it, a lump sum — because that structure is what the adapter has to survive.
"""

import csv

from openpyxl import Workbook

PROJECTS = [
    {"ProjectRef": "SYN-W-001", "Name": "Synthetic village water supply",
     "MDBCode": "EC157", "WardCode": "21507001", "ProjectType": "water_reticulation",
     "ImplementingAgent": "District", "FundingSource": "MIG", "Stage": "approved",
     "StartDate": "2027-08-01", "EndDate": "2028-07-31"},
    {"ProjectRef": "SYN-R-002", "Name": "Synthetic access road upgrade",
     "MDBCode": "EC157", "WardCode": "21507014", "ProjectType": "gravel_road",
     "ImplementingAgent": "District", "FundingSource": "MIG", "Stage": "planned",
     "StartDate": "2028-01-01", "EndDate": "2028-12-31"},
]

WATER_BOQ = [
    ["SYNTHETIC SAMPLE — NOT A REAL BOQ"],
    ["Synthetic village water supply"],
    [],
    ["Item", "Description", "Unit", "Qty", "Rate", "Amount"],
    [None, "SECTION 1: MEDIUM PRESSURE PIPELINES"],
    [None, "Supply, lay and joint uPVC Class 12 pipes:"],
    ["1.1(a)", "(a) 110 mm diameter", "m", 500, 200, 100000],
    ["1.1(b)", "(b) 75 mm diameter", "m", 300, 120, 36000],
    # 400 x 150 is 60 000: the amount disagrees, as real BOQs sometimes do,
    # so the line lands with a flag (a jsonb list) for review.
    ["1.2", "Excavate in all materials for trenches, backfill and compact", "m3", 400, 150, 66000],
    ["1.3", "Concrete 25 MPa in valve chamber bases", "m3", 6, 2500, 15000],
    ["1.4", "Exhumation and reburial of graves", "No", 2, 15000, 30000],
]

ROAD_BOQ = [
    ["Item", "Description", "Unit", "Qty", "Rate", "Amount"],
    ["2.1", "Natural gravel wearing course (G5) 150 mm thick", "m3", 900, 300, 270000],
    ["2.2", "Precast concrete pipe culverts Class 75D: 600 mm diameter", "m", 24, 3000, 72000],
]


def _workbook(path, rows, sheet="Bill 1"):
    wb = Workbook()
    ws = wb.active
    ws.title = sheet
    for r in rows:
        ws.append(r)
    wb.save(path)


def write_intake(tmp_path, *, projects=PROJECTS, water_project="SYN-W-001"):
    """Write the register + BOQs; return the boq_workbook source config."""
    register = tmp_path / "project_register.csv"
    with register.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(PROJECTS[0]))
        w.writeheader()
        w.writerows(projects)
    water, road = tmp_path / "water_boq.xlsx", tmp_path / "road_boq.xlsx"
    _workbook(water, WATER_BOQ)
    _workbook(road, ROAD_BOQ, sheet="Bill 2")
    return {
        "projects": str(register),
        "documents": [
            {"path": str(water), "project_ref": water_project,
             "boq_status": "engineers_estimate"},
            {"path": str(road), "project_ref": "SYN-R-002"},
        ],
    }


def configure_access(conn):
    """carol is the quantity surveyor, bob the infrastructure director;
    alice holds neither, so she can propose but never approve."""
    conn.execute("INSERT INTO user_role (username, role) VALUES "
                 "('carol','quantity_surveyor'), ('bob','infrastructure_director') "
                 "ON CONFLICT DO NOTHING")
    conn.execute("INSERT INTO idm_local_municipality (mdb_code, name) "
                 "VALUES ('EC157', 'Synthetic Local Municipality')")
