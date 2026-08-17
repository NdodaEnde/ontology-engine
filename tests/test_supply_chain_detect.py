"""Detection — stock in, alerts out.

The claim under test is not "alerts appear". It is that detection asks the SAME
question replay asked, so the Discovery number keeps describing the pilot: both
call `viability.assess`, and an alert is raised only where that function names a
partner who could actually absorb the stock.
"""

from datetime import date, timedelta

import pytest

import packs.supply_chain.functions  # noqa: F401 — registers the domain functions
from ontology_engine import engine
from ontology_engine.errors import RevalidationError
from ontology_engine.generator import apply_plan, build_plan
from packs.supply_chain import pack
from packs.supply_chain.detect import detect_expiry_risk, detect_stock_out, sweep


@pytest.fixture
def stocked(gen):
    pack.load(gen)
    apply_plan(gen, build_plan(gen))
    gen.execute("ALTER SEQUENCE alert_number_seq RESTART WITH 1")
    gen.execute("ALTER SEQUENCE instruction_number_seq RESTART WITH 1")
    return gen


def add_site(conn, code, *, cold=True):
    return conn.execute(
        "INSERT INTO sc_site (site_code, name, cold_chain_capable) "
        "VALUES (%s,%s,%s) RETURNING id", (code, code, cold)).fetchone()["id"]


def add_sku(conn, code, *, unit_value=40.0, cold=False):
    return conn.execute(
        "INSERT INTO sc_sku (sku_code, name, unit_value, cold_chain) "
        "VALUES (%s,%s,%s,%s) RETURNING id", (code, code, unit_value, cold)).fetchone()["id"]


def add_stock(conn, site_id, sku_id, qty, *, days_to_expiry=60, batch="B1", status="available"):
    batch_id = conn.execute(
        "INSERT INTO sc_batch (batch_number, expiry, sku_id) VALUES (%s,%s,%s) RETURNING id",
        (batch, date.today() + timedelta(days=days_to_expiry), sku_id)).fetchone()["id"]
    site_code = conn.execute("SELECT site_code FROM sc_site WHERE id=%s",
                             (site_id,)).fetchone()["site_code"]
    sku_code = conn.execute("SELECT sku_code FROM sc_sku WHERE id=%s",
                            (sku_id,)).fetchone()["sku_code"]
    return conn.execute(
        "INSERT INTO sc_inventory_position (site_code, sku_code, batch_number, quantity, "
        "  status, observed_at, recorded_at, site_id, sku_id, batch_id) "
        "VALUES (%s,%s,%s,%s,%s, now(), now(), %s,%s,%s) RETURNING id",
        (site_code, sku_code, batch, qty, status, site_id, sku_id, batch_id)
    ).fetchone()["id"]


def add_demand(conn, site_id, sku_id, per_day, *, weeks=12):
    for w in range(1, weeks + 1):
        when = f"now() - interval '{7 * w} days'"
        conn.execute(
            f"INSERT INTO sc_demand_signal (site_code, sku_code, quantity, occurred_at, "
            f"  recorded_at, site_id, sku_id) "
            f"SELECT st.site_code, sk.sku_code, %s, {when}, {when}, st.id, sk.id "
            f"  FROM sc_site st, sc_sku sk WHERE st.id=%s AND sk.id=%s",
            (per_day * 7, site_id, sku_id))


def alerts(conn):
    return conn.execute(
        "SELECT * FROM sc_alert ORDER BY alert_number").fetchall()


# --- expiry risk ------------------------------------------------------------

def test_an_absorbable_expiry_raises_an_alert_naming_the_partner(stocked):
    a = add_site(stocked, "HOSP_A")
    b = add_site(stocked, "HOSP_B")
    sku = add_sku(stocked, "CEFTRIAXONE", unit_value=40.0)
    add_stock(stocked, a, sku, 50, days_to_expiry=60)
    add_demand(stocked, b, sku, per_day=4.0)

    result = detect_expiry_risk(stocked, "detector")

    assert result["raised"] == 1
    (alert,) = alerts(stocked)
    assert alert["alert_class"] == "expiry_risk"
    assert "HOSP_B" in alert["recommendation"]      # names WHO can take it
    assert alert["context"]["partner_site"] == "HOSP_B"
    assert float(alert["value_at_risk"]) == 2000.0  # 50 x R40


def test_an_expiry_nobody_can_absorb_raises_nothing(stocked):
    """No action path, no alert. The loss belongs in the baseline, not in a queue
    as an alert whose only honest recommendation is 'nothing'."""
    a = add_site(stocked, "HOSP_A")
    add_site(stocked, "HOSP_B")
    sku = add_sku(stocked, "RARE_ITEM")
    add_stock(stocked, a, sku, 50, days_to_expiry=60)   # nobody consumes it

    result = detect_expiry_risk(stocked, "detector")

    assert result["raised"] == 0
    assert result["no_viable_action"] == 1
    assert alerts(stocked) == []


