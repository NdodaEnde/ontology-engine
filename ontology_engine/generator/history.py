"""Object history (step 4b), generated like RLS: every generated table carries
the object_history_capture trigger (db/fixtures.sql), so every version of every
object is kept and any object can be read as it stood at a past moment.

Declarative like the rest of the generator: the trigger is introspected, and a
re-run with nothing missing plans nothing. Attaching it to a table that
already has rows backfills them as their first version, valid from now: the
engine cannot know what they were before it started keeping history, and says
so by not pretending.
"""

from psycopg.rows import tuple_row

from .model import Change, Risk

TRIGGER = "object_history_capture"


def _change(table) -> Change:
    return Change("capture_history", table, Risk.SAFE,
                  "keep every version (object_history)", {})


def changes_for_new_table(tdef) -> list:
    return [_change(tdef.name)]


def changes_for_existing_table(conn, tdef) -> list:
    cur = conn.cursor(row_factory=tuple_row)
    cur.execute(
        "SELECT 1 FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
        "JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'public' AND c.relname = %s AND t.tgname = %s",
        (tdef.name, TRIGGER))
    return [] if cur.fetchone() else [_change(tdef.name)]
