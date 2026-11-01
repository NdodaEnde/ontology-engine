"""Snapshot reconciliation: remove what a source no longer sends.

Upserting by id never deletes, so a record removed at the source (a
diagnosis entered in error, a deleted patient) would otherwise live on in the
engine. A source that always sends a scope's WHOLE record (SurgiScan sends a
patient's entire chart on every change) can say so, and the engine then
removes, for each patient in the push, this source's records of that patient
that the push left out.

Opt-in at two levels, so nothing is deleted by accident:
  * the source declares config["snapshot"] = {"scope_feed": "patients",
    "scope_fk": "patient_id"}: which feed's records are the scopes, and which
    column ties a record to its scope;
  * each push says it is a snapshot (for FHIR, a Bundle meta tag; see
    ingest/fhir.py). An untagged push only upserts, as before.

What is removed, and what never is:
  * Only records this source put there (the ingest_record ledger), of a scope
    this push carried. Another source's records of the same patient (a
    hospital's lab results) are never touched.
  * A record the push carried but rejected counts as sent: a validation
    failure is not a deletion. A feed with a record rejected before it had a
    key is left alone entirely, since what it carried cannot be known.
  * Children before parents (feed order reversed). A row something else still
    points at is kept and counted, never forced.
  * A scope the push DELETES (a FHIR DELETE entry) is a snapshot with nothing
    in it: all this source's records of it go, then the scope's own ledger
    row; the scope object itself goes only if no other source holds it and
    nothing points at it.

Deleted rows keep their past: the history trigger writes each one to
object_history, where as-of reads still find it.
"""

import json

from psycopg import errors, sql
from psycopg.rows import dict_row


def _key(rid):
    return json.dumps([str(rid)], separators=(",", ":"))


def _has_column(cur, table, column):
    return cur.execute(
        "SELECT 1 FROM information_schema.columns WHERE table_name = %s AND column_name = %s",
        (table, column)).fetchone() is not None


def _delete(conn, cur, table, target_id, ledger_id):
    """Delete one object and its ledger row together, or neither."""
    try:
        with conn.transaction():
            cur.execute(sql.SQL("DELETE FROM {} WHERE id::text = %s").format(sql.Identifier(table)),
                        (target_id,))
            cur.execute("DELETE FROM ingest_record WHERE id = %s", (ledger_id,))
        return True
    except errors.ForeignKeyViolation:
        return False


def reconcile(conn, source, feed_order, scope, seen, deleted_ids=()):
    """Returns {feed: {"deleted": n, "kept": n}} for the feeds it touched."""
    cur = conn.cursor(row_factory=dict_row)
    scope_feed, fk = scope["scope_feed"], scope["scope_fk"]
    deleted_keys = {_key(rid) for rid in deleted_ids}
    roots = {k for k in seen.get(scope_feed, ()) if k is not None} | deleted_keys
    out = {}

    def tally(feed, removed):
        counts = out.setdefault(feed, {"deleted": 0, "kept": 0})
        counts["deleted" if removed else "kept"] += 1

    for root_key in sorted(roots):
        root = cur.execute(
            "SELECT id, target_table, target_id FROM ingest_record "
            "WHERE source_system = %s AND feed = %s AND natural_key = %s",
            (source, scope_feed, root_key)).fetchone()
        if root is None:
            continue
        for feed in reversed(feed_order):
            if feed == scope_feed or None in seen.get(feed, ()):
                continue
            tables = [r["target_table"] for r in cur.execute(
                "SELECT DISTINCT target_table FROM ingest_record WHERE source_system = %s AND feed = %s",
                (source, feed)).fetchall()]
            for table in tables:
                if not _has_column(cur, table, fk):
                    continue
                rows = cur.execute(sql.SQL(
                    "SELECT r.id, r.natural_key, r.target_id FROM ingest_record r "
                    "JOIN {} t ON t.id::text = r.target_id "
                    "WHERE r.source_system = %s AND r.feed = %s AND t.{}::text = %s").format(
                        sql.Identifier(table), sql.Identifier(fk)),
                    (source, feed, root["target_id"])).fetchall()
                for r in rows:
                    if r["natural_key"] not in seen.get(feed, set()):
                        tally(feed, _delete(conn, cur, table, r["target_id"], r["id"]))
        if root_key in deleted_keys:
            others = cur.execute(
                "SELECT 1 FROM ingest_record WHERE target_table = %s AND target_id = %s "
                "AND id <> %s LIMIT 1", (root["target_table"], root["target_id"], root["id"])).fetchone()
            if others:                       # another source holds this patient: let go of it only
                cur.execute("DELETE FROM ingest_record WHERE id = %s", (root["id"],))
                tally(scope_feed, False)
            else:
                removed = _delete(conn, cur, root["target_table"], root["target_id"], root["id"])
                if not removed:              # something still points at it: let go, keep the object
                    cur.execute("DELETE FROM ingest_record WHERE id = %s", (root["id"],))
                tally(scope_feed, removed)
    return out