def test_too_little_time_to_transfer_raises_nothing(stocked):
    a = add_site(stocked, "HOSP_A")
    b = add_site(stocked, "HOSP_B")
    sku = add_sku(stocked, "CEFTRIAXONE")
    add_stock(stocked, a, sku, 10, days_to_expiry=3)     # under the transfer lead
    add_demand(stocked, b, sku, per_day=10.0)

    assert detect_expiry_risk(stocked, "detector")["raised"] == 0


def test_a_cold_chain_item_will_not_route_through_an_incapable_site(stocked):
    a = add_site(stocked, "HOSP_A", cold=True)
    c = add_site(stocked, "CLINIC_C", cold=False)
    sku = add_sku(stocked, "VACCINE", cold=True)
    add_stock(stocked, a, sku, 20, days_to_expiry=90)
    add_demand(stocked, c, sku, per_day=10.0)            # demand, but no cold chain

    assert detect_expiry_risk(stocked, "detector")["raised"] == 0


def test_quarantined_and_recalled_stock_is_not_alerted_on(stocked):
    a = add_site(stocked, "HOSP_A")
    b = add_site(stocked, "HOSP_B")
    sku = add_sku(stocked, "CEFTRIAXONE")
    add_stock(stocked, a, sku, 50, days_to_expiry=60, status="quarantined")
    add_demand(stocked, b, sku, per_day=4.0)

    assert detect_expiry_risk(stocked, "detector")["raised"] == 0

    stocked.execute("UPDATE sc_inventory_position SET status='available'")
    stocked.execute("UPDATE sc_batch SET recall_status='recalled'")
    assert detect_expiry_risk(stocked, "detector")["raised"] == 0


def test_a_receiving_site_already_glutted_is_not_a_partner(stocked):
    a = add_site(stocked, "HOSP_A")
    b = add_site(stocked, "HOSP_B")
    sku = add_sku(stocked, "CEFTRIAXONE")
    add_stock(stocked, a, sku, 50, days_to_expiry=60, batch="AT_RISK")
    add_demand(stocked, b, sku, per_day=4.0)
    add_stock(stocked, b, sku, 5000, days_to_expiry=400, batch="GLUT")

    assert detect_expiry_risk(stocked, "detector")["raised"] == 0


# --- the sweep is re-runnable ----------------------------------------------

def test_running_the_sweep_twice_does_not_duplicate_the_alert(stocked):
    """The same position is still at risk tomorrow. A queue that repeats itself
    is a queue people stop reading."""
    a = add_site(stocked, "HOSP_A")
    b = add_site(stocked, "HOSP_B")
    sku = add_sku(stocked, "CEFTRIAXONE")
    add_stock(stocked, a, sku, 50, days_to_expiry=60)
    add_demand(stocked, b, sku, per_day=4.0)

    first = detect_expiry_risk(stocked, "detector")
    second = detect_expiry_risk(stocked, "detector")

    assert first["raised"] == 1 and second["raised"] == 0
    assert second["already_open"] == 1
    assert len(alerts(stocked)) == 1


def test_the_duplicate_guard_lives_in_the_write_path_not_only_the_detector(stocked):
    """The detector is not the only caller, so the invariant is enforced where it
    cannot be routed around."""
    a = add_site(stocked, "HOSP_A")
    sku = add_sku(stocked, "CEFTRIAXONE")
    pos = add_stock(stocked, a, sku, 50)
    params = {"alert_class": "expiry_risk", "summary": "s", "recommendation": "r",
              "raised_on_type": "inventory_position", "raised_on_id": str(pos)}

    engine.execute(stocked, "raise_alert", params, "someone")
    with pytest.raises(RevalidationError, match="already open"):
        engine.execute(stocked, "raise_alert", params, "someone")


def test_a_resolved_alert_lets_the_condition_be_raised_again(stocked):
    """Resolved is not suppressed forever: if it recurs, it is news again."""
    a = add_site(stocked, "HOSP_A")
    sku = add_sku(stocked, "CEFTRIAXONE")
    pos = add_stock(stocked, a, sku, 50)
    params = {"alert_class": "expiry_risk", "summary": "s", "recommendation": "r",
              "raised_on_type": "inventory_position", "raised_on_id": str(pos)}
    engine.execute(stocked, "raise_alert", params, "someone")
    stocked.execute("UPDATE sc_alert SET state='resolved'")

    engine.execute(stocked, "raise_alert", params, "someone")
    assert len(alerts(stocked)) == 2


