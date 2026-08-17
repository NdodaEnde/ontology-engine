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
    ok "pytest: $(grep -Eo '[0-9]+ passed' /tmp/oe_pytest.out | tail -1)"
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
