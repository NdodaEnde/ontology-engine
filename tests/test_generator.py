"""Adversarial tests for the schema generator (single tenant).

The dangerous failures here are silent: a non-idempotent generator that keeps
emitting churn, or a destructive change that slips through unapproved. These
assert the exact opposite."""

import pytest

from ontology_engine.generator import (
    BackfillRequired,
    DestructiveChangeBlocked,
    apply_plan,
    build_plan,
)


# ── helpers ──────────────────────────────────────────────────────────────────
def _register(conn, api_name, backing_table, props):
    ot = conn.execute(
        "INSERT INTO object_type (api_name, backing_table) VALUES (%s, %s) RETURNING id",
        (api_name, backing_table),
    ).fetchone()["id"]
    for p in props:
        conn.execute(
            "INSERT INTO property (object_type_id, api_name, data_type, required, indexed) "
            "VALUES (%s, %s, %s, %s, %s)",
            (ot, p["api_name"], p["data_type"], p.get("required", False), p.get("indexed", False)),
        )
    return ot


def _cols(conn, table):
    return {
        r["column_name"]: r
        for r in conn.execute(
            "SELECT column_name, data_type, is_nullable FROM information_schema.columns "
            "WHERE table_schema='public' AND table_name=%s",
            (table,),
        ).fetchall()
    }


@pytest.fixture
def gen(conn):
    """Clean registry + generator state and any generator-owned tables, before
    and after — generator tests create real tables that must not leak."""
    def _clean():
        for r in conn.execute("SELECT backing_table FROM generated_table").fetchall():
            conn.execute(f'DROP TABLE IF EXISTS "{r["backing_table"]}" CASCADE')
        for t in ("widget", "gizmo"):
            conn.execute(f'DROP TABLE IF EXISTS "{t}" CASCADE')
        conn.execute("TRUNCATE generated_table, schema_migration")
        conn.execute("DELETE FROM property")
        conn.execute("DELETE FROM object_type")
    _clean()
    yield conn
    _clean()


# ── tests ────────────────────────────────────────────────────────────────────
def test_first_time_generation(gen):
    _register(gen, "widget", "widget", [
        {"api_name": "name", "data_type": "text", "required": True},
        {"api_name": "qty", "data_type": "integer"},
        {"api_name": "tag", "data_type": "text", "indexed": True},
    ])
    plan = build_plan(gen)
    assert not plan.is_noop
    assert [c.kind for c in plan.changes] == ["create_table"]
    assert plan.risk_max.value == "safe"

    apply_plan(gen, plan)

    cols = _cols(gen, "widget")
    assert set(cols) == {"id", "name", "qty", "tag"}
    assert cols["name"]["is_nullable"] == "NO"          # required -> NOT NULL
    assert cols["qty"]["data_type"] == "integer"
    assert gen.execute(
        "SELECT 1 FROM pg_indexes WHERE indexname='widget_tag_idx'"
    ).fetchone() is not None
    assert gen.execute(
        "SELECT 1 FROM generated_table WHERE backing_table='widget'"
    ).fetchone() is not None
    assert gen.execute("SELECT count(*) AS n FROM schema_migration").fetchone()["n"] == 1


def test_rerun_is_a_noop(gen):
    _register(gen, "widget", "widget", [{"api_name": "name", "data_type": "text"}])
    apply_plan(gen, build_plan(gen))
    before = gen.execute("SELECT count(*) AS n FROM schema_migration").fetchone()["n"]

    plan2 = build_plan(gen)                 # nothing changed in the registry
    assert plan2.is_noop
    assert plan2.sql == ""
    apply_plan(gen, plan2)                  # no-op, no error
    after = gen.execute("SELECT count(*) AS n FROM schema_migration").fetchone()["n"]
    assert after == before                  # idempotent: no churn in history