def test_alerts_without_a_target_are_not_deduplicated(stocked):
    """Manually raised alerts carry no target, and collapsing them on class alone
    would silently swallow a second, genuinely different report."""
    params = {"alert_class": "expiry_risk", "summary": "s", "recommendation": "r"}
    engine.execute(stocked, "raise_alert", params, "someone")
    engine.execute(stocked, "raise_alert", params, "someone")
    assert len(alerts(stocked)) == 2


# --- projected stock-out ----------------------------------------------------

def test_a_site_running_out_gets_an_alert_naming_a_donor(stocked):
    a = add_site(stocked, "HOSP_A")
    b = add_site(stocked, "HOSP_B")
    sku = add_sku(stocked, "PARACETAMOL")
    add_demand(stocked, a, sku, per_day=10.0)
    add_stock(stocked, a, sku, 20, days_to_expiry=200)        # 2 days of cover
    add_stock(stocked, b, sku, 900, days_to_expiry=300, batch="B2")

    result = detect_stock_out(stocked, "detector")

    assert result["raised"] == 1
    alert = next(a for a in alerts(stocked)
                 if a["alert_class"] == "stock_out_projection")
    assert "HOSP_B" in alert["recommendation"]
    assert alert["severity"] == "high"


def test_with_no_donor_the_recommendation_falls_back_to_reordering(stocked):
    """Always something actionable — a projection with no proposed response is a
    worry, not an alert."""
    a = add_site(stocked, "HOSP_A")
    sku = add_sku(stocked, "PARACETAMOL")
    add_demand(stocked, a, sku, per_day=10.0)
    add_stock(stocked, a, sku, 20, days_to_expiry=200)
    supplier = stocked.execute(
        "INSERT INTO sc_supplier (supplier_code, name, lead_time_days) "
        "VALUES ('S1','Acme Pharma',5) RETURNING id").fetchone()["id"]
    stocked.execute(
        "INSERT INTO sc_purchase_order (po_number, supplier_id, sku_id, site_id) "
        "VALUES ('PO1',%s,%s,%s)", (supplier, sku, a))

    detect_stock_out(stocked, "detector")

    alert = next(a for a in alerts(stocked)
                 if a["alert_class"] == "stock_out_projection")
    assert "Acme Pharma" in alert["recommendation"]
    assert "lead time 5 days" in alert["recommendation"]


def test_an_adequately_covered_site_raises_nothing(stocked):
    a = add_site(stocked, "HOSP_A")
    sku = add_sku(stocked, "PARACETAMOL")
    add_demand(stocked, a, sku, per_day=1.0)
    add_stock(stocked, a, sku, 500, days_to_expiry=300)

    result = detect_stock_out(stocked, "detector")
    assert result["raised"] == 0 and result["adequately_covered"] == 1


def test_expired_stock_does_not_count_as_cover(stocked):
    """Holding 500 units that expired last week is not cover, and treating it as
    cover is how a stock-out arrives unannounced."""
    a = add_site(stocked, "HOSP_A")
    sku = add_sku(stocked, "PARACETAMOL")
    add_demand(stocked, a, sku, per_day=10.0)
    add_stock(stocked, a, sku, 500, days_to_expiry=-7, batch="EXPIRED")

    assert detect_stock_out(stocked, "detector")["raised"] == 1


# --- the whole sweep --------------------------------------------------------

def test_sweep_runs_every_detector_and_each_alert_is_audited(stocked):
    a = add_site(stocked, "HOSP_A")
    b = add_site(stocked, "HOSP_B")
    sku = add_sku(stocked, "CEFTRIAXONE")
    add_stock(stocked, a, sku, 50, days_to_expiry=60)
    add_demand(stocked, b, sku, per_day=4.0)
    add_demand(stocked, a, sku, per_day=10.0)

    results = sweep(stocked, "detector")

    assert {r["alert_class"] for r in results} == {"expiry_risk", "stock_out_projection"}
    audited = stocked.execute(
        "SELECT count(*) AS c FROM audit_log WHERE action_api_name = 'raise_alert'"
    ).fetchone()["c"]
    assert audited == sum(r["raised"] for r in results) > 0


def test_every_raised_alert_carries_an_executable_recommendation(stocked):
    """Tier 1, checked against everything detection produces rather than one case."""
    a = add_site(stocked, "HOSP_A")
    b = add_site(stocked, "HOSP_B")
    for i, code in enumerate(("SKU_A", "SKU_B", "SKU_C")):
        sku = add_sku(stocked, code)
        add_stock(stocked, a, sku, 30, days_to_expiry=45 + i, batch=f"B{i}")
        add_demand(stocked, b, sku, per_day=5.0)
        add_demand(stocked, a, sku, per_day=8.0)

    sweep(stocked, "detector")

    raised = alerts(stocked)
    assert raised
    for alert in raised:
        assert alert["recommendation"] and alert["recommendation"].strip()
        assert any(ch.isdigit() for ch in alert["recommendation"]), \
            "a recommendation with no quantity or site is not executable"
