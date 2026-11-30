"""The Citizen Service Performance Index: each test pins one property the index
must have before anyone manages by it.

  * a busy facility is not penalised for being busy;
  * a tiny sample cannot top a ranking, and every score is shrunk;
  * closing tickets does not raise Resolution — only confirmed fixes do;
  * an overdue OPEN incident counts as a failure (no survivorship bias);
  * repeats on one asset lower Reliability;
  * door-scan "instant" visits are excluded and flagged;
  * area rates use census population;
  * rankings report their sensitivity to the weights;
  * published figures are audited, immutable, and trendable per method.

Facts are inserted at the SQL level: the index is a read-side computation, and
the lifecycle that produces these rows is test_municipal_pack.py's job.
"""

import datetime
import itertools

import pytest

import packs.municipal.functions  # noqa: F401
from ontology_engine import engine
from ontology_engine.errors import RevalidationError
from ontology_engine.generator import apply_plan, build_plan
from packs.municipal import index, pack
from packs.municipal.instances import johannesburg

TZ = index.TZ
DEC, JAN = datetime.date(2026, 12, 1), datetime.date(2027, 1, 1)
NOV = datetime.date(2026, 11, 1)
AS_OF = datetime.datetime(2027, 1, 5, tzinfo=TZ)
D = datetime.timedelta(days=1)
H = datetime.timedelta(hours=1)
_seq = itertools.count(1)


@pytest.fixture
def city(gen):
    pack.load(gen)
    apply_plan(gen, build_plan(gen))
    johannesburg.load(gen)
    return gen


def _id(conn, table, col, val):
    return conn.execute(f"SELECT id FROM {table} WHERE {col}=%s", (val,)).fetchone()["id"]


def _visit(conn, facility, minutes, outcome="helped", rating=None, day=10, counters=None,
           month=12):
    arrived = datetime.datetime(2026, month, day, 9, tzinfo=TZ)
    conn.execute(
        "INSERT INTO mu_service_visit (visit_token, arrived_at, left_at, minutes_on_site, "
        "  outcome, rating, counters_open_observed, facility_id) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
        (f"V-{next(_seq):06d}", arrived, arrived + datetime.timedelta(minutes=minutes),
         minutes, outcome, rating, counters, _id(conn, "mu_facility", "facility_code", facility)))


def _incident(conn, *, service="SVC-CUSTOMER", facility=None, ward=None, asset=None,
              reported=datetime.datetime(2026, 12, 2, 8, tzinfo=TZ), acked_after=None,
              closed_after=None, service_state="unknown", subcategory="waiting_time"):
    std = {"SVC-CUSTOMER": (24, 120), "SVC-WATER-LEAK": (4, 48)}[service]
    closed = reported + closed_after if closed_after is not None else None
    conn.execute(
        "INSERT INTO mu_incident (incident_number, title, category, subcategory, severity, "
        "  first_reported_at, problem_started_at, complaint_count, case_state, service_state, "
        "  ack_due_at, resolve_due_at, acknowledged_at, closed_at, reopen_count, "
        "  escalation_level, service_id, facility_id, ward_id, asset_id) "
        "VALUES (%s,'t','municipal_offices',%s,'medium',%s,%s,1,%s,%s,%s,%s,%s,%s,0,0,%s,%s,%s,%s)",
        (f"INC-T-{next(_seq):06d}", subcategory, reported, reported,
         "closed" if closed else "assigned", service_state,
         reported + std[0] * H, reported + std[1] * H,
         reported + acked_after if acked_after is not None else None, closed,
         _id(conn, "mu_service", "service_code", service),
         _id(conn, "mu_facility", "facility_code", facility) if facility else None,
         _id(conn, "mu_ward", "ward_number", ward) if ward else None,
         asset))


def _rows(conn, **kw):
    return {(r["level"], r["subject_code"]): r
            for r in index.compute(conn, DEC, JAN, as_of=AS_OF, **kw)}


def test_a_busy_facility_is_not_penalised_for_volume(city):
    for i in range(100):
        _visit(city, "CSC-E-01", 30 if i < 70 else 150)
    for i in range(10):
        _visit(city, "CSC-E-02", 30 if i < 7 else 150)
    for fac, n in (("CSC-E-01", 10), ("CSC-E-02", 1)):
        for _ in range(n):
            engine.execute(city, "register_complaint", {
                "channel": "web", "channel_address": f"r{next(_seq)}@example.org",
                "consent_version": "v1", "facility_code": fac,
                "received_at": "2026-12-10T10:00:00+02:00"}, "intake")
    rows = _rows(city)
    busy, quiet = rows[("facility", "CSC-E-01")], rows[("facility", "CSC-E-02")]
    assert busy["accessibility"] == quiet["accessibility"] == 70.0
    assert busy["detail"]["diagnostics"]["complaints_per_100_visits"] == \
        quiet["detail"]["diagnostics"]["complaints_per_100_visits"] == 10.0
    # but the busy facility's estimate is the more certain one
    b, q = busy["detail"]["band"]["accessibility"], quiet["detail"]["band"]["accessibility"]
    assert b[1] - b[0] < q[1] - q[0]


