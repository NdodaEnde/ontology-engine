"""Fleet rollout: deterministic order, halt-on-first-failure, no half-migrated
fleet. Uses REAL separate databases — faithful to database-per-client isolation."""

import pathlib

import psycopg
import pytest
from psycopg.rows import dict_row

from ontology_engine.generator import apply_fleet
from tests.conftest import DB_URL

ROOT = pathlib.Path(__file__).resolve().parents[1]
FIXTURES = (ROOT / "db" / "fixtures.sql").read_text()

TENANTS = ["oe_fleet_t1", "oe_fleet_t2", "oe_fleet_t3"]   # sort order is the apply order


def _admin():
    return psycopg.connect(DB_URL, autocommit=True)


def _dsn(dbname):
    # swap the database name in the base DSN
    base = DB_URL.rsplit("/", 1)[0]
    return f"{base}/{dbname}"


def _register_gadget(dsn):
    with psycopg.connect(dsn, autocommit=True, row_factory=dict_row) as c:
        ot = c.execute(
            "INSERT INTO object_type (api_name, backing_table) VALUES ('gadget','gadget') RETURNING id"
        ).fetchone()["id"]
        c.execute(
            "INSERT INTO property (object_type_id, api_name, data_type, required) "
            "VALUES (%s,'label','text',false)", (ot,),
        )


@pytest.fixture
def fleet():
    # fresh databases, each with the baseline fixtures + a gadget object type
    with _admin() as a:
        for t in TENANTS:
            a.execute(f"DROP DATABASE IF EXISTS {t} WITH (FORCE)")
            a.execute(f"CREATE DATABASE {t}")
    for t in TENANTS:
        with psycopg.connect(_dsn(t), autocommit=True) as c:
            c.execute(FIXTURES)
        _register_gadget(_dsn(t))
    yield [_dsn(t) for t in TENANTS]
    with _admin() as a:
        for t in TENANTS:
            a.execute(f"DROP DATABASE IF EXISTS {t} WITH (FORCE)")


def _has_table(dsn, table):
    with psycopg.connect(dsn, autocommit=True) as c:
        return c.execute(
            "SELECT 1 FROM information_schema.tables "
            "WHERE table_schema='public' AND table_name=%s", (table,),
        ).fetchone() is not None


def test_clean_fleet_all_migrate(fleet):
    outcome = apply_fleet(fleet)
    assert outcome.ok
    assert [r.status for r in outcome.results] == ["ok", "ok", "ok"]
    for dsn in fleet:
        assert _has_table(dsn, "gadget")


def test_halt_on_first_failure_leaves_no_half_migrated_fleet(fleet):
    # Sabotage tenant 2: a 'gadget' table already exists out-of-band, so the
    # generator's CREATE TABLE will fail there.
    with psycopg.connect(_dsn(TENANTS[1]), autocommit=True) as c:
        c.execute("CREATE TABLE gadget (id uuid primary key)")

    outcome = apply_fleet(fleet)

    assert not outcome.ok
    statuses = {r.target: r.status for r in outcome.results}
    assert statuses[_dsn(TENANTS[0])] == "ok"        # t1 migrated
    assert statuses[_dsn(TENANTS[1])] == "failed"    # t2 failed
    assert statuses[_dsn(TENANTS[2])] == "skipped"   # t3 NEVER touched
    assert outcome.failed_target == _dsn(TENANTS[1])

    # t1 got its table; t3 did not (halted before it) — and t2's failed delta
    # rolled back, so its generated_table stays empty.
    assert _has_table(_dsn(TENANTS[0]), "gadget")
    assert not _has_table(_dsn(TENANTS[2]), "gadget")
    with psycopg.connect(_dsn(TENANTS[1]), autocommit=True, row_factory=dict_row) as c:
        assert c.execute("SELECT count(*) AS n FROM generated_table").fetchone()["n"] == 0
