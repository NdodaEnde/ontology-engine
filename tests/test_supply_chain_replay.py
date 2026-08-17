"""Replay analysis correctness — the module the Tier 2 committed range rests on.

No database: replay is a pure offline analytic over record sequences, so these
run whether or not Postgres is up. The tests attack the two things that would
make the analysis dishonest rather than merely wrong — lookahead, and a
manufactured confidence band.
"""

from dataclasses import replace
from datetime import date, timedelta

import pytest

from packs.supply_chain.replay import (
    MIN_EVENTS_FOR_BAND,
    Consumption,
    History,
    ReplayParams,
    SiteProfile,
    SkuProfile,
    StockObservation,
    WriteOff,
    _as_of,
    adjudicate,
    alert_time,
    band_for,
    replay,
    score,
)
from packs.supply_chain.synthetic import generate

PARAMS = ReplayParams()

# Gated even with Postgres down — see the `nodb` marker in pytest.ini.
pytestmark = pytest.mark.nodb


# conftest lays the schema and truncates tables before every test, autouse. That
# is right for the engine suite and wrong here: replay holds no connection by
# design, and requiring Postgres to test a pure function would hide a regression
# behind an unrelated outage. Shadow both fixtures for this module only.
@pytest.fixture(scope="session", autouse=True)
def schema():
    yield


@pytest.fixture(autouse=True)
def clean():
    yield


# --- the oracle: planted truth is recovered ---------------------------------

def test_planted_truth_is_recovered_exactly():
    """The whole point of planting ground truth: precision and recall are
    measured, not asserted."""
    history, truth = generate()
    result = replay(history, PARAMS)
    s = score(result, truth)

    assert s.recall == 1.0, f"missed planted opportunities: {s}"
    assert s.precision == 1.0, f"invented opportunities that were not there: {s}"
    assert s.false_positive_rate == 0.0


def test_unrescuable_families_fail_for_their_own_reasons():
    """A bug that collapses the three unrescuable families into one generic
    'no' would still pass a pass/fail check — so assert the REASONS."""
    history, _ = generate()
    result = replay(history, PARAMS)
    reasons = {}
    for v in result.verdicts:
        reasons.setdefault(v.write_off.batch[:3], set()).add(v.reason)

    assert reasons["RES"] == {"rescuable"}
    assert reasons["NOT"] == {"no_time"}
    assert reasons["NOD"] == {"no_demand"}


def test_rescuable_fraction_is_value_weighted_not_count_weighted():
    """SKU_SOLO is 900/unit against SKU_COMMON at 40, so a count-weighted
    fraction and a value-weighted one differ sharply. The commitment is
    commercial, so the headline must be value."""
    history, _ = generate()
    result = replay(history, PARAMS)

    rescuable_count = sum(1 for v in result.verdicts if v.rescuable)
    count_fraction = rescuable_count / len(result.verdicts)

    assert result.rescuable_fraction != pytest.approx(count_fraction, abs=0.05)
    assert 0.0 < result.rescuable_fraction < 1.0
    assert result.rescuable_value < result.total_value


# --- no lookahead: the invariant the commercial commitment rests on ---------

def test_perturbing_post_alert_data_does_not_change_the_verdict():
    """The perturbation test. Anything recorded after alert time is future
    knowledge; changing it must not move a single verdict."""
    history, _ = generate()
    before = replay(history, PARAMS)

    # Add observations recorded AFTER every alert would have fired.
    late = date(2027, 1, 1)
    noise = tuple(
        StockObservation("HOSP_B", "SKU_COMMON", f"LATE{i}", 9999.0,
                         expiry=late + timedelta(days=200),
                         observed_at=late, recorded_at=late)
        for i in range(20)
    )
    after = replay(replace(history, stock=history.stock + noise), PARAMS)

    assert [v.rescuable for v in after.verdicts] == [v.rescuable for v in before.verdicts]
    assert after.rescuable_fraction == before.rescuable_fraction