def test_additive_column_is_safe(gen):
    ot = _register(gen, "widget", "widget", [{"api_name": "name", "data_type": "text"}])
    apply_plan(gen, build_plan(gen))

    gen.execute(
        "INSERT INTO property (object_type_id, api_name, data_type) VALUES (%s,'color','text')",
        (ot,),
    )
    plan = build_plan(gen)
    assert [c.kind for c in plan.changes] == ["add_column"]
    assert plan.risk_max.value == "safe"
    apply_plan(gen, plan)
    assert "color" in _cols(gen, "widget")
    assert build_plan(gen).is_noop          # and stable afterwards


def test_drop_column_is_destructive_and_gated(gen):
    _register(gen, "widget", "widget", [
        {"api_name": "name", "data_type": "text"},
        {"api_name": "qty", "data_type": "integer"},
    ])
    apply_plan(gen, build_plan(gen))

    gen.execute("DELETE FROM property WHERE api_name='qty'")   # remove from registry
    plan = build_plan(gen)
    assert [c.kind for c in plan.changes] == ["drop_column"]
    assert plan.risk_max.value == "destructive"

    # refused by default — and nothing is applied
    with pytest.raises(DestructiveChangeBlocked):
        apply_plan(gen, plan)
    assert "qty" in _cols(gen, "widget")

    # explicit approval lets it through
    apply_plan(gen, plan, allow_destructive=True)
    assert "qty" not in _cols(gen, "widget")


def test_type_change_is_destructive_and_gated(gen):
    ot = _register(gen, "widget", "widget", [{"api_name": "qty", "data_type": "integer"}])
    apply_plan(gen, build_plan(gen))

    gen.execute("UPDATE property SET data_type='text' WHERE object_type_id=%s AND api_name='qty'", (ot,))
    plan = build_plan(gen)
    assert [c.kind for c in plan.changes] == ["alter_type"]
    assert plan.risk_max.value == "destructive"
    with pytest.raises(DestructiveChangeBlocked):
        apply_plan(gen, plan)
    assert _cols(gen, "widget")["qty"]["data_type"] == "integer"   # untouched


def test_required_column_on_empty_table_is_safe(gen):
    ot = _register(gen, "widget", "widget", [{"api_name": "name", "data_type": "text"}])
    apply_plan(gen, build_plan(gen))            # widget is empty

    gen.execute(
        "INSERT INTO property (object_type_id, api_name, data_type, required) "
        "VALUES (%s,'sku','text',true)", (ot,),
    )
    plan = build_plan(gen)
    assert [c.kind for c in plan.changes] == ["add_column"]
    assert plan.risk_max.value == "safe"        # empty table -> safe
    apply_plan(gen, plan)
    assert _cols(gen, "widget")["sku"]["is_nullable"] == "NO"


def test_required_column_on_populated_table_needs_backfill(gen):
    ot = _register(gen, "widget", "widget", [{"api_name": "name", "data_type": "text"}])
    apply_plan(gen, build_plan(gen))
    gen.execute("INSERT INTO widget (name) VALUES ('a')")        # now populated

    gen.execute(
        "INSERT INTO property (object_type_id, api_name, data_type, required) "
        "VALUES (%s,'sku','text',true)", (ot,),
    )
    plan = build_plan(gen)
    assert [c.kind for c in plan.changes] == ["add_column"]
    assert plan.risk_max.value == "needs_backfill"
    with pytest.raises(BackfillRequired):
        apply_plan(gen, plan)
    assert "sku" not in _cols(gen, "widget")    # nothing applied


def test_plan_sql_is_inspectable(gen):
    _register(gen, "widget", "widget", [
        {"api_name": "name", "data_type": "text", "required": True},
        {"api_name": "tag", "data_type": "text", "indexed": True},
    ])
    sql = build_plan(gen).sql
    assert "-- [safe] widget:" in sql           # annotated with risk + reason
    assert 'CREATE TABLE "widget"' in sql
    assert '"name" text NOT NULL' in sql
    assert 'CREATE INDEX "widget_tag_idx"' in sql
