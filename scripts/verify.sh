#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────────────────────
# verify.sh — END-TO-END self-verification spine for the Ontology Engine.
#
# Answers one question: "Is the work correct right now?" → exit 0 / exit 1.
# Three layers, cheapest first.
#
# Design choice for THIS project: the static layer needs no database and ALWAYS
# runs. The runtime + test layers need local Postgres; if the DB is unreachable
# they WARN and SKIP (not fail), so the Stop-hook gate never traps you just
# because `supabase start` isn't up. Full enforcement happens when the DB is up.
# ─────────────────────────────────────────────────────────────────────────────
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
ROOT="$(pwd)"

# ── One run at a time ────────────────────────────────────────────────────────
# Layers 2 and 3 share ONE database (conftest.py lays the schema session-scoped
# and truncates between tests). Two concurrent runs therefore tear down each
# other's fixtures and BOTH report failures that have nothing to do with the
# code — which is how a real green suite reported "20 failed, 62 errors" on
# 2026-08-18, when a backgrounded run and the Stop-hook's own run overlapped.
#
# A gate that cries wolf is a gate you learn to ignore, so refuse rather than
# race. Exit 0: a second run is redundant, not a failure — the first one is
# already answering the same question.
#
# No flock() on macOS by default, so use an atomic mkdir: it either creates the
# directory or it does not, with no window between the check and the create.
LOCKDIR="${TMPDIR:-/tmp}/oe-verify.lock"
if mkdir "$LOCKDIR" 2>/dev/null; then
  echo "$$" > "$LOCKDIR/pid"
  trap 'rm -rf "$LOCKDIR"' EXIT INT TERM
else
  HOLDER="$(cat "$LOCKDIR/pid" 2>/dev/null || echo '?')"
  # A crash can leave the directory behind; a lock nobody holds is not a lock.
  if [ "$HOLDER" = "?" ] || ! kill -0 "$HOLDER" 2>/dev/null; then
    echo "  ⚠️  clearing stale verify lock (pid $HOLDER is gone)"
    rm -rf "$LOCKDIR"
    mkdir "$LOCKDIR" 2>/dev/null && echo "$$" > "$LOCKDIR/pid"
    trap 'rm -rf "$LOCKDIR"' EXIT INT TERM
  else
    echo
    echo "── verify already running (pid $HOLDER) ──"
    echo "  ⏭️  skipping this run — the one in flight answers the same question."
    echo "     Concurrent runs share one database and would fail each other."
    exit 0
  fi
fi

: "${DATABASE_URL:=postgresql://postgres:postgres@127.0.0.1:54322/postgres}"
export DATABASE_URL

# Prefer the project venv if present, else system python3.
if [ -x "$ROOT/.venv/bin/python" ]; then PY="$ROOT/.venv/bin/python"; else PY="python3"; fi

PASS=0; FAIL=0; WARN=0
ok()   { echo "  ✅ $1"; PASS=$((PASS+1)); }
bad()  { echo "  ❌ $1"; FAIL=$((FAIL+1)); }
warn() { echo "  ⚠️  $1"; WARN=$((WARN+1)); }
hdr()  { echo; echo "── $1 ──"; }

# ── Layer 1 · STATIC (no DB needed — always runs) ────────────────────────────
hdr "Layer 1 · Static"
PYFILES="$(find ontology_engine packs tests -name '*.py' 2>/dev/null)"
if [ -z "$PYFILES" ]; then
  warn "no python files found to compile"
elif echo "$PYFILES" | xargs "$PY" -m py_compile 2>/tmp/oe_pycompile.err; then
  ok "py_compile: all modules parse ($(echo "$PYFILES" | wc -l | tr -d ' ') files)"
else
  bad "py_compile failed:"; sed 's/^/      /' /tmp/oe_pycompile.err
fi

# ── Layer 2 · RUNTIME / E2E (needs DB — warn+skip if down) ───────────────────
hdr "Layer 2 · Runtime / E2E"
DB_UP=0
if "$PY" - <<'PY' 2>/dev/null
import os, psycopg
psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=3).close()
PY
then
  DB_UP=1
  ok "postgres reachable at $DATABASE_URL"
  # The real runtime check: the baseline fixtures + pack migrations apply
  # cleanly AND are idempotent (apply twice → still succeeds). Idempotency is a
  # load-bearing property for the eventual fleet migration generator.
  if psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -q \
        -f db/fixtures.sql -f packs/demo/objects.sql -f packs/demo/seed.sql >/tmp/oe_apply.err 2>&1 \
   && psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -q \
        -f db/fixtures.sql -f packs/demo/objects.sql -f packs/demo/seed.sql >>/tmp/oe_apply.err 2>&1
  then
    ok "fixtures + pack apply idempotently (ran twice, both clean)"
  else
    bad "fixtures/pack apply failed:"; sed 's/^/      /' /tmp/oe_apply.err
  fi
else
  warn "postgres unreachable — skipping runtime + tests (run: supabase start)"
fi

# ── Layer 3 · TESTS (needs DB) ───────────────────────────────────────────────
hdr "Layer 3 · Tests"
if [ "$DB_UP" -eq 1 ]; then
  if "$PY" -m pytest -q >/tmp/oe_pytest.out 2>&1; then
    COUNT="$(grep -Eo '[0-9]+ passed' /tmp/oe_pytest.out | tail -1 | grep -Eo '[0-9]+')"
    # A GREEN RUN THAT RAN ALMOST NOTHING IS NOT A GREEN RUN. Exit code alone
    # cannot tell "everything passed" from "hardly anything ran and what did,
    # passed" — and on 2026-08-18 a concurrency-corrupted run reported exit 0
    # over 62 of 346 tests, which read as OK. The floor is deliberately well
    # below the real count so deleting a test never trips it, while an
    # order-of-magnitude truncation always does.
    MIN_TESTS=300
    if [ -z "$COUNT" ]; then
      bad "pytest exited 0 but no pass count could be read — refusing to call that green"
    elif [ "$COUNT" -lt "$MIN_TESTS" ]; then
      bad "pytest passed $COUNT tests, expected at least $MIN_TESTS — the suite was truncated, not green"
    else
      ok "pytest: $COUNT passed"
    fi
  else
    bad "pytest failed:"; tail -25 /tmp/oe_pytest.out | sed 's/^/      /'
  fi
else
  # Pure-logic modules hold no connection, so a DB outage is no reason to leave
  # them ungated — an offline analytic must not ride into the gate untested just
  # because supabase is off.
  if "$PY" -m pytest -q -m nodb >/tmp/oe_pytest_nodb.out 2>&1; then
    ok "pytest (nodb only): $(grep -Eo '[0-9]+ passed' /tmp/oe_pytest_nodb.out | tail -1)"
    warn "DB-backed tests skipped (DB down)"
  else
    bad "nodb tests failed:"; tail -25 /tmp/oe_pytest_nodb.out | sed 's/^/      /'
  fi
fi

# ── Summary ──────────────────────────────────────────────────────────────────
hdr "Summary"
echo "  PASS=$PASS  WARN=$WARN  FAIL=$FAIL"
if [ "$FAIL" -eq 0 ]; then echo "  → VERIFY OK"; exit 0; else echo "  → VERIFY FAILED"; exit 1; fi
