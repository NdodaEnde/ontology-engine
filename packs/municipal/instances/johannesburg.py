"""City of Johannesburg — an INSTANCE of the municipal pack, not part of it.

Everything Johannesburg-specific lives here: regions, the pilot region's wards
and facilities, departments and municipal entities, the accountability ladder,
proposed service standards, and the access decision for conduct reports.

STATUS — ILLUSTRATIVE. Department and entity names follow the City's published
structure, but the mapping of portfolios, units, positions and facilities must
be validated against the approved current organogram and facility register
before any pilot. Ward numbers and facility names are placeholders. Service
standards are PROPOSED targets (`status='proposed'`), not City SLAs.

In production this reference data arrives through ingest bindings from the
City's own registers; this loader is the bootstrap for a demo or pilot
instance before those feeds exist.
"""

from psycopg.rows import dict_row

REGIONS = [(c, f"Region {c}") for c in "ABCDEFG"]

PORTFOLIOS = [
    ("P-EIS",  "Environment and Infrastructure Services"),
    ("P-FIN",  "Finance"),
    ("P-TRN",  "Transport"),
    ("P-GCSS", "Group Corporate and Shared Services"),
]

# (code, name, kind, portfolio)
DEPARTMENTS = [
    ("JW",   "Johannesburg Water",                       "municipal_entity", "P-EIS"),
    ("CP",   "City Power",                               "municipal_entity", "P-EIS"),
    ("PU",   "Pikitup",                                  "municipal_entity", "P-EIS"),
    ("JRA",  "Johannesburg Roads Agency",                "municipal_entity", "P-TRN"),
    ("RCS",  "Revenue and Customer Relationship Management", "department",   "P-FIN"),
    ("TRN",  "Transport",                                "department",       "P-TRN"),
    ("GFIS", "Group Forensic and Investigation Services", "department",     "P-GCSS"),
]

# Pilot region: E. (ward_number, name, population) — PLACEHOLDERS. Replace with
# Municipal Demarcation Board wards and Census 2022 ward populations.
WARDS = [("E-W01", "Pilot ward 1", 32000), ("E-W02", "Pilot ward 2", 41000),
         ("E-W03", "Pilot ward 3", 27000)]

# (code, name, type, ward, operating unit, counters, scheduled counters)
FACILITIES = [
    ("CSC-E-01",  "Region E Customer Service Centre 1", "customer_service_centre", "E-W01", "RCS-E", 8, 6),
    ("CSC-E-02",  "Region E Customer Service Centre 2", "customer_service_centre", "E-W02", "RCS-E", 6, 5),
    ("DLTC-E-01", "Region E Licensing Centre",          "licensing_centre",        "E-W03", "TRN-E", 10, 8),
]

# Every department gets a head-office directorate and a Region E unit, each
# with positions on the escalation ladder. (unit_code, name, type, dept, region)
def _units():
    for code, name, _, _ in DEPARTMENTS:
        yield (f"{code}-HQ", f"{name} — directorate", "directorate", code, None)
        yield (f"{code}-E", f"{name} — Region E", "regional_office", code, "E")


# (position_code, title, level, tier, unit)
def _positions():
    for code, _, _, _ in DEPARTMENTS:
        yield (f"{code}-E-SUP", "Supervisor, Region E",          "operational",    1, f"{code}-E")
        yield (f"{code}-E-MGR", "Operational Manager, Region E", "operational",    2, f"{code}-E")
        yield (f"{code}-HQ-DIR", "Director",                     "administrative", 3, f"{code}-HQ")
        yield (f"{code}-HQ-ED", "Executive Director / CEO",      "administrative", 4, f"{code}-HQ")


# PROPOSED targets, from the pilot business case — to be agreed with the City.
STANDARDS = [
    # code, ack, action, resolve (hours)
    ("STD-OFFICE",  24, 48, 120),
    ("STD-URGENT",   4, 12,  48),
    ("STD-ROUTINE", 24, 72, 240),
]

# (service_code, name, category, subcategory, department, standard)
SERVICES = [
    ("SVC-WATER-SUPPLY",  "Water supply",              "water",             "outage",            "JW",  "STD-URGENT"),
    ("SVC-WATER-LEAK",    "Burst pipes and leaks",     "water",             "burst_pipe",        "JW",  "STD-URGENT"),
    ("SVC-POWER",         "Electricity supply",        "electricity",       "outage",            "CP",  "STD-URGENT"),
    ("SVC-STREETLIGHT",   "Streetlights",              "electricity",       "streetlight",       "CP",  "STD-ROUTINE"),
    ("SVC-REFUSE",        "Refuse collection",         "waste",             "missed_collection", "PU",  "STD-ROUTINE"),
    ("SVC-DUMPING",       "Illegal dumping",           "waste",             "illegal_dumping",   "PU",  "STD-ROUTINE"),
    ("SVC-ROADS",         "Road maintenance",          "roads",             "pothole",           "JRA", "STD-ROUTINE"),
    ("SVC-CUSTOMER",      "Customer service centres",  "municipal_offices", "waiting_time",      "RCS", "STD-OFFICE"),
    ("SVC-BILLING",       "Billing queries",           "billing",           "incorrect_account", "RCS", "STD-ROUTINE"),
    ("SVC-LICENSING",     "Vehicle and driver licensing", "transport",      "licensing",         "TRN", "STD-OFFICE"),
]


