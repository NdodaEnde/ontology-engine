"""Adversarial tests for the object runtime (read API).

The headline invariant: PII masking holds at the HTTP layer — an app_read caller
never receives a PII column, because the query runs as that DB role. The runtime
is registry-driven, so these tests register object/link types at runtime and the
API serves them with nothing hardcoded."""

from fastapi.testclient import TestClient

from ontology_engine.auth import PII_ROLE
from ontology_engine.generator import apply_plan, build_plan
from ontology_engine.runtime.app import app

client = TestClient(app)


def _obj(conn, api_name, backing_table, props=()):
    ot = conn.execute(
        "INSERT INTO object_type (api_name, backing_table) VALUES (%s,%s) RETURNING id",
        (api_name, backing_table),
    ).fetchone()["id"]
    for name, dtype, pii in props:
        conn.execute(
            "INSERT INTO property (object_type_id, api_name, data_type, pii_flag) VALUES (%s,%s,%s,%s)",
            (ot, name, dtype, pii),
        )
    return ot


def _link(conn, api_name, from_api, to_api, cardinality, mechanism, fk_property=None):
    fid = conn.execute("SELECT id FROM object_type WHERE api_name=%s", (from_api,)).fetchone()["id"]
    tid = conn.execute("SELECT id FROM object_type WHERE api_name=%s", (to_api,)).fetchone()["id"]
    conn.execute(
        "INSERT INTO link_type (api_name, from_type, to_type, cardinality, join_mechanism, fk_property) "
        "VALUES (%s,%s,%s,%s,%s,%s)",
        (api_name, fid, tid, cardinality, mechanism, fk_property),
    )


# ── PII masking at the API layer (the headline invariant) ────────────────────
def test_list_masks_pii_for_general_role(gen, bearer):
    _obj(gen, "patient", "patient", [("mrn", "text", False), ("full_name", "text", True)])
    apply_plan(gen, build_plan(gen))
    gen.execute("INSERT INTO patient (mrn, full_name) VALUES ('M1','Jane'), ('M2','Bob')")

    # Two different PEOPLE, not one person asking twice: clearance is granted in
    # the database now, so it would still be held on a second call.
    r = client.get("/objects/patient", headers=bearer("doctor", PII_ROLE))
    assert r.status_code == 200
    assert all("full_name" in row for row in r.json()["data"])

    # general access: full_name is absent from every row (masked), mrn present
    r = client.get("/objects/patient", headers=bearer("clerk"))
    assert r.status_code == 200
    rows = r.json()["data"]
    assert len(rows) == 2
    assert all("full_name" not in row and "mrn" in row for row in rows)


def test_filter_works_and_is_guarded(gen, bearer):
    _obj(gen, "patient", "patient", [("mrn", "text", False), ("full_name", "text", True)])
    apply_plan(gen, build_plan(gen))
    gen.execute("INSERT INTO patient (mrn, full_name) VALUES ('M1','Jane'), ('M2','Bob')")

    r = client.get("/objects/patient", params={"mrn": "M1"}, headers=bearer("alice"))
    assert r.status_code == 200
    data = r.json()["data"]
    assert len(data) == 1 and data[0]["mrn"] == "M1"

    # unknown column -> 400
    assert client.get("/objects/patient", params={"nope": "x"}, headers=bearer("alice")).status_code == 400
    # filtering on a PII column you cannot read -> 403 (no oracle for PII values)
    assert client.get("/objects/patient", params={"full_name": "Jane"},
                      headers=bearer("alice")).status_code == 403


def test_unknown_type_and_missing_id(gen, bearer):
    _obj(gen, "patient", "patient", [("mrn", "text", False)])
    apply_plan(gen, build_plan(gen))
    assert client.get("/objects/does_not_exist", headers=bearer("alice")).status_code == 404
    assert client.get("/objects/patient/00000000-0000-0000-0000-000000000000", headers=bearer("alice")).status_code == 404


def test_get_single(gen, bearer):
    _obj(gen, "patient", "patient", [("mrn", "text", False)])
    apply_plan(gen, build_plan(gen))
    pid = gen.execute("INSERT INTO patient (mrn) VALUES ('M9') RETURNING id").fetchone()["id"]
    r = client.get(f"/objects/patient/{pid}", headers=bearer("alice", PII_ROLE))
    assert r.status_code == 200 and r.json()["data"]["mrn"] == "M9"


