"""The pipeline's self-awareness: what is due, in what order, and what is late.

Three derivations over declarations that already exist — no new state, no
resident daemon. The scheduler is a CRON LINE calling `oe_admin sync-due`,
which asks `due_feeds` what to run and `feed_order` how to sequence it; the
monitors are `feed_health`, which compares the run ledger against each
mapping's declared latency_class. A deployment that lies to none of its
declarations gets scheduling, ordering and staleness alarms for free.

WHY DERIVED ORDER: extract.py records the discovery the hard way — "feed
order is load-bearing; masters before positions, or every stock row lands in
the reject ledger with a correct and unhelpful complaint." The dependency was
always sitting in link_map (a feed whose links resolve against tables another
feed populates must run after it); deriving it retires the memory.

WHY GRACE ON BUDGETS: a daily feed that lands an hour late must not page at
24h01. The staleness budget is the declared cadence plus slack proportionate
to it — the alarm is for a feed that has STOPPED, not one that is breathing
slightly off-beat.
"""

from psycopg.rows import dict_row

from ..errors import OntologyEngineError
from .mapping import load_mapping, load_source

# latency_class -> staleness budget, seconds. None = undeclared: never "due",
# never "stale" — an unscheduled feed is manual, and inventing a cadence for it
# would manufacture false alarms out of a missing declaration.
BUDGETS = {
    "realtime": 15 * 60,
    "intraday": 6 * 3600,
    "daily": 26 * 3600,
    "weekly": 8 * 86400,
    "monthly": 33 * 86400,
}


class FeedCycle(OntologyEngineError):
    """link_map dependencies form a cycle, so no valid order exists. Loud and
    named, because the alternative is a scheduler that quietly picks one."""


def _mappings(conn, source_api=None):
    cur = conn.cursor(row_factory=dict_row)
    cur.execute(
        """SELECT ss.api_name AS source, sm.feed, sm.latency_class,
                  ot.backing_table
             FROM source_mapping sm
             JOIN source_system ss ON ss.id = sm.source_system_id
             JOIN object_type ot ON ot.id = sm.object_type_id
            WHERE %s::text IS NULL OR ss.api_name = %s
            ORDER BY ss.api_name, sm.feed""",
        (source_api, source_api))
    return cur.fetchall()


def feed_order(conn, source_api: str) -> list:
    """The source's feeds, dependency-first, derived from link_map.

    A feed depends on another when its links resolve against a table the other
    populates. Ties keep declaration order (sorted by feed name for
    determinism, like the fleet)."""
    rows = _mappings(conn, source_api)
    source = load_source(conn, source_api)
    feeds = [r["feed"] for r in rows]
    table_of = {r["feed"]: r["backing_table"] for r in rows}
    # EVERY feeder of a table is a dependency — with a full feed and a delta
    # feed into the same table, ordering against only the first re-creates
    # the reject storm this derivation exists to retire.
    fed_by = {}
    for feed, table in table_of.items():
        fed_by.setdefault(table, set()).add(feed)

    depends = {}
    for feed in feeds:
        mapping = load_mapping(conn, source, feed)
        depends[feed] = {feeder
                         for l in mapping.links
                         for feeder in fed_by.get(l.target_table, ())
                         if feeder != feed}

    ordered, placed = [], set()
    remaining = sorted(feeds)
    while remaining:
        ready = [f for f in remaining if depends[f] <= placed]
        if not ready:
            raise FeedCycle(
                f"feeds {sorted(remaining)} on source {source_api!r} depend on "
                "each other in a cycle — no valid sync order exists")
        for f in ready:
            ordered.append(f); placed.add(f)
        remaining = [f for f in remaining if f not in placed]
    return ordered


def _last_runs(conn):
    """{(source, feed): last run row}, one query — the ledger is the truth."""
    cur = conn.cursor(row_factory=dict_row)
    cur.execute(
        """SELECT DISTINCT ON (source_system, feed)
                  source_system, feed, status, started_at, finished_at, error, counts,
                  EXTRACT(EPOCH FROM (now() - started_at)) AS age_seconds
             FROM ingest_run
            ORDER BY source_system, feed, started_at DESC""")
    return {(r["source_system"], r["feed"]): r for r in cur.fetchall()}


def due_feeds(conn, source_api: str = None) -> list:
    """[(source, feed, reason)] — what sync-due should run, and why (the
    reason is printed by the operator command; a scheduler that cannot say why
    it ran something is a scheduler nobody trusts)."""
    last = _last_runs(conn)
    due = []
    for m in _mappings(conn, source_api):
        budget = BUDGETS.get(m["latency_class"])
        if budget is None:
            continue                      # undeclared cadence = manual feed
        run = last.get((m["source"], m["feed"]))
        if run is None:
            due.append((m["source"], m["feed"], "never run"))
        elif run["status"] == "failed":
            due.append((m["source"], m["feed"], f"last run failed: {run['error']}"))
        elif run["age_seconds"] > budget:
            hours = run["age_seconds"] / 3600
            due.append((m["source"], m["feed"],
                        f"last run {hours:.1f}h ago exceeds the "
                        f"{m['latency_class']} budget"))
    return due


def run_due(conn, source_api: str = None, runner=None) -> list:
    """Run everything due, per source, in DERIVED order — the cron entrypoint.
    `runner(conn, source, feed)` is injectable so order is testable without
    files; the default is the real sync."""
    if runner is None:
        from .pipeline import sync
        runner = sync
    due = due_feeds(conn, source_api)
    due_set = {(s, f) for s, f, _ in due}
    ran, failed = [], []
    for source in sorted({s for s, _, _ in due}):
        for feed in feed_order(conn, source):
            if (source, feed) not in due_set:
                continue
            # One broken feed must not starve the cycle: sync already records
            # its own failed run (which keeps it due and lights feed_health),
            # so the cron's job is to keep going — head-of-line blocking would
            # silently stop EVERY feed behind one corrupt file, forever.
            try:
                runner(conn, source, feed)
                ran.append((source, feed))
            except Exception as e:                     # noqa: BLE001 — isolate feeds
                failed.append((source, feed, str(e)))
    return {"ran": ran, "failed": failed}


def feed_health(conn, source_api: str = None) -> list:
    """One row per declared feed: the facts an alert fires on.

    stale means the feed has outlived its declared budget WITHOUT a successful
    run — capability.py refuses a workflow whose bindings cannot support its
    mode at startup; this is the same check made continuous, which is the
    difference between catching a dead feed and discovering in week three that
    the control tower has been reading a monthly extract."""
    last = _last_runs(conn)
    out = []
    for m in _mappings(conn, source_api):
        run = last.get((m["source"], m["feed"]))
        budget = BUDGETS.get(m["latency_class"])
        counts = (run or {}).get("counts") or {}
        out.append({
            "source": m["source"], "feed": m["feed"],
            "latency_class": m["latency_class"],
            "last_status": run["status"] if run else None,
            "last_error": run["error"] if run else None,
            "age_seconds": int(run["age_seconds"]) if run else None,
            "rejected_last_run": counts.get("rejected", 0),
            "read_last_run": counts.get("read", 0),
            "stale": (budget is not None
                      and (run is None or run["status"] == "failed"
                           or run["age_seconds"] > budget)),
        })
    return out
