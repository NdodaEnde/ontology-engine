"""Adversarial tests for link_type -> FK column / join table emission.

The point of generating real foreign keys (rather than loose uuid columns) is
referential integrity enforced by the database. These tests assert the DB
actually rejects dangling references, enforces one_to_one uniqueness, and dedupes
many_to_many rows — and that link generation is idempotent."""

import psycopg
import pytest

from ontology_engine.generator import apply_plan, build_plan


def _obj(conn, api_name, backing_table, props=()):
    ot = conn.execute(
        "INSERT INTO object_type (api_name, backing_table) VALUES (%s,%s) RETURNING id",
        (api_name, backing_table),
    ).fetchone()["id"]
    for p in props:
        conn.execute(
            "INSERT INTO property (object_type_id, api_name, data_type) VALUES (%s,%s,%s)",
            (ot, p[0], p[1]),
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


def _newid(conn, table, **cols):
    keys = ", ".join(f'"{k}"' for k in cols)
    ph = ", ".join(["%s"] * len(cols))
    return conn.execute(
        f'INSERT INTO "{table}" ({keys}) VALUES ({ph}) RETURNING id', tuple(cols.values())
    ).fetchone()["id"]


# ── one_to_many: FK on the many side, referential integrity enforced ─────────
def test_one_to_many_fk_enforces_integrity(gen):
    _obj(gen, "department", "department", [("name", "text")])
    _obj(gen, "employee", "employee", [("name", "text")])
    _link(gen, "dept_employees", "department", "employee",
          "one_to_many", "fk_column", fk_property="department_id")
    apply_plan(gen, build_plan(gen))

    # FK column landed on the many side (employee), indexed
    cols = {r["column_name"] for r in gen.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_name='employee'").fetchall()}
    assert "department_id" in cols
    assert gen.execute("SELECT 1 FROM pg_indexes WHERE indexname='employee_department_id_idx'").fetchone()

    dept = _newid(gen, "department", name="Cardiology")
    _newid(gen, "employee", name="Dr A", department_id=dept)          # valid ref → ok
    _newid(gen, "employee", name="Dr B", department_id=None)          # nullable → ok

    with pytest.raises(psycopg.errors.ForeignKeyViolation):           # dangling ref → rejected
        gen.execute(
            "INSERT INTO employee (name, department_id) VALUES ('X','00000000-0000-0000-0000-000000000000')"
        )


# ── one_to_one: FK on the from side with a UNIQUE constraint ─────────────────
def test_one_to_one_fk_is_unique(gen):
    _obj(gen, "person", "person", [("name", "text")])
    _obj(gen, "passport", "passport", [("number", "text")])
    _link(gen, "person_passport", "person", "passport",
          "one_to_one", "fk_column", fk_property="passport_id")
    apply_plan(gen, build_plan(gen))

    pp = _newid(gen, "passport", number="P1")
    _newid(gen, "person", name="Alice", passport_id=pp)               # first use → ok
    with pytest.raises(psycopg.errors.UniqueViolation):              # second use of same passport → rejected
        gen.execute("INSERT INTO person (name, passport_id) VALUES ('Bob', %s)", (pp,))


# ── many_to_many: a join table with composite PK + two FKs ───────────────────
def test_many_to_many_join_table(gen):
    _obj(gen, "student", "student", [("name", "text")])
    _obj(gen, "course", "course", [("title", "text")])
    _link(gen, "enrollment", "student", "course", "many_to_many", "join_table")
    apply_plan(gen, build_plan(gen))

    # tracked as a join table
    assert gen.execute(
        "SELECT kind FROM generated_table WHERE backing_table='enrollment'"
    ).fetchone()["kind"] == "join"

    s = _newid(gen, "student", name="Sam")
    c = gen.execute("INSERT INTO course (title) VALUES ('Anatomy') RETURNING id").fetchone()["id"]
    gen.execute("INSERT INTO enrollment (from_id, to_id) VALUES (%s,%s)", (s, c))   # ok

    with pytest.raises(psycopg.errors.UniqueViolation):              # duplicate enrollment → rejected by PK
        gen.execute("INSERT INTO enrollment (from_id, to_id) VALUES (%s,%s)", (s, c))

    with pytest.raises(psycopg.errors.ForeignKeyViolation):          # dangling student → rejected
        gen.execute(
            "INSERT INTO enrollment (from_id, to_id) VALUES ('00000000-0000-0000-0000-000000000000', %s)",
            (c,),
        )


def test_link_generation_is_idempotent(gen):
    _obj(gen, "department", "department")
    _obj(gen, "employee", "employee")
    _obj(gen, "student", "student")
    _obj(gen, "course", "course")
    _link(gen, "dept_employees", "department", "employee",
          "one_to_many", "fk_column", fk_property="department_id")
    _link(gen, "enrollment", "student", "course", "many_to_many", "join_table")
    apply_plan(gen, build_plan(gen))

    # re-planning an unchanged registry must produce nothing
    assert build_plan(gen).is_noop


def test_many_to_many_with_fk_column_is_rejected(gen):
    _obj(gen, "student", "student")
    _obj(gen, "course", "course")
    _link(gen, "bad", "student", "course", "many_to_many", "fk_column", fk_property="x")
    with pytest.raises(ValueError):                                  # invalid combination caught
        build_plan(gen)
