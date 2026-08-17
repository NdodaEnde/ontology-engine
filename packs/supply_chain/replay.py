"""Replay analysis — what fraction of last year's write-offs was rescuable?

The Discovery deliverable the Tier 2 committed range is anchored to. It answers
one question over a client's own history: at the moment the platform WOULD have
alerted, did a viable intervention exist?

The whole module is built around one invariant, because getting it wrong inflates
the opportunity and inflates the commercial commitment resting on it:

    NO LOOKAHEAD. Every feature is computed at simulated alert time, through a
    point-in-time join, using only records that had both OCCURRED and been
    RECORDED by then.

That is why every record type carries two timestamps. `occurred_at`/`observed_at`
is effective time — when the world was in this state. `recorded_at` is entry time
— when we learned it. A source that corrects an expiry date retroactively, or
back-dates a write-off entered weeks later, leaks the future through entry time
alone; filtering on effective time would not catch it. `_as_of` requires both.

Deliberately pure — sequences in, dataclasses out, no database. An offline
analytic has no business holding a connection, and it makes the correctness tests
runnable without one.
"""

import statistics
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Iterable, Optional

# An alert class needs this many observed events in the history before a weekly
# band means anything. Below it we report the band as low-confidence rather than
# manufacture precision — 9 events in a year does not describe a week.
MIN_EVENTS_FOR_BAND = 26


# --- records (what a client extract yields) ---------------------------------

@dataclass(frozen=True)
class StockObservation:
    """Inventory position for one batch at one site, as at a point in time."""
    site: str
    sku: str
    batch: str
    quantity: float
    expiry: date
    observed_at: date
    recorded_at: date


@dataclass(frozen=True)
class Consumption:
    """Issues / dispensing — what a site actually used."""
    site: str
    sku: str
    quantity: float
    occurred_at: date
    recorded_at: date


@dataclass(frozen=True)
class WriteOff:
    """Stock written off to expiry. The thing we are asking about."""
    site: str
    sku: str
    batch: str
    quantity: float
    value: float
    occurred_at: date
    recorded_at: date


@dataclass(frozen=True)
class SkuProfile:
    sku: str
    category: str
    cold_chain: bool = False


@dataclass(frozen=True)
class SiteProfile:
    site: str
    cold_chain_capable: bool = True


@dataclass(frozen=True)
class History:
    """One client's 12 months, as extracted."""
    stock: tuple
    consumption: tuple
    write_offs: tuple
    skus: dict
    sites: dict


@dataclass(frozen=True)
class ReplayParams:
    alert_lead_days: int = 90       # how far ahead of expiry the platform alerts
    transfer_lead_days: int = 7     # site-to-site movement time
    demand_lookback_days: int = 90  # window for measuring a site's consumption rate
    min_days_cover: int = 0         # cover the receiving site keeps for itself


# --- results ----------------------------------------------------------------

@dataclass(frozen=True)
class Verdict:
    """One write-off, adjudicated. `reason` is why not, when not rescuable."""
    write_off: WriteOff
    rescuable: bool
    reason: str
    alert_at: Optional[date] = None
    days_warning: Optional[int] = None
    partner_site: Optional[str] = None


@dataclass(frozen=True)
class Band:
    """Expected weekly alert volume for one class, two-sided."""
    alert_class: str
    events: int
    weekly_mean: float
    lower: float
    upper: float
    low_confidence: bool
    note: str = ""


@dataclass(frozen=True)
class ReplayResult:
    total_value: float
    rescuable_value: float
    rescuable_fraction: float
    verdicts: tuple
    by_reason: dict
    by_site_pair: dict
    by_category: dict
    warning_days: dict
    bands: tuple


# --- the as-of primitive ----------------------------------------------------

def _as_of(records: Iterable, when: date, effective_attr: str):
    """Point-in-time filter: records that had happened AND been recorded by `when`.

    Both clauses are load-bearing. Effective-time alone admits a record entered
    later (we could not have acted on knowledge we did not have); entry-time alone
    admits a record about the future. This function is the only way the module is
    allowed to look at history, which is what makes the no-lookahead invariant
    structural rather than a matter of discipline at each call site.
    """
    return [r for r in records
            if getattr(r, effective_attr) <= when and r.recorded_at <= when]


def _first_known(stock: Iterable, site: str, sku: str, batch: str):
    """Earliest observation of a batch, by ENTRY time — when it entered our view."""
    seen = [s for s in stock if s.site == site and s.sku == sku and s.batch == batch]
    if not seen:
        return None
    return min(seen, key=lambda s: (s.recorded_at, s.observed_at))


def _latest_as_of(stock, when: date, site: str, sku: str, batch: Optional[str] = None):
    """Most recent observation for a key, as known at `when`."""
    rows = [s for s in _as_of(stock, when, "observed_at")
            if s.site == site and s.sku == sku and (batch is None or s.batch == batch)]
    if not rows:
        return None
    return max(rows, key=lambda s: (s.observed_at, s.recorded_at))


