"""Process metrics, exposed in Prometheus text format — no client library.

The exposition format is a stable, documented text protocol, and this process
needs counters and one histogram; a dependency is not earning its keep for
that. Everything here is PER-REPLICA and in-memory, the same posture as the
login throttle: an aggregator that scrapes N replicas sums them, and a restart
zeroes them, which Prometheus `rate()` handles by design.

Cardinality is the failure mode to design against, not effort: metrics label
values must come from a SMALL, CLOSED set. Routes are therefore labelled by
their TEMPLATE (`/objects/{type}`), never the raw path — a crawler probing
random URLs must not be able to mint a time series per probe.
"""

import threading
import time

# Latency buckets in seconds. The shape matters more than precision: the
# boundaries bracket "feels instant", "feels slow", and "something is wrong",
# which is what an alert threshold actually gets set on.
BUCKETS = (0.005, 0.025, 0.1, 0.25, 1.0, 5.0)

_lock = threading.Lock()
_counters: dict = {}     # (name, labels_tuple) -> float
_hist_counts: dict = {}  # (name, labels_tuple, upper_bound) -> int
_hist_sums: dict = {}    # (name, labels_tuple) -> float
_started_at = time.time()

# HELP/TYPE lines, keyed by metric name, emitted once per name in render().
_META = {
    "oe_requests_total": ("counter", "HTTP requests, by route template, method and status class"),
    "oe_request_seconds": ("histogram", "HTTP request latency, by route template"),
    "oe_logins_total": ("counter", "Login attempts, by outcome"),
    "oe_process_uptime_seconds": ("gauge", "Seconds since this replica started"),
    "oe_db_pool_size": ("gauge", "Connections currently in the pool"),
    "oe_db_pool_available": ("gauge", "Idle connections available in the pool"),
    "oe_db_pool_waiting": ("gauge", "Requests waiting for a connection"),
    "oe_db_pool_connection_errors": ("gauge", "Connection errors seen by the pool"),
    "oe_feed_age_seconds": ("gauge", "Seconds since each declared feed's last run"),
    "oe_feed_stale": ("gauge", "1 when a feed has outlived its declared latency budget"),
    "oe_feed_rejected_last_run": ("gauge", "Records rejected by each feed's last run"),
}


def inc(name: str, labels: dict = None, value: float = 1.0) -> None:
    key = (name, tuple(sorted((labels or {}).items())))
    with _lock:
        _counters[key] = _counters.get(key, 0.0) + value


def observe(name: str, seconds: float, labels: dict = None) -> None:
    lk = tuple(sorted((labels or {}).items()))
    with _lock:
        _hist_sums[(name, lk)] = _hist_sums.get((name, lk), 0.0) + seconds
        # Store NON-cumulative: one observation lands in exactly ONE bucket
        # (the first bound it fits), and render() does the single cumulation
        # the exposition format requires. Incrementing every qualifying bucket
        # here made render()'s running sum a double-cumulation — buckets
        # exceeded +Inf and histogram_quantile() computed garbage.
        for bound in BUCKETS:
            if seconds <= bound:
                _hist_counts[(name, lk, bound)] = _hist_counts.get((name, lk, bound), 0) + 1
                break
        _hist_counts[(name, lk, None)] = _hist_counts.get((name, lk, None), 0) + 1  # total


def reset() -> None:
    """Tests only."""
    with _lock:
        _counters.clear(); _hist_counts.clear(); _hist_sums.clear()


def _fmt_labels(label_items, extra: dict = None) -> str:
    items = sorted(list(label_items) + list((extra or {}).items()))
    if not items:
        return ""
    body = ",".join(f'{k}="{str(v).replace(chr(92), chr(92)*2).replace(chr(34), chr(92)+chr(34))}"'
                    for k, v in items)
    return "{" + body + "}"


def render(pool_stats: dict = None, feeds: list = None) -> str:
    """The exposition document. Gauges that describe live state (uptime, pool)
    are computed at scrape time rather than tracked."""
    lines = []
    emitted_meta = set()

    def meta(name):
        if name not in emitted_meta and name in _META:
            typ, help_text = _META[name]
            lines.append(f"# HELP {name} {help_text}")
            lines.append(f"# TYPE {name} {typ}")
            emitted_meta.add(name)

    with _lock:
        counters = dict(_counters)
        hist_counts = dict(_hist_counts)
        hist_sums = dict(_hist_sums)

    for (name, labels), value in sorted(counters.items()):
        meta(name)
        lines.append(f"{name}{_fmt_labels(labels)} {value:g}")

    hist_names = sorted({name for (name, _lk) in hist_sums})
    for name in hist_names:
        meta(name)
        for (n, lk), total in sorted(hist_sums.items()):
            if n != name:
                continue
            cumulative = 0
            for bound in BUCKETS:
                cumulative += hist_counts.get((name, lk, bound), 0)
                lines.append(f"{name}_bucket{_fmt_labels(lk, {'le': f'{bound:g}'})} {cumulative}")
            count = hist_counts.get((name, lk, None), 0)
            lines.append(f"{name}_bucket{_fmt_labels(lk, {'le': '+Inf'})} {count}")
            lines.append(f"{name}_sum{_fmt_labels(lk)} {total:g}")
            lines.append(f"{name}_count{_fmt_labels(lk)} {count}")

    meta("oe_process_uptime_seconds")
    lines.append(f"oe_process_uptime_seconds {time.time() - _started_at:g}")

    for key, gauge in (("size", "oe_db_pool_size"), ("available", "oe_db_pool_available"),
                       ("waiting", "oe_db_pool_waiting"),
                       ("connection_errors", "oe_db_pool_connection_errors")):
        value = (pool_stats or {}).get(key)
        if value is not None:
            meta(gauge)
            lines.append(f"{gauge} {value:g}")

    # Feed gauges: labels come from the registry's own declarations — a small,
    # closed set, which is the cardinality rule holding.
    for f in feeds or []:
        lk = (("feed", f["feed"]), ("source", f["source"]))
        if f.get("age_seconds") is not None:
            meta("oe_feed_age_seconds")
            lines.append(f"oe_feed_age_seconds{_fmt_labels(lk)} {f['age_seconds']:g}")
        meta("oe_feed_stale")
        lines.append(f"oe_feed_stale{_fmt_labels(lk)} {1 if f['stale'] else 0}")
        meta("oe_feed_rejected_last_run")
        lines.append(f"oe_feed_rejected_last_run{_fmt_labels(lk)} {f['rejected_last_run']:g}")

    return "\n".join(lines) + "\n"


METHODS = frozenset(("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"))


def record_request(method: str, route_template: str, status: int, seconds: float) -> None:
    """One call per request, from the access-log middleware. The status is
    bucketed to its class (2xx/4xx/5xx) — per-code series are cardinality spent
    on distinctions no alert actually fires on. The METHOD is bucketed to the
    closed set for the same reason the route is templated: it arrives from the
    wire, and a crawler sending invented verbs must not mint series."""
    labels = {"method": method if method in METHODS else "other",
              "route": route_template,
              "status": f"{status // 100}xx"}
    inc("oe_requests_total", labels)
    observe("oe_request_seconds", seconds, {"route": route_template})