def _upsert(cur, table, key_col, key, cols: dict):
    names = [key_col, *cols]
    vals = [key, *cols.values()]
    sets = ", ".join(f"{c}=EXCLUDED.{c}" for c in cols) or f"{key_col}=EXCLUDED.{key_col}"
    # Generated tables index natural keys but do not declare them UNIQUE, so
    # upsert by lookup rather than ON CONFLICT.
    cur.execute(f"SELECT id FROM {table} WHERE {key_col}=%s", (key,))
    row = cur.fetchone()
    if row:
        if cols:
            cur.execute(f"UPDATE {table} SET " + ", ".join(f"{c}=%s" for c in cols)
                        + " WHERE id=%s RETURNING id", (*cols.values(), row["id"]))
        return row["id"]
    cur.execute(f"INSERT INTO {table} ({', '.join(names)}) VALUES "
                f"({', '.join(['%s'] * len(vals))}) RETURNING id", vals)
    return cur.fetchone()["id"]


def configure_access(conn):
    """Deployment decision: conduct reports are row-scoped by classification.
    No grant, no rows — a facility manager sees nothing here unless granted.
    Must run BEFORE the generator builds the tables (it shapes the policy)."""
    conn.execute("UPDATE object_type SET row_scope_column='classification' "
                 "WHERE api_name='conduct_report'")


def grant_intake_channel(conn, username):
    """The intake service account files conduct reports, so it must be in scope.

    OPEN ITEM: the engine treats CREATING a row as acting on it, so a filer must
    be able to read what it files. A true drop-box (anyone may file, only
    investigators may read) needs write-only creation in core — a security
    semantics change to decide deliberately, not slip in from a pack. Until
    then the intake account holds the grant, and it is a service account no
    human logs in as."""
    conn.execute("INSERT INTO row_scope_grant (username, object_type, scope_value) "
                 "VALUES (%s,'conduct_report','*') ON CONFLICT DO NOTHING", (username,))


def grant_integrity_officer(conn, username):
    """An integrity officer sees every classification and may refer reports."""
    conn.execute("INSERT INTO row_scope_grant (username, object_type, scope_value) "
                 "VALUES (%s,'conduct_report','*') ON CONFLICT DO NOTHING", (username,))
    conn.execute("INSERT INTO user_role (username, role) VALUES (%s,'integrity_officer') "
                 "ON CONFLICT DO NOTHING", (username,))


def load(conn):
    """Load Johannesburg's reference structure. Idempotent."""
    cur = conn.cursor(row_factory=dict_row)
    ids = {}
    for code, name in REGIONS:
        ids[("region", code)] = _upsert(cur, "mu_region", "region_code", code, {"name": name})
    for code, name in PORTFOLIOS:
        ids[("portfolio", code)] = _upsert(cur, "mu_portfolio", "portfolio_code", code, {"name": name})
    for code, name, kind, pf in DEPARTMENTS:
        ids[("dept", code)] = _upsert(cur, "mu_department", "department_code", code, {
            "name": name, "kind": kind, "portfolio_id": ids[("portfolio", pf)]})
    for code, name, utype, dept, region in _units():
        ids[("unit", code)] = _upsert(cur, "mu_org_unit", "unit_code", code, {
            "name": name, "unit_type": utype, "department_id": ids[("dept", dept)],
            "region_id": ids[("region", region)] if region else None})
    for code, title, level, tier, unit in _positions():
        _upsert(cur, "mu_role_position", "position_code", code, {
            "title": title, "accountability_level": level, "escalation_tier": tier,
            "org_unit_id": ids[("unit", unit)]})
    for num, name, population in WARDS:
        ids[("ward", num)] = _upsert(cur, "mu_ward", "ward_number", num, {
            "name": name, "population": population, "region_id": ids[("region", "E")]})
    for code, name, ftype, ward, unit, counters, scheduled in FACILITIES:
        _upsert(cur, "mu_facility", "facility_code", code, {
            "name": name, "facility_type": ftype, "ward_id": ids[("ward", ward)],
            "operating_unit_id": ids[("unit", unit)], "counters_total": counters,
            "scheduled_counters": scheduled})
    for code, ack, action, resolve in STANDARDS:
        ids[("std", code)] = _upsert(cur, "mu_service_standard", "standard_code", code, {
            "ack_hours": ack, "action_hours": action, "resolve_hours": resolve,
            "status": "proposed"})
    for code, name, cat, sub, dept, std in SERVICES:
        _upsert(cur, "mu_service", "service_code", code, {
            "name": name, "category": cat, "subcategory": sub,
            "department_id": ids[("dept", dept)], "service_standard_id": ids[("std", std)]})
    return ids
