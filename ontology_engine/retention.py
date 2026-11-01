"""History retention: how long superseded versions are kept.

object_history keeps every version of every object, which is what makes
as-of reads and audits possible, and also what POPIA's retention principle
(s14: kept no longer than necessary) eventually turns against. This module is
the one way versions leave:

  * Policy is data, per table, in history_retention ('*' for the rest). With
    no policy nothing is pruned: the period is a legal decision (HPCSA: health
    records at least six years after the last contact), never a default.
  * Only CLOSED versions go: superseded states, and the last state of an
    object deleted at its source. The current state of a live object is never
    touched, however old.
  * The database enforces it too. The history guard allows a DELETE only of a
    version closed before the cutoff this run sets in app.history_prune_before,
    so a bug here cannot remove an open or recent version.
  * Each run is logged (history_prune_log): who, which table, the cutoff, how
    many versions went.

Use `oe_admin prune-history` (dry run by default; --apply to remove).
"""

import datetime as dt

from psycopg.rows import dict_row


def policies(conn):
    return {r["table_name"]: r["keep_days"] for r in conn.cursor(row_factory=dict_row).execute(
        "SELECT table_name, keep_days FROM history_retention").fetchall()}


def set_policy(conn, table_name, keep_days, reason):
    conn.execute(
        "INSERT INTO history_retention (table_name, keep_days, reason) VALUES (%s,%s,%s) "
        "ON CONFLICT (table_name) DO UPDATE SET keep_days = EXCLUDED.keep_days, reason = EXCLUDED.reason",
        (table_name, keep_days, reason))


def prune(conn, *, actor, apply=False, now=None):
    """Returns {table: {"cutoff", "removable"[, "removed"]}} for every table with history."""
    now = now or dt.datetime.now(dt.timezone.utc)
    rules = policies(conn)
    cur = conn.cursor(row_factory=dict_row)
    out = {}
    for table in [r["table_name"] for r in cur.execute(
            "SELECT DISTINCT table_name FROM object_history ORDER BY 1").fetchall()]:
        keep = rules.get(table, rules.get("*"))
        if keep is None:
            continue
        cutoff = now - dt.timedelta(days=keep)
        n = cur.execute("SELECT count(*) AS n FROM object_history WHERE table_name = %s "
                        "AND valid_to IS NOT NULL AND valid_to < %s", (table, cutoff)).fetchone()["n"]
        out[table] = {"cutoff": cutoff.isoformat(), "removable": n}
        if apply and n:
            with conn.transaction():
                cur.execute("SELECT set_config('app.history_prune_before', %s, true)", (cutoff.isoformat(),))
                removed = cur.execute("DELETE FROM object_history WHERE table_name = %s "
                                      "AND valid_to IS NOT NULL AND valid_to < %s",
                                      (table, cutoff)).rowcount
                cur.execute("INSERT INTO history_prune_log (actor, table_name, cutoff, rows_removed) "
                            "VALUES (%s,%s,%s,%s)", (actor, table, cutoff, removed))
            out[table]["removed"] = removed
    return out
