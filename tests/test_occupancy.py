"""Ward occupancy from ADT — the mechanism behind the bed decision.

Everything here runs against planted ground truth, because real ADT offers no
independent census to check a computed one against: a bug that silently loses
every third transfer produces output that looks entirely reasonable.

The three claims under test are the three the proposal commits to — every ward
movement counted in the ward it touched, peaks that averages hide, and a
backtest that cannot see past its own split point.

No database: this is arithmetic over an event stream.
"""

from datetime import datetime, timedelta

import pytest

from packs.healthcare.adt_synthetic import generate
from packs.healthcare.occupancy import (
    ADMIT,
    CARRY,
    CENSOR,
    DISCHARGE,
    EXCLUDE,
    TRANSFER,
    AdtEvent,
    arrival_pattern,
    as_of,
    backtest,
    census_at,
    census_series,
    hours_at_or_above,
    los_hours,
    occupancy_series,
    percentiles,
    stays_from_events,
    summarise,
    ward_series,
)

pytestmark = pytest.mark.nodb


@pytest.fixture(scope="session", autouse=True)
def schema():
    yield


@pytest.fixture(autouse=True)
def clean():
    yield


@pytest.fixture
def history():
    return generate()


def ev(encounter, kind, when, ward=None, recorded=None, **kw):
    return AdtEvent(encounter=encounter, kind=kind, ward=ward, occurred_at=when,
                    recorded_at=recorded or when, **kw)


T0 = datetime(2026, 3, 1, 8, 0)


# --- transfers are segments, not an attribute -------------------------------

def test_a_stay_crossing_three_wards_is_counted_in_all_three(history):
    """The claim the demo makes out loud. A spreadsheet built on admission and
    discharge dates gives all sixty hours to SURG3."""
    events, truth = history
    stays, _ = stays_from_events(events, window_end=truth["end"])
    crossing = [s for s in stays if s.encounter == truth["crosser"]["encounter"]]

    assert len(crossing) == truth["crosser"]["segments"]
    assert tuple(s.ward for s in crossing) == truth["crosser"]["wards"]
    assert tuple(round(s.hours()) for s in crossing) == truth["crosser"]["hours"]


def test_the_crossing_patient_occupies_exactly_one_ward_at_a_time(history):
    """Counted in each ward it touched, but never in two at once — the other way
    to get transfers wrong is to double-count the boundary."""
    events, truth = history
    stays, _ = stays_from_events(events, window_end=truth["end"])
    mine = [s for s in stays if s.encounter == truth["crosser"]["encounter"]]
    t0 = truth["crosser"]["admitted_at"]

    for offset, expected in ((1, "SURG3"), (13, "ICU"), (40, "MED1")):
        here = [s for s in mine if s.covers(t0 + timedelta(hours=offset))]
        assert len(here) == 1
        assert here[0].ward == expected

    assert not [s for s in mine if s.covers(t0 + timedelta(hours=61))]


def test_a_bed_freed_at_a_moment_is_not_occupied_at_that_moment():
    """Boundary convention, stated and pinned: entering counts, leaving does not.
    The other choice double-counts every transfer at its instant."""
    stays, _ = stays_from_events([
        ev("A", ADMIT, T0, "W1"),
        ev("A", TRANSFER, T0 + timedelta(hours=4), "W2"),
        ev("A", DISCHARGE, T0 + timedelta(hours=8)),
    ])
    at_boundary = census_at(stays, T0 + timedelta(hours=4))
    assert at_boundary == {"W2": 1}
    assert census_at(stays, T0 + timedelta(hours=8)) == {}


# --- unclosed encounters ----------------------------------------------------

def test_an_unclosed_encounter_does_not_occupy_a_bed_forever(history):
    events, truth = history
    stays, report = stays_from_events(events, policy=CENSOR,
                                      window_end=truth["end"])

    assert report.unclosed == truth["unclosed"]["count"]
    assert report.policy == CENSOR
    ghost = [s for s in stays if s.encounter == truth["unclosed"]["encounter"]]
    assert len(ghost) == 1 and ghost[0].left_at == truth["end"]
    # ...and it is gone after the window rather than running on indefinitely
    assert not ghost[0].covers(truth["end"] + timedelta(days=1))


def test_the_policy_changes_the_answer_which_is_why_it_is_reported(history):
    """Three defensible readings of the same data. A report that does not say
    which one it used is not reportable."""
    events, truth = history
    at = truth["unclosed"]["admitted_at"] + timedelta(days=200)

    censored, _ = stays_from_events(events, policy=CENSOR, window_end=truth["end"])
    carried, _ = stays_from_events(events, policy=CARRY, window_end=truth["end"])
    excluded, _ = stays_from_events(events, policy=EXCLUDE, window_end=truth["end"])

    ghost = truth["unclosed"]["encounter"]
    assert any(s.encounter == ghost and s.covers(at, truth["end"]) for s in carried)
    assert not any(s.encounter == ghost for s in excluded)
    assert len([s for s in censored if s.encounter == ghost]) == 1


