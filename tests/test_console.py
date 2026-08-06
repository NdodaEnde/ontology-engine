"""Tests for the console and the /types endpoint that drives it.

The page's JavaScript isn't exercised here — that needs a browser. What IS
tested is everything the page depends on: the endpoint shape, and the invariant
that a masked column is *knowable but unreadable*, which is what lets the UI say
"masked for your role" instead of silently dropping a column (which reads as
missing data rather than as a policy working).
"""

from fastapi.testclient import TestClient

from ontology_engine.auth import PII_ROLE
from ontology_engine.generator import apply_plan, build_plan
from ontology_engine.runtime.app import app

client = TestClient(app)


def _obj(conn, api_name, backing_table, props=()):
    ot = conn.execute(
        "INSERT INTO object_type (api_name, backing_table) VALUES (%s,%s) RETURNING id",
        (api_name, backing_table)).fetchone()["id"]
    for name, dtype, pii in props:
        conn.execute(
            "INSERT INTO property (object_type_id, api_name, data_type, pii_flag) "
            "VALUES (%s,%s,%s,%s)", (ot, name, dtype, pii))
    return ot


def _link(conn, api_name, from_api, to_api, cardinality, mechanism, fk_property=None):
    fid = conn.execute("SELECT id FROM object_type WHERE api_name=%s", (from_api,)).fetchone()["id"]
    tid = conn.execute("SELECT id FROM object_type WHERE api_name=%s", (to_api,)).fetchone()["id"]
    conn.execute(
        "INSERT INTO link_type (api_name, from_type, to_type, cardinality, join_mechanism, fk_property) "
        "VALUES (%s,%s,%s,%s,%s,%s)", (api_name, fid, tid, cardinality, mechanism, fk_property))


# ── /types ───────────────────────────────────────────────────────────────────
def test_types_reports_shape_including_which_properties_are_pii(gen, bearer):
    _obj(gen, "patient", "patient",
         [("mrn", "text", False), ("full_name", "text", True)])
    apply_plan(gen, build_plan(gen))

    types = {t["api_name"]: t for t in client.get("/types", headers=bearer("alice")).json()["data"]}
    patient = types["patient"]
    assert patient["backing_table"] == "patient"
    props = {p["api_name"]: p for p in patient["properties"]}
    assert props["full_name"]["pii"] is True
    assert props["mrn"]["pii"] is False and props["mrn"]["data_type"] == "text"


def test_types_is_metadata_not_data_so_it_is_not_role_scoped(gen, bearer):
    """Knowing a PII property EXISTS is not the same as reading one. The console
    needs the shape under any role, or it cannot report a column as masked."""
    _obj(gen, "patient", "patient", [("full_name", "text", True)])
    apply_plan(gen, build_plan(gen))

    for headers in (bearer("clerk"), bearer("doctor", PII_ROLE)):
        types = client.get("/types", headers=headers).json()["data"]
        names = [p["api_name"] for p in types[0]["properties"]]
        assert "full_name" in names

    # ...but the VALUE is still masked for the uncleared account — the database,
    # not this endpoint, is what enforces that.
    gen.execute("INSERT INTO patient (full_name) VALUES ('Jane')")
    rows = client.get("/objects/patient", headers=bearer("clerk")).json()["data"]
    assert "full_name" not in rows[0]


def test_types_lists_links_from_both_ends(gen, bearer):
    _obj(gen, "department", "department", [("name", "text", False)])
    _obj(gen, "employee", "employee", [("name", "text", False)])
    _link(gen, "dept_employees", "department", "employee",
          "one_to_many", "fk_column", fk_property="department_id")
    apply_plan(gen, build_plan(gen))

    types = {t["api_name"]: t for t in client.get("/types", headers=bearer("alice")).json()["data"]}
    outbound = types["department"]["links"][0]
    inbound = types["employee"]["links"][0]
    assert outbound["direction"] == "outbound" and outbound["other_type"] == "employee"
    assert inbound["direction"] == "inbound" and inbound["other_type"] == "department"
    # both ends name the SAME link, so either can be traversed from the console
    assert outbound["api_name"] == inbound["api_name"] == "dept_employees"


def test_types_is_empty_not_broken_on_a_fresh_deployment(gen, bearer):
    assert client.get("/types", headers=bearer("alice")).json()["data"] == []


# ── the page itself ──────────────────────────────────────────────────────────
def test_console_is_served_self_contained(gen, bearer):
    r = client.get("/console")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    html = r.text
    assert "Ontology Console" in html
    # No build step and no CDN: a strict-network hospital laptop must render it.
    assert "<script src=" not in html and "cdn" not in html.lower()
    for endpoint in ("/types", "/objects/", "/proposals", "/audit"):
        assert endpoint in html


def test_root_redirects_to_the_console(gen, bearer):
    r = client.get("/", follow_redirects=False)
    assert r.status_code in (307, 308) and r.headers["location"] == "/console"
