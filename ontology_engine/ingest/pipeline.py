"""The sync pipeline — the one path every adapter feeds into.

    read (adapter) -> map + coerce -> natural key -> upsert -> provenance

Three properties this is built around:

IDEMPOTENT. A feed re-run must converge, not duplicate. `ingest_record` is keyed
UNIQUE on (source_system, feed, natural_key), so the second run finds the row it
wrote the first time and updates that object rather than inserting a twin. This
is the same state-based contract the schema generator holds: run it twice, get
the same world.

CHANGE-DETECTING. The hash is computed over the MAPPED record, not the raw one,
so a client reordering columns or adding an unmapped field does not produce a
storm of no-op updates. Unchanged records cost one SELECT and a `last_seen`
touch.

PER-RECORD ATOMIC. Each source record is its own transaction covering both the
target write and its provenance row — they commit together or not at all, so the
ledger can never claim to have ingested something it did not. One malformed
record is rejected and the run carries on; a run of 100k good rows is not lost
to one bad one.
"""

import hashlib
import json

from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Json

from ..errors import RecordRejected
from .adapters import get_adapter
from .mapping import (
    load_mapping, load_source, map_record, natural_key_is_personal,
    natural_key_of, redact_reject, resolve_links,
)

COUNT_KEYS = ("read", "inserted", "updated", "matched", "unchanged", "rejected")


def _hash(mapped: dict) -> str:
    return hashlib.sha256(
        json.dumps({k: str(v) for k, v in sorted(mapped.items())},
                   separators=(",", ":")).encode()
    ).hexdigest()


# --- run ledger --------------------------------------------------------------
def _start_run(conn, source, feed):
    return conn.execute(
        "INSERT INTO ingest_run (source_system, feed) VALUES (%s,%s) RETURNING id",
        (source, feed)).fetchone()["id"]


def _finish_run(conn, run_id, status, counts, error=None):
    conn.execute(
        "UPDATE ingest_run SET status=%s, counts=%s, error=%s, finished_at=now() WHERE id=%s",
        (status, Json(counts), error, run_id))


def _reject(conn, run_id, source, feed, natural_key, payload, reason):
    conn.execute(
        """INSERT INTO ingest_reject
               (run_id, source_system, feed, natural_key, payload, reason)
           VALUES (%s,%s,%s,%s,%s,%s)""",
        (run_id, source, feed, natural_key, Json(payload), reason))


# --- the target write --------------------------------------------------------
def _param(value):
    """A jsonb property arrives as a list or dict (mapping coerces it so). Sent
    bare, psycopg adapts a list as a Postgres ARRAY and cannot adapt a dict at
    all, so the write fails on the first non-empty one. Wrapped, it is JSON."""
    return Json(value) if isinstance(value, (dict, list)) else value


def _insert_object(cur, table, mapped):
    cols = [c for c in mapped if mapped[c] is not None]
    if not cols:
        raise RecordRejected("record maps to no non-empty properties")
    stmt = sql.SQL("INSERT INTO {} ({}) VALUES ({}) RETURNING id").format(
        sql.Identifier(table),
        sql.SQL(", ").join(sql.Identifier(c) for c in cols),
        sql.SQL(", ").join(sql.Placeholder() for _ in cols),
    )
    cur.execute(stmt, [_param(mapped[c]) for c in cols])
    return cur.fetchone()["id"]


def _update_object(cur, table, target_id, mapped, update_mode="replace", force=frozenset()):
    """replace: write every mapped field, including the ones that became None —
    a value cleared in a FULL EXPORT must clear here too, or the ontology keeps
    asserting something the source no longer says.

    merge: skip the empty ones. Correct for EVENT STREAMS, where each message is
    a partial view of the object. An HL7 A03 discharge carries no admit time,
    and replacing would blank the admission it is completing.

    `force` columns are written even when None under merge. These are link
    resolutions whose source field WAS present in the message — "the patient
    moved, to a ward we cannot identify" — where keeping the old value would
    leave the record attributed to a parent it has left. Absent-from-message
    and asserted-but-unresolvable must not collapse into the same behaviour."""
    columns = {k: v for k, v in mapped.items()
               if update_mode == "replace" or v is not None or k in force}
    if not columns:
        return 1                       # nothing new to say; the row still exists
    stmt = sql.SQL("UPDATE {} SET {} WHERE id::text = %s").format(
        sql.Identifier(table),
        sql.SQL(", ").join(
            sql.SQL("{} = {}").format(sql.Identifier(c), sql.Placeholder()) for c in columns),
    )
    cur.execute(stmt, [*map(_param, columns.values()), str(target_id)])
    return cur.rowcount


