#!/usr/bin/env bash
# The restore DRILL: dump, restore into a scratch database, and PROVE the copy
# matches — per-table row counts, diffed. A backup you have not restored is a
# hope; this makes the restore a rehearsed, verified, boring procedure instead
# of an incident-day improvisation.
#
#   ./restore_drill.sh <admin-url> <source-db> [dump-file]
#
#   admin-url   connection to the SERVER (any database) — used for createdb/drop
#   source-db   the database to back up and prove restorable
#   dump-file   optional: verify an EXISTING dump instead of taking a fresh one
#               (this is how you prove last night's cron backup, not today's)
#
# Exit 0 means: the dump restores cleanly AND every table's row count matches
# the source. Anything else is a failed drill, and a failed drill today is a
# saved client tomorrow.
set -euo pipefail

ADMIN_URL="${1:?usage: restore_drill.sh <admin-url> <source-db> [dump-file]}"
SOURCE_DB="${2:?usage: restore_drill.sh <admin-url> <source-db> [dump-file]}"
DUMP="${3:-}"

STAMP="$(date +%Y%m%d_%H%M%S)"
SCRATCH="drill_${SOURCE_DB}_${STAMP}"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

url_for() {  # swap the database in the admin URL, keeping everything else
  python3 - "$ADMIN_URL" "$1" <<'PY'
import sys, urllib.parse
parts = urllib.parse.urlsplit(sys.argv[1])
print(urllib.parse.urlunsplit(parts._replace(path="/" + sys.argv[2])))
PY
}

SOURCE_URL="$(url_for "$SOURCE_DB")"

if [ -z "$DUMP" ]; then
  DUMP="$WORK/${SOURCE_DB}.dump"
  echo "→ dumping ${SOURCE_DB}"
  pg_dump --format=custom --no-owner -d "$SOURCE_URL" -f "$DUMP"
fi
echo "→ dump: $DUMP ($(du -h "$DUMP" | cut -f1 | tr -d ' '))"

echo "→ restoring into scratch database ${SCRATCH}"
psql -d "$ADMIN_URL" -q -c "CREATE DATABASE \"${SCRATCH}\""
cleanup() { psql -d "$ADMIN_URL" -q -c "DROP DATABASE IF EXISTS \"${SCRATCH}\"" ; rm -rf "$WORK"; }
trap cleanup EXIT

# --no-owner: the scratch owner is whoever runs the drill. --exit-on-error:
# a partial restore that "mostly worked" must fail the drill, not pass it.
pg_restore --no-owner --exit-on-error -d "$(url_for "$SCRATCH")" "$DUMP"

echo "→ verifying: per-table row counts, source vs restored"
COUNTS_SQL="
SELECT c.relname, c.reltuples::bigint AS estimate,
       (xpath('/row/cnt/text()',
              query_to_xml(format('SELECT count(*) AS cnt FROM %I.%I',
                                  n.nspname, c.relname), false, true, '')
       ))[1]::text::bigint AS rows
  FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
 WHERE n.nspname = 'public' AND c.relkind = 'r'
 ORDER BY c.relname;"

psql -d "$SOURCE_URL"          -At -c "$COUNTS_SQL" | cut -d'|' -f1,3 > "$WORK/source.txt"
psql -d "$(url_for "$SCRATCH")" -At -c "$COUNTS_SQL" | cut -d'|' -f1,3 > "$WORK/restored.txt"

if ! diff "$WORK/source.txt" "$WORK/restored.txt" > "$WORK/diff.txt"; then
  echo "✗ DRILL FAILED — row counts differ:"
  sed 's/^/    /' "$WORK/diff.txt"
  exit 1
fi

TABLES="$(wc -l < "$WORK/source.txt" | tr -d ' ')"
ROWS="$(cut -d'|' -f2 "$WORK/source.txt" | paste -sd+ - | bc)"
echo "✓ DRILL PASSED — ${TABLES} tables, ${ROWS} rows, counts identical"
echo "  (scratch database ${SCRATCH} dropped)"