def test_a_token_cannot_invent_clearance(gen, bearer):
    """The old surface let a caller send `X-Role: app_pii` and be believed. Now
    clearance is derived from granted roles, so carrying unrelated — or entirely
    made up — roles gets you exactly the general view."""
    _obj(gen, "patient", "patient", [("mrn", "text", False), ("full_name", "text", True)])
    apply_plan(gen, build_plan(gen))
    gen.execute("INSERT INTO patient (mrn, full_name) VALUES ('M1','Jane')")

    for invented in ("root", "app_pii", "superuser", "admin"):
        rows = client.get("/objects/patient",
                          headers=bearer("mallory", invented)).json()["data"]
        assert "full_name" not in rows[0], f"{invented!r} bought PII access"
        assert rows[0]["mrn"] == "M1"

    # only the role the engine actually recognises opens it
    rows = client.get("/objects/patient", headers=bearer("alice", PII_ROLE)).json()["data"]
    assert rows[0]["full_name"] == "Jane"


def test_reads_require_authentication(gen, bearer):
    _obj(gen, "patient", "patient", [("mrn", "text", False)])
    apply_plan(gen, build_plan(gen))
    assert client.get("/objects/patient").status_code == 401
    assert client.get("/objects/patient", headers={"Authorization": "Bearer nonsense"}).status_code == 401
    assert client.get("/objects/patient", headers={"Authorization": "Basic abc"}).status_code == 401
    assert client.get("/objects/patient", headers=bearer("alice")).status_code == 200


# ── link traversal through the API ───────────────────────────────────────────
def test_traverse_one_to_many(gen, bearer):
    _obj(gen, "department", "department", [("name", "text", False)])
    _obj(gen, "employee", "employee", [("name", "text", False)])
    _link(gen, "dept_employees", "department", "employee",
          "one_to_many", "fk_column", fk_property="department_id")
    apply_plan(gen, build_plan(gen))

    dept = gen.execute("INSERT INTO department (name) VALUES ('Cardiology') RETURNING id").fetchone()["id"]
    gen.execute("INSERT INTO employee (name, department_id) VALUES ('Dr A',%s),('Dr B',%s)", (dept, dept))
    gen.execute("INSERT INTO employee (name, department_id) VALUES ('Lone',NULL)")

    r = client.get(f"/objects/department/{dept}/links/dept_employees", headers=bearer("alice"))
    assert r.status_code == 200
    names = sorted(row["name"] for row in r.json()["data"])
    assert names == ["Dr A", "Dr B"]            # only this department's employees


def test_traverse_many_to_many(gen, bearer):
    _obj(gen, "student", "student", [("name", "text", False)])
    _obj(gen, "course", "course", [("title", "text", False)])
    _link(gen, "enrollment", "student", "course", "many_to_many", "join_table")
    apply_plan(gen, build_plan(gen))

    sam = gen.execute("INSERT INTO student (name) VALUES ('Sam') RETURNING id").fetchone()["id"]
    c1 = gen.execute("INSERT INTO course (title) VALUES ('Anatomy') RETURNING id").fetchone()["id"]
    c2 = gen.execute("INSERT INTO course (title) VALUES ('Physiology') RETURNING id").fetchone()["id"]
    gen.execute("INSERT INTO course (title) VALUES ('Unrelated')")
    gen.execute("INSERT INTO enrollment (from_id, to_id) VALUES (%s,%s),(%s,%s)", (sam, c1, sam, c2))

    r = client.get(f"/objects/student/{sam}/links/enrollment", headers=bearer("alice"))
    assert r.status_code == 200
    titles = sorted(row["title"] for row in r.json()["data"])
    assert titles == ["Anatomy", "Physiology"]   # not 'Unrelated'


def test_traverse_link_not_involving_type_404(gen, bearer):
    _obj(gen, "department", "department", [("name", "text", False)])
    _obj(gen, "employee", "employee", [("name", "text", False)])
    _link(gen, "dept_employees", "department", "employee",
          "one_to_many", "fk_column", fk_property="department_id")
    apply_plan(gen, build_plan(gen))
    dept = gen.execute("INSERT INTO department (name) VALUES ('X') RETURNING id").fetchone()["id"]
    # 'patient' isn't an end of this link
    assert client.get(f"/objects/patient/{dept}/links/dept_employees", headers=bearer("alice")).status_code == 404