def _existing(cur, source, feed, natural_key):
    cur.execute(
        """SELECT id, target_id, source_hash FROM ingest_record
            WHERE source_system=%s AND feed=%s AND natural_key=%s""",
        (source, feed, natural_key))
    return cur.fetchone()


def _match(cur, mapping, mapped):
    """The one existing object this record is, by a strong identifier, or None.

    Tried only for a record this feed has never seen (the ledger already knows
    the rest). Exactly one hit attaches; two or more is a duplicate someone
    must resolve, and guessing would put one person's results in another's
    record — so it is a reject, with the identifier NAMED and its value not."""
    for prop in mapping.match_on:
        value = mapped.get(prop)
        if value is None:
            continue
        rows = cur.execute(
            sql.SQL("SELECT id FROM {} WHERE {} = %s LIMIT 2").format(
                sql.Identifier(mapping.backing_table), sql.Identifier(prop)),
            (value,)).fetchall()
        if len(rows) == 1:
            return rows[0]["id"]
        if len(rows) > 1:
            raise RecordRejected(
                f"matches more than one existing {mapping.object_type} on {prop}: "
                "resolve the duplicate records first")
    return None


def _upsert(cur, source, mapping, mapped, natural_key, digest, dry_run,
            authoritative=frozenset()):
    """Return one of: inserted | updated | matched | unchanged."""
    prior = _existing(cur, source.api_name, mapping.feed, natural_key)

    if prior and prior["source_hash"] == digest:
        if not dry_run:
            cur.execute("UPDATE ingest_record SET last_seen=now() WHERE id=%s", (prior["id"],))
        return "unchanged"

    if dry_run:
        if prior:
            return "updated"
        return "matched" if _match(cur, mapping, mapped) is not None else "inserted"

    if prior:
        # The provenance row can outlive its object if someone deleted the row
        # out from under us. Fall through to a fresh insert rather than
        # reporting a silent no-op update.
        if _update_object(cur, mapping.backing_table, prior["target_id"], mapped,
                          mapping.update_mode, force=authoritative):
            cur.execute(
                "UPDATE ingest_record SET source_hash=%s, last_seen=now() WHERE id=%s",
                (digest, prior["id"]))
            return "updated"

    outcome = "inserted"
    target_id = None if prior else _match(cur, mapping, mapped)
    if target_id is not None:
        # Another source already holds this object: attach, and update it the
        # way this feed updates (a patient feed merges, so one source cannot
        # blank what another supplied).
        _update_object(cur, mapping.backing_table, target_id, mapped,
                       mapping.update_mode, force=authoritative)
        outcome = "matched"
    else:
        target_id = _insert_object(cur, mapping.backing_table, mapped)
    cur.execute(
        """INSERT INTO ingest_record
               (source_system, feed, natural_key, target_table, target_id, source_hash)
           VALUES (%s,%s,%s,%s,%s,%s)
           ON CONFLICT (source_system, feed, natural_key) DO UPDATE
               SET target_id = EXCLUDED.target_id,
                   source_hash = EXCLUDED.source_hash,
                   last_seen = now()""",
        (source.api_name, mapping.feed, natural_key,
         mapping.backing_table, str(target_id), digest))
    return outcome


def _append(cur, source, mapping, mapped, natural_key, dry_run):
    """The telemetry write: a reading is a NEW FACT, never an update.

    What append sheds against _upsert: the mapped-record hash (never computed),
    the change comparison, the last_seen touch, and the entire update path — a
    reading that "changed" is a contradiction in terms, so a re-arriving
    natural key is simply already-seen. What it deliberately KEEPS is the
    ledger row per reading, because that row is what makes a re-run CONVERGE
    instead of duplicate. The roadmap's sketch traded that for ledger size;
    idempotency is not the part of this pipeline that was for sale."""
    if _existing(cur, source.api_name, mapping.feed, natural_key):
        return "unchanged"                       # already recorded; facts do not change
    if dry_run:
        return "inserted"
    target_id = _insert_object(cur, mapping.backing_table, mapped)
    cur.execute(
        """INSERT INTO ingest_record
               (source_system, feed, natural_key, target_table, target_id, source_hash)
           VALUES (%s,%s,%s,%s,%s,'')
           ON CONFLICT (source_system, feed, natural_key) DO NOTHING""",
        (source.api_name, mapping.feed, natural_key,
         mapping.backing_table, str(target_id)))
    return "inserted"