def test_a_tiny_sample_cannot_top_the_ranking(city):
    for i in range(50):
        _visit(city, "CSC-E-01", 30 if i < 40 else 150)
    for _ in range(3):
        _visit(city, "CSC-E-02", 20)                 # 3 of 3 perfect
    for _ in range(6):
        _visit(city, "DLTC-E-01", 20)                # 6 of 6 perfect
    rows = _rows(city)
    tiny = rows[("facility", "CSC-E-02")]
    assert tiny["accessibility"] is None
    assert "insufficient_data:accessibility" in tiny["detail"]["flags"]
    small = rows[("facility", "DLTC-E-01")]["accessibility"]
    assert 80 < small < 100                          # shrunk toward the city rate


def test_closing_tickets_does_not_raise_resolution(city):
    for _ in range(6):
        _incident(city, facility="CSC-E-01", acked_after=H, closed_after=24 * H,
                  service_state="claimed_restored")
    assert _rows(city)[("department", "RCS")]["resolution"] == 0.0

    city.execute("UPDATE mu_incident SET service_state='confirmed' WHERE incident_number IN "
                 "(SELECT incident_number FROM mu_incident ORDER BY incident_number LIMIT 3)")
    assert _rows(city)[("department", "RCS")]["resolution"] == 50.0


def test_an_overdue_open_incident_is_a_failure_not_missing_data(city):
    for _ in range(5):
        _incident(city, facility="CSC-E-01", acked_after=2 * H)      # on time
    for _ in range(5):
        _incident(city, facility="CSC-E-01")                         # never acknowledged
    r = _rows(city)[("department", "RCS")]
    assert r["detail"]["n"]["responsiveness"] == 10
    assert r["responsiveness"] == 50.0


def test_repeats_on_one_asset_lower_reliability(city):
    asset = city.execute(
        "INSERT INTO mu_asset (asset_ref, asset_type, ward_id) VALUES ('MAIN-77','water_main',%s) "
        "RETURNING id", (_id(city, "mu_ward", "ward_number", "E-W01"),)).fetchone()["id"]
    for i in range(6):
        _incident(city, service="SVC-WATER-LEAK", ward="E-W01", asset=asset,
                  reported=datetime.datetime(2026, 12, 1 + 3 * i, 8, tzinfo=TZ),
                  subcategory="burst_pipe")
    for i in range(6):   # six different, unrelated problems in another ward
        _incident(city, service="SVC-WATER-LEAK", ward="E-W02",
                  reported=datetime.datetime(2026, 12, 1 + 3 * i, 8, tzinfo=TZ),
                  subcategory="burst_pipe")
    rows = _rows(city)
    assert rows[("ward", "E-W01")]["reliability"] < rows[("ward", "E-W02")]["reliability"]
    assert rows[("ward", "E-W01")]["detail"]["n"]["reliability"] == 6


def test_door_scan_visits_are_excluded_and_flagged(city):
    for _ in range(10):
        _visit(city, "CSC-E-01", 40, rating=3)
    for _ in range(5):
        _visit(city, "CSC-E-01", 0, rating=5)        # scanned in and out at once
    r = _rows(city)[("facility", "CSC-E-01")]
    assert r["detail"]["n"]["accessibility"] == 10
    assert r["detail"]["n"]["experience"] == 10      # the instant 5-star ratings don't count
    assert "implausible_visits" in r["detail"]["flags"]


def test_area_rates_use_census_population(city):
    for _ in range(8):
        _incident(city, service="SVC-WATER-LEAK", ward="E-W01", subcategory="burst_pipe")
    rows = _rows(city)
    assert rows[("ward", "E-W01")]["detail"]["diagnostics"]["incidents_per_10k_residents"] == 2.5
    # region E = 32 000 + 41 000 + 27 000 residents
    assert rows[("region", "E")]["detail"]["diagnostics"]["incidents_per_10k_residents"] == 0.8


def _two_facilities_with_four_dimensions(city):
    for fac, good in (("CSC-E-01", 8), ("CSC-E-02", 4)):
        for i in range(10):
            _visit(city, fac, 30 if i < good else 150, rating=5 if i < good else 2, counters=3)
        for i in range(6):
            _incident(city, facility=fac, acked_after=H if i < good - 2 else None,
                      subcategory=f"s{i}")


def test_rankings_report_their_weight_sensitivity(city):
    _two_facilities_with_four_dimensions(city)
    rows = _rows(city)
    best = rows[("facility", "CSC-E-01")]
    assert best["composite"] is not None
    assert best["detail"]["rank"]["equal_weights"] == 1
    assert best["detail"]["rank"]["of"] == 2
    lo, hi = best["detail"]["rank"]["range"]
    assert lo <= 1 <= hi
    assert best["detail"]["diagnostics"]["staffing_ratio"] == 0.5     # 3 open of 6 rostered


def test_published_scores_are_audited_immutable_and_trendable(city):
    _two_facilities_with_four_dimensions(city)
    for _ in range(6):
        _visit(city, "CSC-E-01", 30, rating=4, month=11)
    index.publish(city, NOV, DEC, "index.publisher", as_of=AS_OF)
    index.publish(city, DEC, JAN, "index.publisher", as_of=AS_OF)
    with pytest.raises(RevalidationError, match="already published"):
        index.publish(city, DEC, JAN, "index.publisher", as_of=AS_OF)

    series = index.trend(city, "facility", "CSC-E-01")
    assert [r["period_start"] for r in series] == [NOV, DEC]
    assert series[1]["composite"] is not None
    assert city.execute(
        "SELECT count(*) AS n FROM audit_log WHERE action_api_name='record_index_snapshot'"
    ).fetchone()["n"] == city.execute("SELECT count(*) AS n FROM mu_index_snapshot").fetchone()["n"]