def test_an_unknown_policy_is_refused_rather_than_defaulted():
    with pytest.raises(ValueError, match="unknown unclosed-encounter policy"):
        stays_from_events([ev("A", ADMIT, T0, "W1")], policy="whatever")


# --- census and the peaks averages hide -------------------------------------

def test_census_matches_a_hand_countable_case():
    stays, _ = stays_from_events([
        ev("A", ADMIT, T0, "W1"), ev("A", DISCHARGE, T0 + timedelta(hours=10)),
        ev("B", ADMIT, T0 + timedelta(hours=2), "W1"),
        ev("B", DISCHARGE, T0 + timedelta(hours=20)),
        ev("C", ADMIT, T0 + timedelta(hours=3), "W2"),
        ev("C", DISCHARGE, T0 + timedelta(hours=5)),
    ])
    assert census_at(stays, T0 + timedelta(hours=4)) == {"W1": 2, "W2": 1}
    assert census_at(stays, T0 + timedelta(hours=12)) == {"W1": 1}


def test_the_surge_week_is_visible_in_the_peak_and_hidden_in_the_mean(history):
    """'The peaks your averages hide', as a measured property rather than a line
    in a script. The planted surge must lift the high percentiles well above the
    median for the same ward over the same year."""
    events, truth = history
    stays, _ = stays_from_events(events, window_end=truth["end"])
    series = census_series(stays, truth["start"], truth["end"])
    counts = ward_series(series, "ICU")

    pct = percentiles(counts)
    assert pct[99] > pct[50], "a year with a 4x surge week must have a fat tail"

    surge_start = truth["surge"]["starts_at"]
    surge = census_series(stays, surge_start, surge_start + timedelta(days=7))
    surge_peak = max(ward_series(surge, "ICU"))
    assert surge_peak >= pct[95], "the surge week must reach the year's high band"
    assert surge_peak > pct[50] * 1.5, "and sit well clear of the typical day"


def test_occupancy_needs_a_denominator_and_says_so_when_it_has_none(history):
    events, truth = history
    stays, _ = stays_from_events(events, window_end=truth["end"])
    series = census_series(stays, truth["start"],
                           truth["start"] + timedelta(days=2))

    assert occupancy_series(series, "ICU", None) is None       # census only
    pct = occupancy_series(series, "ICU", 10)
    assert pct is not None and all(0 <= v <= 1000 for v in pct)


def test_a_bed_count_that_changes_mid_history_uses_both_denominators(history):
    """A ward that gained beds halfway through has two denominators, and using
    one makes half the answer wrong."""
    events, truth = history
    stays, _ = stays_from_events(events, window_end=truth["end"])
    midpoint = truth["start"] + timedelta(days=1)
    series = census_series(stays, truth["start"],
                           truth["start"] + timedelta(days=2))

    fixed = occupancy_series(series, "ICU", 10)
    changing = occupancy_series(series, "ICU",
                                lambda m: 10 if m < midpoint else 20)

    assert fixed[:5] == changing[:5]                    # same before the change
    later = [(f, c) for f, c in zip(fixed, changing)][-5:]
    assert all(c < f or f == 0 for f, c in later)       # halved after it


def test_hours_at_or_above_counts_pressure_not_averages(history):
    events, truth = history
    stays, _ = stays_from_events(events, window_end=truth["end"])
    counts = ward_series(census_series(stays, truth["start"], truth["end"]), "ICU")
    p95 = percentiles(counts)[95]
    assert hours_at_or_above(counts, p95) > 0
    assert hours_at_or_above(counts, max(counts) + 1) == 0


# --- distributions ----------------------------------------------------------

def test_length_of_stay_is_measured_per_segment_not_per_encounter(history):
    """A ward is sized by the stays it actually held. Reporting whole-encounter
    length against one ward sizes it for time it never carried."""
    events, truth = history
    stays, _ = stays_from_events(events, window_end=truth["end"])
    crosser = truth["crosser"]["encounter"]

    icu_hours = [s.hours() for s in stays
                 if s.encounter == crosser and s.ward == "ICU"]
    assert icu_hours == [24.0]                     # not the 60-hour encounter


def test_elective_and_emergency_are_separable(history):
    events, truth = history
    stays, _ = stays_from_events(events, window_end=truth["end"])
    elective = summarise(los_hours(stays, until=truth["end"],
                                   admission_type="elective"))
    emergency = summarise(los_hours(stays, until=truth["end"],
                                    admission_type="emergency"))
    assert elective["n"] and emergency["n"]
    assert elective["n"] + emergency["n"] <= len(stays)