# --- the entry point ---------------------------------------------------------
def sync(conn, source_api_name: str, feed: str, *, dry_run: bool = False,
         records=None, seen=None) -> dict:
    """Run one feed from one source. Returns {run_id, counts, status}.

    `records`, when given, replaces the adapter's read: records PUSHED to the
    engine (ingest/push.py) take exactly the path a file's do — mapping, links,
    rejects, provenance, the run ledger — so a push is not a second pipeline.

    `seen`, when given, is a set this run adds every natural key it met to,
    written or rejected, and None for a record rejected before it had one.
    Snapshot reconciliation (ingest/reconcile.py) deletes only what a push
    left out, so a record that merely failed validation must count as sent.

    dry_run reads, maps, coerces and files rejects, but writes nothing to the
    target tables. It is the first thing to run at a client site: it turns "your
    export is fine, surely" into a per-field list of what actually fails, before
    anyone's data is touched.
    """
    source = load_source(conn, source_api_name)
    mapping = load_mapping(conn, source, feed)      # raises on a bad mapping, before any run
    adapter = get_adapter(source.adapter)

    run_id = _start_run(conn, source_api_name, feed)
    counts = dict.fromkeys(COUNT_KEYS, 0)
    # One cursor for the whole run, and a per-run lookup cache: a feed's link
    # values repeat heavily (a hospital has a handful of wards), and source data
    # is read once per run, so cache hits cannot go stale within it.
    cur = conn.cursor(row_factory=dict_row)
    link_cache: dict = {}

    try:
        for raw in (adapter.read(source.config, feed) if records is None else records):
            counts["read"] += 1
            natural_key = None
            try:
                # One record = one transaction covering BOTH the object write and
                # its provenance row, so the ledger can never drift from reality.
                with conn.transaction():
                    mapped = map_record(raw, mapping)
                    natural_key = natural_key_of(mapped, mapping)
                    if seen is not None:
                        seen.add(natural_key)
                    # Resolved FKs are folded in BEFORE hashing, so a record
                    # re-pointed at a different parent counts as changed.
                    resolved, authoritative = resolve_links(cur, raw, mapping, link_cache)
                    mapped.update(resolved)
                    if mapping.update_mode == "append":
                        outcome = _append(cur, source, mapping, mapped,
                                          natural_key, dry_run)
                    else:
                        outcome = _upsert(cur, source, mapping, mapped,
                                          natural_key, _hash(mapped), dry_run,
                                          authoritative)
                counts[outcome] += 1
            except RecordRejected as e:
                if seen is not None and natural_key is None:
                    seen.add(None)
                # The stored payload is redacted AT WRITE — the raw record is
                # the one copy of the source data that would otherwise sit
                # verbatim (full PID segments included) in a triage table.
                # What map_record could not produce never existed to store, so
                # nothing is lost that was ever safe to keep.
                if natural_key is not None and natural_key_is_personal(mapping):
                    natural_key = "[redacted]"
                _reject(conn, run_id, source_api_name, feed, natural_key,
                        redact_reject(raw, mapping), str(e))
                counts["rejected"] += 1
    except Exception as e:                          # adapter blew up mid-stream
        _finish_run(conn, run_id, "failed", counts, str(e))
        raise

    _finish_run(conn, run_id, "succeeded", counts)
    return {"run_id": run_id, "counts": counts, "status": "succeeded", "dry_run": dry_run}


def run_report(conn, run_id):
    """What a run did, plus every record it refused and why — the artifact you
    walk a client through in pilot week 2."""
    cur = conn.cursor(row_factory=dict_row)
    cur.execute("SELECT * FROM ingest_run WHERE id = %s", (run_id,))
    run = cur.fetchone()
    cur.execute(
        "SELECT natural_key, reason, payload FROM ingest_reject WHERE run_id = %s "
        "ORDER BY rejected_at", (run_id,))
    return {"run": run, "rejects": cur.fetchall()}