def test_retroactive_expiry_correction_does_not_move_the_alert():
    """Structural leakage, not value leakage: a source that corrects an expiry
    date weeks later must not change the alert we would ACTUALLY have raised.
    Filtering on effective time alone would let this through."""
    history, _ = generate()
    w = next(w for w in history.write_offs if w.batch.startswith("RES"))
    original = alert_time(history, w, PARAMS)

    first = next(s for s in history.stock if s.batch == w.batch)
    corrected = StockObservation(
        site=first.site, sku=first.sku, batch=first.batch, quantity=first.quantity,
        expiry=first.expiry + timedelta(days=365),      # "actually it lasts a year longer"
        observed_at=first.observed_at,                   # back-dated effective time
        recorded_at=first.recorded_at + timedelta(days=45),   # but learned much later
    )
    patched = replace(history, stock=history.stock + (corrected,))

    assert alert_time(patched, w, PARAMS) == original


def test_as_of_requires_both_effective_and_entry_time():
    """The primitive itself. Either clause alone admits records the analysis had
    no right to see."""
    when = date(2026, 1, 1)
    occurred_but_unrecorded = Consumption("S", "K", 1.0,
                                          occurred_at=when - timedelta(days=5),
                                          recorded_at=when + timedelta(days=5))
    recorded_but_future = Consumption("S", "K", 1.0,
                                      occurred_at=when + timedelta(days=5),
                                      recorded_at=when - timedelta(days=5))
    visible = Consumption("S", "K", 1.0,
                          occurred_at=when - timedelta(days=5),
                          recorded_at=when - timedelta(days=1))

    got = _as_of([occurred_but_unrecorded, recorded_but_future, visible],
                 when, "occurred_at")
    assert got == [visible]


def test_stock_never_seen_before_write_off_is_not_rescuable():
    """You cannot rescue what you never saw. A write-off with no prior
    observation must be 'never_visible', not silently counted as opportunity."""
    history, _ = generate()
    ghost = WriteOff("HOSP_A", "SKU_COMMON", "GHOST", 40.0, 1600.0,
                     occurred_at=date(2026, 3, 1), recorded_at=date(2026, 3, 4))
    v = adjudicate(history, ghost, PARAMS)
    assert not v.rescuable
    assert v.reason == "never_visible"


# --- the band must state its own limits ------------------------------------

def test_band_has_support_and_is_two_sided():
    history, _ = generate()
    result = replay(history, PARAMS)
    band = result.bands[0]

    assert band.alert_class == "expiry_risk"
    assert band.events >= MIN_EVENTS_FOR_BAND
    assert not band.low_confidence
    assert band.lower <= band.weekly_mean <= band.upper


def test_thin_support_is_reported_low_confidence_not_precise():
    """A class that fired 9 times in a year has no weekly band. Manufacturing
    one would put false precision into a contractual condition."""
    start, end = date(2025, 8, 1), date(2026, 7, 31)
    sparse = [start + timedelta(days=30 * i) for i in range(9)]

    band = band_for("cold_chain_breach", sparse, start, end)

    assert band.events == 9
    assert band.low_confidence
    assert band.lower == 0.0 and band.upper == 0.0
    assert "report-only" in band.note


def test_quiet_weeks_count_as_zero():
    """Bucketing must span the whole window. Dropping empty weeks would inflate
    the lower bound and make a normal quiet week look like a condition breach."""
    start, end = date(2026, 1, 1), date(2026, 12, 31)
    clustered = [start + timedelta(days=i) for i in range(40)]   # all in ~6 weeks

    band = band_for("expiry_risk", clustered, start, end)

    assert band.events == 40
    assert band.lower == 0.0          # most weeks of the year saw nothing
    assert band.weekly_mean < 1.0


# --- adjudication boundaries ------------------------------------------------

