"""Ward occupancy from ADT — census, length of stay, arrivals, projection, backtest.

The mechanism behind the bed-decision engagement. It is built and verified
against planted synthetic history, and it FITS NOTHING: every distribution used
is the empirical one drawn from whatever history it is handed, and no parameter
has a default derived from invented data. Real history supplies the numbers;
this file only supplies the arithmetic.

Three properties everything here is built around.

  TRANSFERS ARE SEGMENTS, NOT AN ATTRIBUTE. A stay that crosses three wards is
  three ward-stays and must be counted in all three. Crediting it to the
  admitting ward — which is what admission/discharge-date models do, including
  every spreadsheet this replaces — systematically overstates wards that admit
  and understates wards that receive.

  AN UNCLOSED ENCOUNTER OCCUPIES A BED FOREVER unless something decides
  otherwise. That decision is a policy, it changes the answer, and it must be
  stated in the report rather than buried in a default.

  NO LOOKAHEAD, same as the replay analysis. Events carry effective time and
  entry time, and reading the history "as at" a moment requires both to precede
  it. A backtest that lets the model see records entered after the split point
  measures nothing.

Pure: sequences in, dataclasses out, no database.
"""

import random
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

ADMIT, TRANSFER, DISCHARGE = "admit", "transfer", "discharge"

# What to do with an encounter that never closes.
EXCLUDE = "exclude"        # drop it — honest, and loses real occupancy
CENSOR = "censor"          # close it at the end of the analysis window
CARRY = "carry"            # let it run forever — the naive reading, offered so a
                           # report can quantify what the naive reading costs


@dataclass(frozen=True)
class AdtEvent:
    encounter: str
    kind: str                       # admit | transfer | discharge
    occurred_at: datetime           # effective time
    recorded_at: datetime           # entry time
    ward: Optional[str] = None      # ward ENTERED; None on discharge
    admission_type: Optional[str] = None    # elective | emergency
    discipline: Optional[str] = None


@dataclass(frozen=True)
class WardStay:
    """One patient in one ward for one interval. The unit everything counts."""
    encounter: str
    ward: str
    entered_at: datetime
    left_at: Optional[datetime]     # None = never closed in the supplied history
    admission_type: Optional[str] = None
    discipline: Optional[str] = None

    def covers(self, moment: datetime, until: Optional[datetime] = None) -> bool:
        end = self.left_at if self.left_at is not None else until
        if self.entered_at > moment:
            return False
        return end is None or end > moment

    def hours(self, until: Optional[datetime] = None) -> Optional[float]:
        end = self.left_at if self.left_at is not None else until
        if end is None:
            return None
        return (end - self.entered_at).total_seconds() / 3600.0


@dataclass(frozen=True)
class UnclosedReport:
    total_encounters: int
    unclosed: int
    policy: str

    @property
    def share(self) -> float:
        return self.unclosed / self.total_encounters if self.total_encounters else 0.0


def as_of(events, moment: datetime):
    """Events that had both HAPPENED and been RECORDED by `moment`.

    Both clauses matter for the same reason they matter in the replay analysis:
    entry time alone admits a record about the future, effective time alone
    admits knowledge we did not have. A backtest that gets this wrong is
    measuring its own leak.
    """
    return [e for e in events
            if e.occurred_at <= moment and e.recorded_at <= moment]


def stays_from_events(events, *, policy: str = CENSOR,
                      window_end: Optional[datetime] = None):
    """Turn an ADT event stream into ward-stay segments.

    Returns (stays, unclosed_report). Events are ordered by effective time per
    encounter; a transfer closes the current segment and opens the next, which is
    the whole reason a cross-ward stay lands in every ward it touched.
    """
    by_encounter = defaultdict(list)
    for e in events:
        by_encounter[e.encounter].append(e)

    stays, unclosed = [], 0
    for encounter, evs in by_encounter.items():
        evs = sorted(evs, key=lambda e: (e.occurred_at, e.recorded_at))
        open_stay = None
        admission_type = discipline = None

        for e in evs:
            if e.admission_type:
                admission_type = e.admission_type
            if e.discipline:
                discipline = e.discipline

            if e.kind in (ADMIT, TRANSFER):
                if open_stay is not None:
                    stays.append(WardStay(encounter, open_stay[0], open_stay[1],
                                          e.occurred_at, admission_type, discipline))
                open_stay = (e.ward, e.occurred_at)
            elif e.kind == DISCHARGE:
                if open_stay is not None:
                    stays.append(WardStay(encounter, open_stay[0], open_stay[1],
                                          e.occurred_at, admission_type, discipline))
                    open_stay = None

        if open_stay is not None:
            unclosed += 1
            if policy == EXCLUDE:
                pass
            elif policy == CENSOR:
                # Closed at the edge of what we were shown. Honest, and the report
                # says how many were treated this way.
                stays.append(WardStay(encounter, open_stay[0], open_stay[1],
                                      window_end, admission_type, discipline))
            elif policy == CARRY:
                stays.append(WardStay(encounter, open_stay[0], open_stay[1],
                                      None, admission_type, discipline))
            else:
                raise ValueError(f"unknown unclosed-encounter policy {policy!r}")

    return stays, UnclosedReport(len(by_encounter), unclosed, policy)