def _on_hand_as_of(stock, when: date, site: str, sku: str) -> float:
    """Total quantity of a SKU at a site, as known at `when`, latest per batch.

    Batches already expired at `when` are excluded: expired stock is not cover,
    and counting it would understate what a receiving site can absorb — which
    biases the analysis toward calling write-offs unrescuable. Erring in the
    conservative direction is still erring.
    """
    latest: dict = {}
    for s in _as_of(stock, when, "observed_at"):
        if s.site != site or s.sku != sku:
            continue
        key = s.batch
        prev = latest.get(key)
        if prev is None or (s.observed_at, s.recorded_at) > (prev.observed_at, prev.recorded_at):
            latest[key] = s
    return sum(s.quantity for s in latest.values() if s.expiry > when)


def _consumption_rate(consumption, when: date, site: str, sku: str, lookback: int) -> float:
    """Units per day, measured over the window ENDING at `when`. As-of throughout."""
    window_start = when - timedelta(days=lookback)
    rows = [c for c in _as_of(consumption, when, "occurred_at")
            if c.site == site and c.sku == sku and c.occurred_at > window_start]
    if not rows:
        return 0.0
    return sum(c.quantity for c in rows) / lookback


# --- when would the platform have alerted? ----------------------------------

def alert_time(history: History, w: WriteOff, p: ReplayParams) -> Optional[date]:
    """The date the expiry-risk alert would have fired for this batch.

    Uses the expiry as FIRST KNOWN, not as finally recorded. A source that
    corrects an expiry date later must not move the alert we would actually have
    raised — that correction is future knowledge. Clamped so we never alert
    before the batch entered our view: you cannot warn about stock you have not
    seen.
    """
    first = _first_known(history.stock, w.site, w.sku, w.batch)
    if first is None:
        return None
    return max(first.expiry - timedelta(days=p.alert_lead_days), first.recorded_at)


# --- adjudication -----------------------------------------------------------

def adjudicate(history: History, w: WriteOff, p: ReplayParams) -> Verdict:
    """Was there a viable intervention window at alert time? Three tests: time,
    eligibility, demand. Ordered cheapest-first, and each failure names itself so
    the aggregate report explains WHY the unrescuable share is unrescuable."""
    at = alert_time(history, w, p)
    if at is None:
        return Verdict(w, False, "never_visible")
    if at >= w.occurred_at:
        # The alert would have fired only at or after the write-off itself.
        return Verdict(w, False, "no_warning", alert_at=at, days_warning=0)

    observed = _latest_as_of(history.stock, at, w.site, w.sku, w.batch)
    if observed is None or observed.quantity <= 0:
        return Verdict(w, False, "never_visible", alert_at=at)

    expiry = observed.expiry
    days_to_expiry = (expiry - at).days
    if days_to_expiry < p.transfer_lead_days:
        return Verdict(w, False, "no_time", alert_at=at, days_warning=days_to_expiry)

    profile = history.skus.get(w.sku, SkuProfile(w.sku, "uncategorised"))
    source_site = history.sites.get(w.site, SiteProfile(w.site))
    if profile.cold_chain and not source_site.cold_chain_capable:
        return Verdict(w, False, "not_eligible", alert_at=at, days_warning=days_to_expiry)

    # Shelf life the receiving site actually gets, after the movement.
    usable_days = days_to_expiry - p.transfer_lead_days

    best = None
    for site_name, site in history.sites.items():
        if site_name == w.site:
            continue
        if profile.cold_chain and not site.cold_chain_capable:
            continue
        rate = _consumption_rate(history.consumption, at, site_name, w.sku,
                                 p.demand_lookback_days)
        if rate <= 0:
            continue
        own_stock = _on_hand_as_of(history.stock, at, site_name, w.sku)
        # What they can absorb: what they will burn through the usable window,
        # less what they already hold, less the cover they keep for themselves.
        absorbable = rate * usable_days - own_stock - rate * p.min_days_cover
        if absorbable >= w.quantity:
            if best is None or absorbable > best[1]:
                best = (site_name, absorbable)

    if best is None:
        return Verdict(w, False, "no_demand", alert_at=at, days_warning=days_to_expiry)

    return Verdict(w, True, "rescuable", alert_at=at,
                   days_warning=days_to_expiry, partner_site=best[0])


# --- alert volume bands -----------------------------------------------------

