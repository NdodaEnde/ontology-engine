"""Push: a source sends its records to the engine as they change.

The pull path (a scheduled sync reading a file) suits a nightly export; a
practice system saving a blood pressure wants it in the engine within a minute,
which is the step 2 exit test. A push carries one document (for FHIR: a
Bundle or NDJSON), and every feed the source declares runs over it in the
source's `feed_order`, so patients exist before the observations that point
at them.

An adapter takes part by offering two methods beside `read`:
    parse(text)                        -> the document, parsed once
    records_for(parsed, config, feed)  -> that feed's flat records
and, to let a source remove what it no longer holds, a third:
    snapshot_of(parsed, config, feed)  -> (is a snapshot, ids it deletes)
A source opts in with config["snapshot"] = {"scope_feed", "scope_fk"}; see
ingest/reconcile.py.
"""

from ..errors import UnknownAdapter
from .adapters import get_adapter
from .mapping import load_source
from .pipeline import sync
from .reconcile import reconcile

MAX_PUSH_BYTES = 10 * 1024 * 1024


def push(conn, source_api_name: str, text: str) -> dict:
    """Run every declared feed of `source_api_name` over one pushed document.
    Returns {feed: run report}."""
    source = load_source(conn, source_api_name)
    adapter = get_adapter(source.adapter)
    if not (hasattr(adapter, "parse") and hasattr(adapter, "records_for")):
        raise UnknownAdapter(f"adapter {source.adapter!r} does not accept pushed data")
    order = source.config.get("feed_order")
    if not order:
        raise UnknownAdapter(f"source {source_api_name!r} declares no feed_order to push into")
    parsed = adapter.parse(text)
    seen = {feed: set() for feed in order}
    report = {feed: sync(conn, source_api_name, feed, seen=seen[feed],
                         records=adapter.records_for(parsed, source.config, feed))
              for feed in order}
    scope = source.config.get("snapshot")
    if scope and hasattr(adapter, "snapshot_of"):
        is_snapshot, deleted = adapter.snapshot_of(parsed, source.config, scope["scope_feed"])
        if is_snapshot:
            for feed, outcome in reconcile(conn, source_api_name, order, scope, seen,
                                           deleted).items():
                report[feed]["reconciled"] = outcome
    return report