def test_transfer_lead_time_is_the_binding_constraint_at_the_margin():
    """Days-to-expiry just under the transfer lead is unrescuable; just over it
    is a demand question, not a time one."""
    seen = date(2026, 1, 1)
    sites = {"A": SiteProfile("A"), "B": SiteProfile("B")}
    skus = {"K": SkuProfile("K", "general")}

    def build(days_to_expiry):
        expiry = seen + timedelta(days=days_to_expiry)
        stock = (
            StockObservation("A", "K", "B1", 10.0, expiry, seen, seen),
            StockObservation("B", "K", "COVER", 1.0, expiry + timedelta(days=200),
                             seen, seen),
        )
        cons = tuple(
            Consumption("B", "K", 35.0, seen - timedelta(days=7 * i),
                        seen - timedelta(days=7 * i))
            for i in range(1, 13)
        )
        w = WriteOff("A", "K", "B1", 10.0, 400.0, expiry, expiry)
        return History(stock, cons, (w,), skus, sites), w

    # alert_lead 90 > days_to_expiry, so alert fires at first sight either way.
    p = ReplayParams(alert_lead_days=90, transfer_lead_days=7)

    h_short, w_short = build(6)
    assert adjudicate(h_short, w_short, p).reason == "no_time"

    h_long, w_long = build(60)
    assert adjudicate(h_long, w_long, p).rescuable


def test_cold_chain_sku_cannot_route_through_an_incapable_site():
    """CLINIC_C has no cold chain. A cold SKU must not be counted rescuable on
    the strength of demand there."""
    seen = date(2026, 1, 1)
    expiry = seen + timedelta(days=120)
    sites = {"A": SiteProfile("A", True), "C": SiteProfile("C", cold_chain_capable=False)}
    skus = {"K": SkuProfile("K", "cold", cold_chain=True)}
    stock = (StockObservation("A", "K", "B1", 5.0, expiry, seen, seen),)
    cons = tuple(
        Consumption("C", "K", 70.0, seen - timedelta(days=7 * i),
                    seen - timedelta(days=7 * i))
        for i in range(1, 13)
    )
    w = WriteOff("A", "K", "B1", 5.0, 1750.0, expiry, expiry)
    h = History(stock, cons, (w,), skus, sites)

    v = adjudicate(h, w, ReplayParams())
    assert not v.rescuable
    assert v.reason == "no_demand"      # C is excluded before demand is considered


def test_receiving_site_own_stock_is_netted_off():
    """A site already holding plenty cannot absorb more. Ignoring own stock is
    the classic way a replay overstates the opportunity."""
    seen = date(2026, 1, 1)
    expiry = seen + timedelta(days=100)
    sites = {"A": SiteProfile("A"), "B": SiteProfile("B")}
    skus = {"K": SkuProfile("K", "general")}
    cons = tuple(
        Consumption("B", "K", 7.0, seen - timedelta(days=7 * i),
                    seen - timedelta(days=7 * i))
        for i in range(1, 13)
    )
    w = WriteOff("A", "K", "B1", 60.0, 2400.0, expiry, expiry)

    lean = History(
        (StockObservation("A", "K", "B1", 60.0, expiry, seen, seen),
         StockObservation("B", "K", "COVER", 1.0, expiry, seen, seen)),
        cons, (w,), skus, sites)
    glutted = History(
        (StockObservation("A", "K", "B1", 60.0, expiry, seen, seen),
         StockObservation("B", "K", "COVER", 500.0, expiry, seen, seen)),
        cons, (w,), skus, sites)

    assert adjudicate(lean, w, ReplayParams()).rescuable
    assert not adjudicate(glutted, w, ReplayParams()).rescuable


def test_result_is_deterministic_for_a_seed():
    """A committed range must not move between runs of the same analysis."""
    a, _ = generate(seed=11)
    b, _ = generate(seed=11)
    assert replay(a, PARAMS).rescuable_fraction == replay(b, PARAMS).rescuable_fraction
