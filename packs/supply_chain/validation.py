"""The validation report — Discovery deliverable 1, and the first thing a client
sees of their own data through our eyes.

Every record is read, mapped, type-coerced and link-resolved for real, in one
transaction, which is then discarded. Nothing is written, and links are still
genuinely checked — see `validate` for why a dry run cannot do both. "Your
export is fine, surely" becomes a per-field list of what actually fails, before
anyone's data is touched and before a baseline is built on top of it.

Two things it must never do. It must not summarise rejects into a number — a
count tells a systems owner nothing they can act on, and the whole value of this
document is that it hands them a fixable list. And it must not present a partial
binding as a working one: what the data does NOT support belongs in the report,
in the same breath as what it does, because that is the sentence which decides
the gate.
"""

from collections import defaultdict

from ontology_engine.capability import derive, render as render_profile
from ontology_engine.errors import RecordRejected, UnknownSource
from ontology_engine.ingest import run_report, sync
from ontology_engine.registry import load_alert_classes, load_bindings

from .extract import FEED_ORDER

MAX_EXAMPLES = 3


class _Discard(Exception):
    """Sentinel: unwind the outer transaction once every feed has been read."""


def validate(conn, source_api_name: str, *, feeds=FEED_ORDER) -> dict:
    """Load every feed in dependency order inside ONE transaction, then roll it back.

    The obvious implementation — `dry_run=True` per feed — cannot work, and the
    reason is worth stating because it looks right until you run it. A dry run
    writes nothing, so when the batch feed tries to resolve its SKU link there
    are no SKUs to resolve against, and every linked feed rejects every row. The
    report would then blame the client's data for a limitation of the check.

    So the feeds are loaded FOR REAL, in dependency order, so each resolves
    against the one before it — and the whole thing is discarded at the end. The
    client's promise still holds exactly: nothing is written. What changes is
    that link resolution is genuinely exercised rather than guaranteed to fail.

    Each feed also gets its own savepoint. An adapter that cannot read a file
    would otherwise poison the transaction and take every later feed with it,
    turning one missing file into a report that says everything is broken.
    """
    results = []
    try:
        with conn.transaction():
            for feed in feeds:
                try:
                    with conn.transaction():          # savepoint per feed
                        outcome = sync(conn, source_api_name, feed)
                        report = run_report(conn, outcome["run_id"])
                        results.append({"feed": feed, "counts": outcome["counts"],
                                        "rejects": report["rejects"], "error": None})
                except (UnknownSource, RecordRejected) as e:
                    results.append({"feed": feed, "counts": None, "rejects": [],
                                    "error": str(e)})
                except Exception as e:                # noqa: BLE001
                    # A file that is not where the binding expects it, or a
                    # permission problem. Still a finding, still theirs to fix.
                    results.append({"feed": feed, "counts": None, "rejects": [],
                                    "error": f"{type(e).__name__}: {e}"})
            raise _Discard
    except _Discard:
        pass
    return {"source": source_api_name, "feeds": results}


def _reject_groups(rejects) -> list:
    grouped = defaultdict(list)
    for r in rejects:
        grouped[r["reason"]].append(r)
    return sorted(grouped.items(), key=lambda kv: -len(kv[1]))


def render(conn, validation: dict, workflow: str) -> str:
    """The client-facing document. Plain text, walked through in a workshop.

    Ends with the generated capability profile rather than a summary, because
    the profile is the honest answer to the only question that matters at the
    gate: given what you actually sent, what can this run?
    """
    lines = [
        "DATA VALIDATION REPORT",
        f"source: {validation['source']}",
        "",
        "Nothing was written. Every record below was read, mapped, type-coerced",
        "and resolved against the ontology in a single transaction, which was",
        "then discarded — so links were genuinely checked, not assumed.",
        "",
        "FEEDS",
    ]

    total_read = total_rejected = 0
    blocked = []
    for feed in validation["feeds"]:
        if feed["error"]:
            blocked.append(feed["feed"])
            lines.append(f"  {feed['feed']:<18} COULD NOT RUN — {feed['error']}")
            continue
        c = feed["counts"]
        total_read += c["read"]
        total_rejected += c["rejected"]
        share = (c["rejected"] / c["read"] * 100) if c["read"] else 0.0
        lines.append(
            f"  {feed['feed']:<18} read {c['read']:>7}   "
            f"would insert {c['inserted']:>7}   update {c['updated']:>7}   "
            f"REJECTED {c['rejected']:>7} ({share:.1f}%)")

    lines += ["", f"  {'TOTAL':<18} read {total_read:>7}   "
                  f"rejected {total_rejected:>7}"]

    lines += ["", "WHAT WAS REJECTED, AND WHY"]
    any_rejects = False
    for feed in validation["feeds"]:
        if not feed["rejects"]:
            continue
        any_rejects = True
        lines.append(f"\n  {feed['feed']}")
        for reason, rows in _reject_groups(feed["rejects"]):
            lines.append(f"    {len(rows):>6} x  {reason}")
            for r in rows[:MAX_EXAMPLES]:
                lines.append(f"             e.g. {r['natural_key'] or '(no key)'}")
            if len(rows) > MAX_EXAMPLES:
                lines.append(f"             ... and {len(rows) - MAX_EXAMPLES} more")
    if not any_rejects:
        lines.append("  Nothing was rejected.")

    if blocked:
        lines += ["", "FEEDS THAT COULD NOT BE READ AT ALL",
                  "  " + ", ".join(blocked),
                  "  These usually mean the file is not where the binding expects it,",
                  "  or a master feed above it has not been supplied yet."]

    lines += ["", "-" * 66, ""]
    lines.append(render_profile(derive(workflow, load_alert_classes(conn, workflow),
                                       load_bindings(conn))))
    lines += [
        "",
        "This profile is generated from the bindings above, not written by hand.",
        "It is what the pilot can monitor with the data as supplied — and each",
        "line that is OFF names the specific change that would switch it on.",
    ]
    return "\n".join(lines)