def _weekly_counts(dates, start: date, end: date) -> list:
    """Bucket event dates into consecutive weeks across the whole window, so that
    quiet weeks count as zero rather than vanishing from the distribution."""
    weeks = max(1, ((end - start).days // 7) + 1)
    buckets = [0] * weeks
    for d in dates:
        if start <= d <= end:
            idx = min((d - start).days // 7, weeks - 1)
            buckets[idx] += 1
    return buckets


def expiry_alert_dates(history: History, p: ReplayParams) -> list:
    """One expiry-risk alert per batch, at its alert time — the volume the queue
    would actually have carried, not the number that ended in a write-off."""
    seen = {}
    for s in history.stock:
        key = (s.site, s.sku, s.batch)
        if key in seen:
            continue
        first = _first_known(history.stock, *key)
        if first is None:
            continue
        seen[key] = max(first.expiry - timedelta(days=p.alert_lead_days),
                        first.recorded_at)
    return sorted(seen.values())


def band_for(alert_class: str, dates: list, start: date, end: date) -> Band:
    """Two-sided weekly band from the empirical distribution.

    Bounds are the 10th/90th percentile of observed weekly counts rather than a
    parametric interval — the counts are small and lumpy, and an empirical band
    cannot promise more resolution than the history contains. Thin support is
    reported as such: see MIN_EVENTS_FOR_BAND.
    """
    counts = _weekly_counts(dates, start, end)
    events = sum(counts)
    mean = statistics.fmean(counts) if counts else 0.0
    if events < MIN_EVENTS_FOR_BAND:
        return Band(alert_class, events, mean, 0.0, 0.0, True,
                    f"{events} events in history (<{MIN_EVENTS_FOR_BAND}); "
                    "no meaningful weekly band — carry as report-only or agree "
                    "explicitly at the gate")
    ordered = sorted(counts)
    lower = ordered[max(0, int(0.10 * (len(ordered) - 1)))]
    upper = ordered[min(len(ordered) - 1, int(0.90 * (len(ordered) - 1)))]
    return Band(alert_class, events, mean, float(lower), float(upper), False)


# --- the entry point --------------------------------------------------------

def replay(history: History, params: ReplayParams = ReplayParams()) -> ReplayResult:
    """Adjudicate every write-off and aggregate. The headline number is
    `rescuable_fraction` — the share of write-off VALUE (not count) that had a
    viable intervention window. Value, because the commitment is commercial."""
    verdicts = tuple(adjudicate(history, w, params) for w in history.write_offs)

    total = sum(v.write_off.value for v in verdicts)
    rescuable = sum(v.write_off.value for v in verdicts if v.rescuable)

    by_reason: dict = defaultdict(float)
    by_site_pair: dict = defaultdict(float)
    by_category: dict = defaultdict(lambda: [0.0, 0.0])
    warning_days: dict = defaultdict(float)

    for v in verdicts:
        w = v.write_off
        by_reason[v.reason] += w.value
        cat = history.skus.get(w.sku, SkuProfile(w.sku, "uncategorised")).category
        by_category[cat][0] += w.value
        if v.rescuable:
            by_category[cat][1] += w.value
            by_site_pair[(w.site, v.partner_site)] += w.value
            # Bucketed so the report can say "most of it had a month or more".
            d = v.days_warning or 0
            bucket = "<14d" if d < 14 else "14-30d" if d < 30 else "30-90d" if d < 90 else ">=90d"
            warning_days[bucket] += w.value

    if history.stock:
        start = min(s.observed_at for s in history.stock)
        end = max(s.observed_at for s in history.stock)
    else:
        start = end = date.today()

    bands = (band_for("expiry_risk", expiry_alert_dates(history, params), start, end),)

    return ReplayResult(
        total_value=total,
        rescuable_value=rescuable,
        rescuable_fraction=(rescuable / total) if total else 0.0,
        verdicts=verdicts,
        by_reason=dict(by_reason),
        by_site_pair=dict(by_site_pair),
        by_category={k: tuple(v) for k, v in by_category.items()},
        warning_days=dict(warning_days),
        bands=bands,
    )


# --- scoring against planted truth -----------------------------------------

@dataclass(frozen=True)
class Score:
    """How well the analysis found what was actually there.

    `false_positive_rate` is the one with a contractual job: the Tier 2 committed
    range is set as a fraction of replay opportunity NET of it, so the range has
    engineering behind it rather than optimism.
    """
    true_positives: int
    false_positives: int
    false_negatives: int
    precision: float
    recall: float
    false_positive_rate: float


def score(result: ReplayResult, truth: dict) -> Score:
    """Compare verdicts against planted ground truth, keyed by write-off id."""
    tp = fp = fn = 0
    for v in result.verdicts:
        key = (v.write_off.site, v.write_off.sku, v.write_off.batch)
        planted = truth.get(key)
        if planted is None:
            continue
        if v.rescuable and planted:
            tp += 1
        elif v.rescuable and not planted:
            fp += 1
        elif not v.rescuable and planted:
            fn += 1
    predicted = tp + fp
    actual = tp + fn
    return Score(
        true_positives=tp,
        false_positives=fp,
        false_negatives=fn,
        precision=(tp / predicted) if predicted else 1.0,
        recall=(tp / actual) if actual else 1.0,
        false_positive_rate=(fp / predicted) if predicted else 0.0,
    )
