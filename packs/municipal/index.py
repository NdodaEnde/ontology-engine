"""Citizen Service Performance Index (CSPI) — method version CSPI-1.0.

Named for what it measures: service PERFORMANCE as residents experience it. It
does not measure trust; that would need a representative survey.

Five dimensions, each a RATE (successes out of a defined cohort), never a
volume — which is what stops a busy facility looking worse merely for being
busy. Volume appears only in the exposure-normalised diagnostics (complaints
per 100 visits, incidents per 10 000 residents), reported beside the score.

    accessibility   visits (checked out in period) where the resident was helped
                    within the target time on site
    responsiveness  incidents whose acknowledgement fell DUE in the period,
                    acknowledged on time
    resolution      incidents whose resolution fell DUE in the period, closed on
                    time AND confirmed restored by a resident — a closed ticket
                    alone never counts
    reliability     incidents first reported in the period that are NOT a repeat
                    (same asset, or same facility + subcategory, within the
                    recurrence window) and were never reopened
    experience      resident ratings (feedback + visits) of 4 or 5 out of 5

Cohorts are defined by DUE DATE, not by closure: an incident still open past
its deadline is a failure in the period it fell due. Averaging only the cases
that closed would make the slowest places look best.

Every score is shrunk toward the city-wide rate (a Beta prior worth
`prior_strength` observations), carries an uncertainty band and its n, and is
NULL below `min_n`. Three tiny samples cannot top a ranking.

Composite = equal-weight mean of the dimensions available (at least three).
Weights are published, and each subject's rank under every leave-one-dimension-
out weighting is reported, so a ranking that depends on the weighting says so.
"""

import datetime
import math
from dataclasses import asdict, dataclass
from zoneinfo import ZoneInfo

from psycopg.rows import dict_row

DIMENSIONS = ("accessibility", "responsiveness", "resolution", "reliability", "experience")
LEVELS = ("facility", "ward", "region", "department")
TZ = ZoneInfo("Africa/Johannesburg")


@dataclass(frozen=True)
class Method:
    version: str = "CSPI-1.0"
    access_minutes: int = 60        # helped within this many minutes on site
    good_rating: int = 4            # 4 or 5 out of 5 counts as a good experience
    recurrence_days: int = 90       # a repeat within this window is a recurrence
    min_n: int = 5                  # below this, a dimension is "insufficient data"
    min_dimensions: int = 3         # composite needs at least this many dimensions
    prior_strength: float = 10.0    # pseudo-observations pulling toward the city rate
    instant_minutes: int = 2        # a visit shorter than this is not a real visit
    instant_flag_share: float = 0.2 # flag a facility when this share of visits is instant
    instant_flag_min: int = 10
    z: float = 1.645                # 90% band


DEFAULT = Method()


# --- facts -------------------------------------------------------------------
# Every fact carries the codes of every level it rolls up to, so one pass of
# Python aggregates all four levels identically.

_INCIDENT_FACTS = """
SELECT i.ack_due_at, i.acknowledged_at, i.resolve_due_at, i.closed_at,
       i.service_state, i.first_reported_at, i.reopen_count,
       f.facility_code, w.ward_number, r.region_code, d.department_code,
       EXISTS (
         SELECT 1 FROM mu_incident p
          WHERE p.id <> i.id
            AND p.first_reported_at <  i.first_reported_at
            AND p.first_reported_at >= i.first_reported_at - make_interval(days => %(rdays)s)
            AND ( (i.asset_id IS NOT NULL AND p.asset_id = i.asset_id)
               OR (i.asset_id IS NULL AND i.facility_id IS NOT NULL
                   AND p.facility_id = i.facility_id
                   AND p.subcategory IS NOT DISTINCT FROM i.subcategory)) ) AS is_repeat
  FROM mu_incident i
  LEFT JOIN mu_facility  f ON f.id = i.facility_id
  LEFT JOIN mu_ward      w ON w.id = COALESCE(i.ward_id, f.ward_id)
  LEFT JOIN mu_region    r ON r.id = w.region_id
  LEFT JOIN mu_service   s ON s.id = i.service_id
  LEFT JOIN mu_department d ON d.id = s.department_id
"""

_VISIT_FACTS = """
SELECT v.outcome, v.minutes_on_site, v.rating, v.counters_open_observed,
       f.scheduled_counters,
       f.facility_code, w.ward_number, r.region_code, d.department_code
  FROM mu_service_visit v
  JOIN mu_facility f ON f.id = v.facility_id
  LEFT JOIN mu_ward w ON w.id = f.ward_id
  LEFT JOIN mu_region r ON r.id = w.region_id
  LEFT JOIN mu_org_unit u ON u.id = f.operating_unit_id
  LEFT JOIN mu_department d ON d.id = u.department_id
 WHERE v.left_at >= %(start)s AND v.left_at < %(end)s AND v.left_at <= %(as_of)s
"""