def test_arrivals_have_shape_a_flat_rate_would_erase(history):
    """Concentration is the property, not one tall bar. Admissions land in part
    of the day and not the rest, and a flat daily rate spreads them evenly over
    hours that in reality see nobody — which is how a model under-staffs an
    evening and over-staffs a dawn."""
    events, truth = history
    stays, _ = stays_from_events(events, window_end=truth["end"])
    by_hour = arrival_pattern(stays)["by_hour"]
    total = sum(by_hour.values())

    quiet_hours = 24 - len(by_hour)
    assert quiet_hours >= 8, "much of the day should see no admissions at all"

    busiest = sorted(by_hour.values(), reverse=True)
    assert sum(busiest[:6]) > 0.5 * total, "arrivals concentrate in a few hours"
    assert max(by_hour.values()) > 2 * (total / 24)


# --- no lookahead -----------------------------------------------------------

def test_a_late_recorded_admission_is_invisible_until_it_was_recorded(history):
    events, truth = history
    late = truth["late"]

    just_after_it_happened = as_of(events, late["occurred_at"] + timedelta(days=1))
    assert not any(e.encounter == late["encounter"] for e in just_after_it_happened)

    after_it_was_entered = as_of(events, late["recorded_at"] + timedelta(days=1))
    assert any(e.encounter == late["encounter"] for e in after_it_was_entered)


def test_as_of_requires_both_effective_and_entry_time():
    moment = datetime(2026, 6, 1)
    happened_but_unrecorded = ev("A", ADMIT, moment - timedelta(days=2), "W1",
                                 recorded=moment + timedelta(days=2))
    recorded_but_future = ev("B", ADMIT, moment + timedelta(days=2), "W1",
                             recorded=moment - timedelta(days=2))
    visible = ev("C", ADMIT, moment - timedelta(days=2), "W1",
                 recorded=moment - timedelta(days=1))

    got = as_of([happened_but_unrecorded, recorded_but_future, visible], moment)
    assert [e.encounter for e in got] == ["C"]


# --- backtest ---------------------------------------------------------------

def test_the_backtest_projects_a_period_it_was_not_shown(history):
    events, truth = history
    split = truth["start"] + timedelta(weeks=40)
    end = split + timedelta(days=14)

    result = backtest(events, ward="ICU", split_at=split,
                      start=truth["start"], end=end)

    assert result["hours_tested"] > 300
    assert result["trained_on_stays"] > 100
    assert result["mean_absolute_error"] is not None
    assert 0.0 <= result["coverage"] <= 1.0
    assert result["actual_peak"] is not None and result["projected_peak"] is not None


def test_the_backtest_reports_peak_recovery_separately_from_average_error(history):
    """A model can track the mean well and miss every peak. For a capacity
    decision the peak IS the question, so it is never folded into one number."""
    events, truth = history
    split = truth["start"] + timedelta(weeks=40)
    result = backtest(events, ward="ICU", split_at=split, start=truth["start"],
                      end=split + timedelta(days=14))
    assert {"actual_peak", "projected_peak"} <= set(result)
    assert "mean_absolute_error" in result and "p90_absolute_error" in result


def test_the_backtest_cannot_see_past_its_own_split(history):
    """Training reads AS AT the split. Data entered later must not change the
    projection, or the backtest is measuring its own leak and calling it
    accuracy."""
    events, truth = history
    split = truth["start"] + timedelta(weeks=40)
    end = split + timedelta(days=14)
    baseline = backtest(events, ward="ICU", split_at=split,
                        start=truth["start"], end=end)

    # A burst of admissions that happened BEFORE the split but was only entered
    # after it. The model could not have known; the projection must not move.
    leak = []
    for i in range(60):
        when = split - timedelta(days=3, hours=i)
        leak += [ev(f"LEAK{i}", ADMIT, when, "ICU",
                    recorded=split + timedelta(days=1), admission_type="emergency"),
                 ev(f"LEAK{i}", DISCHARGE, when + timedelta(hours=100),
                    recorded=split + timedelta(days=1))]

    with_leak = backtest(events + leak, ward="ICU", split_at=split,
                         start=truth["start"], end=end)

    assert with_leak["trained_on_stays"] == baseline["trained_on_stays"]
    assert with_leak["projected_peak"] == baseline["projected_peak"]


def test_the_backtest_is_deterministic_for_a_seed(history):
    events, truth = history
    split = truth["start"] + timedelta(weeks=40)
    end = split + timedelta(days=10)
    a = backtest(events, ward="ICU", split_at=split, start=truth["start"], end=end)
    b = backtest(events, ward="ICU", split_at=split, start=truth["start"], end=end)
    assert a["mean_absolute_error"] == b["mean_absolute_error"]


def test_a_ward_with_no_history_is_reported_not_guessed(history):
    events, truth = history
    split = truth["start"] + timedelta(weeks=40)
    result = backtest(events, ward="NO_SUCH_WARD", split_at=split,
                      start=truth["start"], end=split + timedelta(days=7))
    assert result.get("error")
