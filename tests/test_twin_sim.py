"""Step 5, the arithmetic: what-if simulation with a bed limit, and theatre
list planning. Pure — no database (the engine-backed path is test_twin_engine)."""

from datetime import datetime, timedelta

import pytest

from packs.healthcare import occupancy as occ
from packs.healthcare.adt_synthetic import generate
from packs.healthcare.theatre_plan import Session, WaitingCase, plan

pytestmark = pytest.mark.nodb


@pytest.fixture(scope="session", autouse=True)
def schema():
    yield


@pytest.fixture(autouse=True)
def clean():
    yield


@pytest.fixture(scope="module")
def stays():
    events, _ = generate()
    return occ.stays_from_events(events)[0]


WINDOW = dict(ward="MED1", train_start=datetime(2025, 1, 6), train_end=datetime(2025, 9, 1),
              horizon_start=datetime(2025, 9, 1), horizon_end=datetime(2025, 9, 29), runs=100)


# ── what-if ──────────────────────────────────────────────────────────────────
def test_more_beds_means_fewer_patients_without_one(stays):
    tight = occ.simulate(stays, beds=4, **WINDOW)
    roomy = occ.simulate(stays, beds=14, **WINDOW)
    assert tight["refused_arrivals"][50] > roomy["refused_arrivals"][50]
    assert tight["hours_full"][50] > roomy["hours_full"][50]
    assert roomy["chance_of_any_refusal"] < tight["chance_of_any_refusal"]


def test_more_arrivals_fill_the_ward_and_shorter_stays_empty_it(stays):
    base = occ.simulate(stays, beds=8, **WINDOW)
    busier = occ.simulate(stays, beds=8, arrival_factor=1.5, **WINDOW)
    quicker = occ.simulate(stays, beds=8, los_factor=0.6, **WINDOW)
    assert busier["occupancy"][50] > base["occupancy"][50]
    assert busier["refused_arrivals"][50] >= base["refused_arrivals"][50]
    assert quicker["occupancy"][50] < base["occupancy"][50]


def test_the_same_seed_gives_the_same_answer(stays):
    assert occ.simulate(stays, beds=6, **WINDOW) == occ.simulate(stays, beds=6, **WINDOW)


def test_occupancy_never_exceeds_the_beds_when_the_ward_starts_within_them(stays):
    r = occ.simulate(stays, beds=12, **WINDOW)
    assert r["starts_over_capacity_by"] == 0
    assert max(r["median_occupancy_by_hour"]) <= 100.0


def test_a_ward_already_over_the_scenarios_beds_says_so(stays):
    r = occ.simulate(stays, beds=1, **WINDOW)
    assert r["starts_over_capacity_by"] > 0


def test_no_history_is_said_not_invented(stays):
    r = occ.simulate(stays, beds=6, **{**WINDOW, "ward": "NOWHERE"})
    assert "error" in r


# ── theatre list planning ────────────────────────────────────────────────────
DAY = datetime(2026, 11, 3, 8, 0)


def _session(sid="S1", hours=4, surgeon=None, theatre="T1"):
    return Session(sid, theatre, DAY, DAY + timedelta(hours=hours), surgeon)


def test_an_urgent_case_is_never_left_out_for_a_routine_one():
    cases = [WaitingCase("routine-long-wait", 200, urgency=3, waited_days=400),
             WaitingCase("urgent", 200, urgency=1, waited_days=2)]
    result = plan([_session()], cases, turnover_minutes=20)
    assert [c["case"] for c in result["lists"][0]["cases"]] == ["urgent"]
    assert result["unscheduled"][0]["case"] == "routine-long-wait"


def test_within_a_class_the_longest_waiting_goes_first():
    cases = [WaitingCase("waited-30", 200, 2, 30), WaitingCase("waited-300", 200, 2, 300)]
    result = plan([_session()], cases, turnover_minutes=20)
    assert [c["case"] for c in result["lists"][0]["cases"]] == ["waited-300"]


def test_turnover_is_counted_between_cases():
    # 2 x 115 + one 20-minute turnover = 250 > 240: only one fits
    cases = [WaitingCase("a", 115, 2, 10), WaitingCase("b", 115, 2, 9)]
    assert len(plan([_session()], cases, turnover_minutes=20)["lists"][0]["cases"]) == 1
    assert len(plan([_session()], cases, turnover_minutes=10)["lists"][0]["cases"]) == 2


def test_a_case_goes_only_to_its_own_surgeons_session():
    sessions = [_session("S-ndlovu", surgeon="Dr Ndlovu"), _session("S-pillay", surgeon="Dr Pillay", theatre="T2")]
    result = plan(sessions, [WaitingCase("c", 90, 2, 5, surgeon="Dr Pillay")], turnover_minutes=20)
    placed = {lst["session"]: [c["case"] for c in lst["cases"]] for lst in result["lists"]}
    assert placed == {"S-ndlovu": [], "S-pillay": ["c"]}


def test_cases_are_laid_out_in_time_with_turnover():
    cases = [WaitingCase("x", 60, 1, 0), WaitingCase("y", 90, 2, 0)]
    rows = plan([_session()], cases, turnover_minutes=15)["lists"][0]["cases"]
    assert [r["starts_at"][11:16] for r in rows] == ["08:00", "09:15"]


def test_a_case_too_long_for_any_session_says_why():
    result = plan([_session(hours=2)], [WaitingCase("huge", 300, 1, 0)], turnover_minutes=20)
    assert "long enough" in result["unscheduled"][0]["reason"]


def test_a_realistic_week_solves_with_many_urgency_classes():
    sessions = [Session(f"S{d}{t}", f"T{t}", DAY + timedelta(days=d), DAY + timedelta(days=d, hours=8))
                for d in range(5) for t in range(3)]
    cases = [WaitingCase(f"c{i}", 45 + (i * 37) % 180, urgency=1 + i % 5, waited_days=(i * 53) % 500)
             for i in range(150)]
    result = plan(sessions, cases, turnover_minutes=20, time_limit_s=20)
    assert result["status"] in ("optimal", "feasible")
    placed = sum(len(lst["cases"]) for lst in result["lists"])
    assert placed + len(result["unscheduled"]) == 150
    for lst in result["lists"]:                                   # nothing overruns
        n = len(lst["cases"])
        assert lst["minutes_used"] + 20 * max(0, n - 1) <= lst["minutes_available"]
    left = {u["urgency"] for u in result["unscheduled"]}
    placed_urgency = {c["urgency"] for lst in result["lists"] for c in lst["cases"]}
    assert not left or min(left) >= 1                              # sanity
    assert 1 in placed_urgency


def test_the_same_input_always_gives_the_same_list():
    sessions = [_session("AM-1", hours=4.5), _session("AM-2", hours=5, theatre="T2")]
    cases = [WaitingCase(f"c{i}", m, u, w) for i, (m, u, w) in enumerate(
        [(90, 1, 3), (150, 2, 210), (60, 3, 400), (120, 2, 35), (200, 3, 90), (45, 1, 1)])]
    runs = [plan(sessions, cases, turnover_minutes=20) for _ in range(5)]
    assert all(r == runs[0] for r in runs)