_FEEDBACK_FACTS = """
SELECT fb.rating, f.facility_code, w.ward_number, r.region_code, d.department_code
  FROM mu_feedback fb
  JOIN mu_incident i ON i.id = fb.incident_id
  LEFT JOIN mu_facility f ON f.id = i.facility_id
  LEFT JOIN mu_ward w ON w.id = COALESCE(i.ward_id, f.ward_id)
  LEFT JOIN mu_region r ON r.id = w.region_id
  LEFT JOIN mu_service s ON s.id = i.service_id
  LEFT JOIN mu_department d ON d.id = s.department_id
 WHERE fb.rating IS NOT NULL
   AND fb.received_at >= %(start)s AND fb.received_at < %(end)s AND fb.received_at <= %(as_of)s
"""

_COMPLAINTS_BY_FACILITY = """
SELECT f.facility_code, count(*) AS n FROM mu_complaint c JOIN mu_facility f ON f.id = c.facility_id
 WHERE c.received_at >= %(start)s AND c.received_at < %(end)s GROUP BY f.facility_code
"""

_POPULATION = """
SELECT w.ward_number, r.region_code, w.population
  FROM mu_ward w LEFT JOIN mu_region r ON r.id = w.region_id
"""

_LEVEL_KEY = {"facility": "facility_code", "ward": "ward_number",
              "region": "region_code", "department": "department_code"}


def _bounds(period_start: datetime.date, period_end: datetime.date):
    """Periods are calendar dates in Johannesburg time, end-exclusive."""
    return (datetime.datetime.combine(period_start, datetime.time(), TZ),
            datetime.datetime.combine(period_end, datetime.time(), TZ))


# --- scoring -----------------------------------------------------------------

def _shrunk(k, n, p0, m: Method):
    """Posterior mean and band of a Beta prior centred on the city rate p0 with
    strength m.prior_strength. NULL below min_n."""
    if n < m.min_n:
        return None, None
    a = m.prior_strength
    mean = (k + a * p0) / (n + a)
    half = m.z * math.sqrt(mean * (1 - mean) / (n + a + 1))
    return round(100 * mean, 1), [round(100 * max(0.0, mean - half), 1),
                                  round(100 * min(1.0, mean + half), 1)]


def _rank(rows, weights):
    """Rank (1 = best) of each subject's weighted composite; unranked if none."""
    scored = []
    for r in rows:
        vals = [(r[d], w) for d, w in weights.items() if r[d] is not None and w > 0]
        if len(vals) >= 1:
            scored.append((sum(v * w for v, w in vals) / sum(w for _, w in vals), r["subject_code"]))
    scored.sort(key=lambda t: (-t[0], t[1]))
    return {code: i + 1 for i, (_, code) in enumerate(scored)}


