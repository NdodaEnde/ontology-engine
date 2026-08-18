"""Phase 3, slice 1: the pipeline knows what is due, in what order, and what
is late — all DERIVED from declarations that already existed.

The adversarial concerns: an order the scheduler quietly invents (a cycle must
be a loud refusal, not a coin toss); a stale feed that reads as healthy; and a
lineage endpoint that leaks the existence of rows its caller may not see.
"""

import json

import pytest
from fastapi.testclient import TestClient

from ontology_engine.ingest import schedule, sync
from ontology_engine.runtime.app import app

client = TestClient(app)


@pytest.fixture
def two_feeds(gen, tmp_path):
    """A master feed (sites) and a child feed (stocks) whose link resolves
    against it — the extract.py situation, declared."""
    from ontology_engine.generator import apply_plan, build_plan

    site = gen.execute("INSERT INTO object_type (api_name, backing_table) "
                       "VALUES ('site','widget') RETURNING id").fetchone()["id"]
    gen.execute("INSERT INTO property (object_type_id, api_name, data_type, required, indexed) "
                "VALUES (%s,'site_code','text',true,true)", (site,))
    stock = gen.execute("INSERT INTO object_type (api_name, backing_table) "
                        "VALUES ('stock','gizmo') RETURNING id").fetchone()["id"]
    for name in ("stock_no", "site_code_raw"):
        gen.execute("INSERT INTO property (object_type_id, api_name, data_type) "
                    "VALUES (%s,%s,'text')", (stock, name))
    gen.execute("UPDATE property SET required=true WHERE api_name='stock_no'")
    gen.execute("INSERT INTO link_type (api_name, from_type, to_type, cardinality, "
                "join_mechanism, fk_property) VALUES ('stock_site',%s,%s,"
                "'one_to_many','fk_column','site_id')", (site, stock))
    apply_plan(gen, build_plan(gen))

    (tmp_path / "sites.csv").write_text("Code\nS1\n")
    (tmp_path / "stocks.csv").write_text("No,Site\nK1,S1\n")
    src = gen.execute(
        "INSERT INTO source_system (api_name, adapter, config) VALUES "
        "('erp','flat_file',%s) RETURNING id",
        (json.dumps({"directory": str(tmp_path)}),)).fetchone()["id"]
    for feed, ot, nk, fmap, links, latency, fname in (
        ("sites", site, ["site_code"], {"Code": "site_code"}, {}, "daily", "sites.csv"),
        ("stocks", stock, ["stock_no"], {"No": "stock_no"},
         {"Site": {"link": "stock_site", "match": "site_code"}}, "daily", "stocks.csv"),
    ):
        gen.execute(
            "INSERT INTO source_mapping (source_system_id, object_type_id, feed, "
            "natural_key, field_map, link_map, latency_class) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s)",
            (src, ot, feed, json.dumps(nk), json.dumps(fmap), json.dumps(links), latency))
    return gen


# ── 3b: derived order ────────────────────────────────────────────────────────
def test_order_puts_masters_before_the_feeds_that_link_to_them(two_feeds, gen):
    assert schedule.feed_order(gen, "erp") == ["sites", "stocks"]


def test_a_dependency_cycle_is_a_loud_refusal_not_a_coin_toss(two_feeds, gen):
    """Add a link from site back onto stock's table: no valid order exists,
    and the scheduler must SAY so rather than quietly pick one."""
    site = gen.execute("SELECT id FROM object_type WHERE api_name='site'").fetchone()["id"]
    stock = gen.execute("SELECT id FROM object_type WHERE api_name='stock'").fetchone()["id"]
    gen.execute("INSERT INTO link_type (api_name, from_type, to_type, cardinality, "
                "join_mechanism, fk_property) VALUES ('site_home_stock',%s,%s,"
                "'one_to_many','fk_column','home_stock_id')", (stock, site))
    from ontology_engine.generator import apply_plan, build_plan
    apply_plan(gen, build_plan(gen))
    gen.execute("UPDATE source_mapping SET link_map = %s WHERE feed='sites'",
                (json.dumps({"Code": {"link": "site_home_stock", "match": "stock_no",
                                      "optional": True}}),))
    with pytest.raises(schedule.FeedCycle, match="cycle"):
        schedule.feed_order(gen, "erp")