# --- census and occupancy ---------------------------------------------------

def census_at(stays, moment: datetime, *, until: Optional[datetime] = None) -> dict:
    """Patients per ward at an instant. A stay entering at exactly `moment`
    counts; one leaving at exactly `moment` does not — a bed freed at 14:00 is
    not occupied at 14:00, and picking the other convention double-counts every
    transfer at its boundary."""
    counts: dict = defaultdict(int)
    for s in stays:
        if s.covers(moment, until):
            counts[s.ward] += 1
    return dict(counts)


def census_series(stays, start: datetime, end: datetime, *,
                  step_hours: int = 1) -> list:
    """Hourly census across a window. Returns [(moment, {ward: count}), ...]."""
    series, moment = [], start
    delta = timedelta(hours=step_hours)
    while moment < end:
        series.append((moment, census_at(stays, moment, until=end)))
        moment += delta
    return series


def ward_series(series, ward: str) -> list:
    return [counts.get(ward, 0) for _, counts in series]


def occupancy_series(series, ward: str, beds) -> Optional[list]:
    """Census as a percentage of licensed beds.

    `beds` is either an int or a callable(moment) -> int, because bed counts
    change: a ward that gained six beds halfway through the history has two
    denominators, and using one makes half the answer wrong. Returns None when no
    denominator is available — census is still reportable, occupancy is not, and
    saying so is better than inventing a denominator.
    """
    if beds is None:
        return None
    out = []
    for moment, counts in series:
        capacity = beds(moment) if callable(beds) else beds
        if not capacity:
            out.append(None)
        else:
            out.append(100.0 * counts.get(ward, 0) / capacity)
    return out


def percentiles(values, points=(50, 90, 95, 99)) -> dict:
    """Empirical percentiles. The peak-versus-average analysis lives here: the
    gap between p50 and p95 is the pressure a monthly mean hides."""
    clean = sorted(v for v in values if v is not None)
    if not clean:
        return {p: None for p in points}
    out = {}
    for p in points:
        idx = min(len(clean) - 1, max(0, int(round(p / 100 * (len(clean) - 1)))))
        out[p] = clean[idx]
    return out


def hours_at_or_above(values, threshold: float) -> int:
    return sum(1 for v in values if v is not None and v >= threshold)


# --- distributions ----------------------------------------------------------

def los_hours(stays, *, until: Optional[datetime] = None, ward: str = None,
              admission_type: str = None, discipline: str = None) -> list:
    """Length of stay per ward-stay segment, filtered as asked.

    Segment-level on purpose. Total encounter length is a different question and
    a different number, and reporting one as the other is how a ward gets sized
    for stays it never held.
    """
    out = []
    for s in stays:
        if ward and s.ward != ward:
            continue
        if admission_type and s.admission_type != admission_type:
            continue
        if discipline and s.discipline != discipline:
            continue
        h = s.hours(until)
        if h is not None and h >= 0:
            out.append(h)
    return out


def summarise(values) -> dict:
    if not values:
        return {"n": 0, "mean": None, "median": None, "p90": None, "p95": None}
    return {"n": len(values), "mean": statistics.fmean(values),
            "median": statistics.median(values),
            "p90": percentiles(values, (90,))[90],
            "p95": percentiles(values, (95,))[95]}


def arrival_pattern(stays, *, ward: str = None) -> dict:
    """Arrivals by weekday and by hour — the shape a flat daily rate erases."""
    by_weekday, by_hour = Counter(), Counter()
    for s in stays:
        if ward and s.ward != ward:
            continue
        by_weekday[s.entered_at.weekday()] += 1
        by_hour[s.entered_at.hour] += 1
    return {"by_weekday": dict(by_weekday), "by_hour": dict(by_hour)}