def compute(conn, period_start, period_end, *, as_of=None, method: Method = DEFAULT):
    """Compute index rows for every subject at every level. Pure read."""
    start, end = _bounds(period_start, period_end)
    as_of = as_of or min(end, datetime.datetime.now(TZ))
    p = {"start": start, "end": end, "as_of": as_of, "rdays": method.recurrence_days}
    cur = conn.cursor(row_factory=dict_row)

    # counts[level][subject][dimension] = [k, n]; one extra "city" bucket for p0
    counts: dict = {lvl: {} for lvl in (*LEVELS, "city")}
    diag: dict = {lvl: {} for lvl in LEVELS}

    def add(fact, dim, success):
        for lvl in (*LEVELS, "city"):
            code = "city" if lvl == "city" else fact[_LEVEL_KEY[lvl]]
            if code is None:
                continue
            kn = counts[lvl].setdefault(code, {}).setdefault(dim, [0, 0])
            kn[0] += int(bool(success))
            kn[1] += 1

    def bump(fact, key, by=1):
        for lvl in LEVELS:
            code = fact[_LEVEL_KEY[lvl]]
            if code is not None:
                d = diag[lvl].setdefault(code, {})
                d[key] = d.get(key, 0) + by

    for f in cur.execute(_INCIDENT_FACTS, p).fetchall():
        if f["ack_due_at"] and start <= f["ack_due_at"] < end and f["ack_due_at"] <= as_of:
            add(f, "responsiveness",
                f["acknowledged_at"] is not None and f["acknowledged_at"] <= f["ack_due_at"])
        if f["resolve_due_at"] and start <= f["resolve_due_at"] < end and f["resolve_due_at"] <= as_of:
            add(f, "resolution",
                f["service_state"] == "confirmed" and f["closed_at"] is not None
                and f["closed_at"] <= f["resolve_due_at"])
        if start <= f["first_reported_at"] < end and f["first_reported_at"] <= as_of:
            add(f, "reliability", not f["is_repeat"] and f["reopen_count"] == 0)
            bump(f, "incidents")

    for v in cur.execute(_VISIT_FACTS, p).fetchall():
        bump(v, "visits")
        if v["minutes_on_site"] is not None and v["minutes_on_site"] < method.instant_minutes:
            # Not a real visit — a scan at the door and out. Excluded from the
            # score, counted, and flagged when it becomes a pattern.
            bump(v, "instant_visits")
            continue
        add(v, "accessibility",
            v["outcome"] in ("helped", "partly_helped")
            and v["minutes_on_site"] is not None and v["minutes_on_site"] <= method.access_minutes)
        if v["rating"] is not None:
            add(v, "experience", v["rating"] >= method.good_rating)
        if v["counters_open_observed"] is not None and v["scheduled_counters"]:
            bump(v, "_staffing_obs")
            bump(v, "_staffing_sum", v["counters_open_observed"] / v["scheduled_counters"])

    for fb in cur.execute(_FEEDBACK_FACTS, p).fetchall():
        add(fb, "experience", fb["rating"] >= method.good_rating)

    complaints = {r["facility_code"]: r["n"] for r in cur.execute(_COMPLAINTS_BY_FACILITY, p)}
    population = {"ward": {}, "region": {}}
    for r in cur.execute(_POPULATION).fetchall():
        if r["population"]:
            population["ward"][r["ward_number"]] = r["population"]
            if r["region_code"]:
                population["region"][r["region_code"]] = \
                    population["region"].get(r["region_code"], 0) + r["population"]

    city = counts["city"].get("city", {})
    p0 = {d: (city[d][0] / city[d][1]) if d in city and city[d][1] else 0.5 for d in DIMENSIONS}

    rows = []
    for lvl in LEVELS:
        for code in sorted(set(counts[lvl]) | set(diag[lvl])):
            c = counts[lvl].get(code, {})
            row = {"level": lvl, "subject_code": code}
            detail = {"n": {}, "band": {}, "flags": [], "diagnostics": {},
                      "method": asdict(method), "city_rate": {d: round(100 * p0[d], 1) for d in DIMENSIONS}}
            for d in DIMENSIONS:
                k, n = c.get(d, [0, 0])
                score, band = _shrunk(k, n, p0[d], method)
                row[d] = score
                detail["n"][d] = n
                if band:
                    detail["band"][d] = band
                elif n:
                    detail["flags"].append(f"insufficient_data:{d}")
            avail = [row[d] for d in DIMENSIONS if row[d] is not None]
            row["composite"] = (round(sum(avail) / len(avail), 1)
                                if len(avail) >= method.min_dimensions else None)

            dg = diag[lvl].get(code, {})
            visits = dg.get("visits", 0)
            if lvl == "facility":
                if visits:
                    detail["diagnostics"]["complaints_per_100_visits"] = \
                        round(100 * complaints.get(code, 0) / visits, 1)
                if dg.get("_staffing_obs"):
                    detail["diagnostics"]["staffing_ratio"] = \
                        round(dg["_staffing_sum"] / dg["_staffing_obs"], 2)
            if lvl in population and population[lvl].get(code):
                detail["diagnostics"]["incidents_per_10k_residents"] = \
                    round(10_000 * dg.get("incidents", 0) / population[lvl][code], 2)
            instant = dg.get("instant_visits", 0)
            if instant:
                detail["diagnostics"]["instant_visits"] = instant
                if visits >= method.instant_flag_min and instant / visits >= method.instant_flag_share:
                    detail["flags"].append("implausible_visits")
            row["detail"] = detail
            rows.append(row)

    # weight sensitivity: rank under equal weights and with each dimension dropped
    for lvl in LEVELS:
        lvl_rows = [r for r in rows if r["level"] == lvl and r["composite"] is not None]
        weightings = [{d: 1 for d in DIMENSIONS}] + \
                     [{d: (0 if d == drop else 1) for d in DIMENSIONS} for drop in DIMENSIONS]
        ranks = [_rank(lvl_rows, w) for w in weightings]
        for r in lvl_rows:
            rs = [rk[r["subject_code"]] for rk in ranks if r["subject_code"] in rk]
            r["detail"]["rank"] = {"equal_weights": ranks[0].get(r["subject_code"]),
                                   "range": [min(rs), max(rs)], "of": len(lvl_rows)}
    return rows


def publish(conn, period_start, period_end, actor, *, as_of=None, method: Method = DEFAULT):
    """Compute and publish every row through the audited action. Returns rows."""
    from ontology_engine import engine

    rows = compute(conn, period_start, period_end, as_of=as_of, method=method)
    for r in rows:
        engine.execute(conn, "record_index_snapshot", {
            "level": r["level"], "subject_code": r["subject_code"],
            "period_start": period_start.isoformat(), "period_end": period_end.isoformat(),
            "method_version": method.version,
            **{d: r[d] for d in (*DIMENSIONS, "composite")},
            "detail": r["detail"]}, actor)
    return rows


def trend(conn, level, subject_code, *, method_version=DEFAULT.version):
    """Published scores over time for one subject, one method — like with like."""
    return conn.execute(
        "SELECT period_start, period_end, accessibility, responsiveness, resolution, "
        "       reliability, experience, composite "
        "  FROM mu_index_snapshot WHERE level=%s AND subject_code=%s AND method_version=%s "
        " ORDER BY period_start", (level, subject_code, method_version)).fetchall()