# ── 3a: what is due, and why ─────────────────────────────────────────────────
def test_due_covers_never_ran_failed_and_stale_but_not_fresh(two_feeds, gen):
    due = {(s, f): why for s, f, why in schedule.due_feeds(gen)}
    assert due[("erp", "sites")] == "never run"

    sync(gen, "erp", "sites")
    due = {f for _, f, _ in schedule.due_feeds(gen)}
    assert "sites" not in due, "a fresh success is not due"

    gen.execute("UPDATE ingest_run SET status='failed', error='boom' "
                "WHERE feed='sites'")
    due = {(s, f): why for s, f, why in schedule.due_feeds(gen)}
    assert "failed" in due[("erp", "sites")]

    gen.execute("UPDATE ingest_run SET status='succeeded', "
                "started_at = now() - interval '27 hours' WHERE feed='sites'")
    due = {(s, f): why for s, f, why in schedule.due_feeds(gen)}
    assert "budget" in due[("erp", "sites")]


def test_an_undeclared_cadence_is_manual_not_due(two_feeds, gen):
    gen.execute("UPDATE source_mapping SET latency_class = NULL")
    assert schedule.due_feeds(gen) == []


def test_run_due_runs_in_derived_order(two_feeds, gen):
    ran = []
    schedule.run_due(gen, runner=lambda c, s, f: ran.append(f))
    assert ran == ["sites", "stocks"]


# ── 3d: health ───────────────────────────────────────────────────────────────
def test_health_flags_the_feed_that_stopped(two_feeds, gen):
    sync(gen, "erp", "sites")
    gen.execute("UPDATE ingest_run SET started_at = now() - interval '3 days' "
                "WHERE feed='sites'")
    health = {h["feed"]: h for h in schedule.feed_health(gen)}
    assert health["sites"]["stale"] is True
    assert health["stocks"]["stale"] is True          # never ran at all
    assert health["sites"]["read_last_run"] == 1


def test_feed_gauges_reach_the_metrics_scrape(two_feeds, gen, bearer):
    sync(gen, "erp", "sites")
    body = client.get("/metrics").text
    assert 'oe_feed_stale{feed="stocks",source="erp"} 1' in body
    assert 'oe_feed_age_seconds{feed="sites",source="erp"}' in body


# ── 3c: lineage ──────────────────────────────────────────────────────────────
def test_lineage_names_the_row_that_fed_the_record(two_feeds, gen, bearer):
    sync(gen, "erp", "sites")
    site = gen.execute("SELECT id FROM widget").fetchone()["id"]
    r = client.get(f"/lineage/site/{site}", headers=bearer("alice")).json()["data"]
    (fed,) = r["fed_by"]
    # natural_key arrives in the ledger's CANONICAL serialization — the same
    # string that makes re-runs idempotent, not a prettified copy of it
    assert (fed["source_system"], fed["feed"], fed["natural_key"]) == \
        ("erp", "sites", '["S1"]')


def test_lineage_is_gated_on_seeing_the_object_itself(two_feeds, gen, bearer):
    """Provenance describes the record; a caller who may not read the row is
    not owed the fact that it exists. Scope the type, grant alice nothing."""
    sync(gen, "erp", "sites")
    gen.execute("UPDATE object_type SET row_scope_column='site_code' "
                "WHERE api_name='site'")
    from ontology_engine.generator import apply_plan, build_plan
    apply_plan(gen, build_plan(gen))
    site = gen.execute("SELECT id FROM widget").fetchone()["id"]
    assert client.get(f"/lineage/site/{site}",
                      headers=bearer("alice")).status_code == 404


def test_lineage_redacts_a_personal_natural_key(two_feeds, gen, bearer):
    """The ledger stores the key verbatim (idempotency needs the exact
    string); the READ path must redact it when the feed keys on a pii-flagged
    property — the sa_id-keyed feed is the realistic case, and provenance must
    not hand app_read the identifier column masking hides."""
    from ontology_engine import auth
    from ontology_engine.privacy import REDACTED
    gen.execute("UPDATE property SET pii_flag = true WHERE api_name = 'site_code'")
    sync(gen, "erp", "sites")
    site = gen.execute("SELECT id FROM widget").fetchone()["id"]

    fed = client.get(f"/lineage/site/{site}",
                     headers=bearer("alice")).json()["data"]["fed_by"][0]
    assert fed["natural_key"] == REDACTED
    assert "S1" not in str(fed)

    cleared = client.get(f"/lineage/site/{site}",
                         headers=bearer("dr.x", auth.PII_ROLE)).json()["data"]["fed_by"][0]
    assert cleared["natural_key"] == '["S1"]', "redaction, not deletion"