# --- projection -------------------------------------------------------------

def project(stays, *, ward: str, train_start: datetime, train_end: datetime,
            horizon_start: datetime, horizon_end: datetime,
            runs: int = 200, seed: int = 7) -> dict:
    """Project ward census forward by resampling the observed history.

    Non-parametric by choice. Arrivals are drawn from the counts actually seen
    per (weekday, hour) in the training window, and each arrival's length of stay
    is sampled from the empirical LOS values — no distribution family is assumed
    and nothing is fitted. Length of stay in a ward is routinely bimodal (short
    elective, long emergency), and imposing a smooth family on it would smooth
    away exactly the tail a capacity decision turns on.

    Returns the median path and a band, both as hourly census.
    """
    rng = random.Random(seed)
    train = [s for s in stays if s.ward == ward
             and train_start <= s.entered_at < train_end]
    durations = [h for h in (s.hours(train_end) for s in train) if h and h > 0]
    if not durations:
        return {"median": [], "low": [], "high": [], "trained_on": 0}

    weeks = max(1.0, (train_end - train_start).total_seconds() / (7 * 86400))
    per_slot: dict = defaultdict(int)
    for s in train:
        per_slot[(s.entered_at.weekday(), s.entered_at.hour)] += 1
    rate = {slot: n / weeks for slot, n in per_slot.items()}   # arrivals per week-slot

    hours = int((horizon_end - horizon_start).total_seconds() // 3600)
    paths = []
    for _ in range(runs):
        occupied = [0] * (hours + 1)
        for h in range(hours):
            moment = horizon_start + timedelta(hours=h)
            expected = rate.get((moment.weekday(), moment.hour), 0.0)
            # Whole arrivals plus a fractional chance of one more — a rate of 0.4
            # means "some weeks one, most weeks none", not "always zero".
            arrivals = int(expected) + (1 if rng.random() < (expected % 1) else 0)
            for _ in range(arrivals):
                stay_hours = rng.choice(durations)
                for k in range(h, min(hours, h + max(1, int(round(stay_hours))))):
                    occupied[k] += 1
        paths.append(occupied[:hours])

    median, low, high = [], [], []
    for h in range(hours):
        column = sorted(p[h] for p in paths)
        median.append(column[len(column) // 2])
        low.append(column[max(0, int(0.05 * (len(column) - 1)))])
        high.append(column[min(len(column) - 1, int(0.95 * (len(column) - 1)))])
    return {"median": median, "low": low, "high": high, "trained_on": len(train)}


# --- backtest ---------------------------------------------------------------

def backtest(events, *, ward: str, split_at: datetime, start: datetime,
             end: datetime, policy: str = CENSOR, runs: int = 200,
             seed: int = 7) -> dict:
    """Build on the history before `split_at`, project after it, compare to truth.

    The only honest validation available: a projection cannot be checked against
    a future that has not happened, but it can be checked against a past the
    model was not shown. The training read is taken AS AT the split, so a record
    entered later is invisible — otherwise the backtest quietly measures its own
    leak and reports it as accuracy.
    """
    train_events = as_of(events, split_at)
    train_stays, _ = stays_from_events(train_events, policy=policy,
                                       window_end=split_at)
    actual_stays, unclosed = stays_from_events(events, policy=policy,
                                               window_end=end)

    forecast = project(train_stays, ward=ward, train_start=start,
                       train_end=split_at, horizon_start=split_at,
                       horizon_end=end, runs=runs, seed=seed)
    if not forecast["median"]:
        return {"error": "no training history for this ward", "ward": ward}

    truth = ward_series(census_series(actual_stays, split_at, end), ward)
    n = min(len(truth), len(forecast["median"]))
    errors = [abs(forecast["median"][i] - truth[i]) for i in range(n)]
    inside = sum(1 for i in range(n)
                 if forecast["low"][i] <= truth[i] <= forecast["high"][i])

    return {
        "ward": ward,
        "hours_tested": n,
        "mean_absolute_error": statistics.fmean(errors) if errors else None,
        "p90_absolute_error": percentiles(errors, (90,))[90] if errors else None,
        "coverage": inside / n if n else None,
        # Peak recovery is reported separately from average error on purpose: a
        # model can track the mean well and still miss every peak, and for a
        # capacity decision the peak IS the question.
        "actual_peak": max(truth) if truth else None,
        "projected_peak": max(forecast["median"][:n]) if n else None,
        "trained_on_stays": forecast["trained_on"],
        "unclosed": unclosed,
    }


# --- what-if: the same resampling, with a bed limit -------------------------

def simulate(stays, *, ward: str, beds: int, train_start: datetime,
             train_end: datetime, horizon_start: datetime, horizon_end: datetime,
             arrival_factor: float = 1.0, los_factor: float = 1.0,
             runs: int = 200, seed: int = 7) -> dict:
    """What happens to a ward with `beds` beds if arrivals or stays change.

    project() counts every arrival, because it forecasts demand. A capacity
    question needs the limit: when every bed is taken, an arrival finds no bed
    (it is boarded elsewhere, diverted or waits; the count is the same
    question whichever). Arrivals and lengths of stay are resampled from the
    training window exactly as project() does — nothing is fitted or invented —
    and the levers scale them: arrival_factor 1.2 is 20 % more arrivals,
    los_factor 0.9 is stays 10 % shorter.

    The patients in the ward at horizon_start start the run: a stay that has
    since closed keeps its real end; one still open is given a sampled length
    of at least what it has already stayed.

    Run baseline and scenario with the same seed, so the difference between
    them is the lever, not the dice.
    """
    rng = random.Random(seed)
    train = [s for s in stays if s.ward == ward
             and train_start <= s.entered_at < train_end]
    durations = [h * los_factor for h in (s.hours(train_end) for s in train) if h and h > 0]
    if not durations or beds < 1:
        return {"error": "no training history for this ward" if not durations
                else "beds must be at least 1", "ward": ward}

    weeks = max(1.0, (train_end - train_start).total_seconds() / (7 * 86400))
    per_slot: dict = defaultdict(int)
    for s in train:
        per_slot[(s.entered_at.weekday(), s.entered_at.hour)] += 1
    rate = {slot: arrival_factor * n / weeks for slot, n in per_slot.items()}

    hours = int((horizon_end - horizon_start).total_seconds() // 3600)
    in_ward = [s for s in stays if s.ward == ward and s.entered_at <= horizon_start
               and (s.left_at is None or s.left_at > horizon_start)]

    # Already more patients than the scenario's beds: the ward starts over
    # capacity, and occupancy above 100 % says so until enough of them leave.
    starts_over = max(0, len(in_ward) - beds)
    occupancy_paths, refused_runs, full_hours_runs = [], [], []
    for _ in range(runs):
        releases = [0] * (hours + 2)               # beds freed at the start of hour h
        occupied = 0
        for s in in_ward:
            if s.left_at is not None:
                remaining = (s.left_at - horizon_start).total_seconds() / 3600
            else:
                stayed = (horizon_start - s.entered_at).total_seconds() / 3600
                longer = [d for d in durations if d > stayed]
                remaining = (rng.choice(longer) - stayed) if longer else 1.0
            occupied += 1
            releases[min(hours + 1, max(1, int(round(remaining))))] += 1
        refused, full_hours, path = 0, 0, []
        for h in range(hours):
            occupied -= releases[h]
            moment = horizon_start + timedelta(hours=h)
            expected = rate.get((moment.weekday(), moment.hour), 0.0)
            arrivals = int(expected) + (1 if rng.random() < (expected % 1) else 0)
            for _ in range(arrivals):
                if occupied >= beds:
                    refused += 1
                    continue
                occupied += 1
                stay = max(1, int(round(rng.choice(durations))))
                releases[min(hours + 1, h + stay)] += 1
            full_hours += occupied >= beds
            path.append(100.0 * occupied / beds)   # percent, as occupancy_series
        occupancy_paths.append(path)
        refused_runs.append(refused)
        full_hours_runs.append(full_hours)

    per_hour_median = [sorted(p[h] for p in occupancy_paths)[runs // 2] for h in range(hours)]
    return {
        "ward": ward, "beds": beds, "hours": hours, "runs": runs,
        "arrival_factor": arrival_factor, "los_factor": los_factor,
        "trained_on": len(train),
        "occupancy": percentiles(per_hour_median, (50, 90, 95)),
        "hours_full": percentiles(full_hours_runs, (50, 90)),
        "refused_arrivals": percentiles(refused_runs, (50, 90)),
        "chance_of_any_refusal": sum(1 for r in refused_runs if r) / runs,
        "starts_over_capacity_by": starts_over,
        "median_occupancy_by_hour": per_hour_median,
    }
