#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────────────────────
# verify-gate.sh — Stop hook. Runs whenever Claude tries to END a turn.
#
# It runs scripts/verify.sh. If verification FAILS, it blocks the stop and feeds
# the failure log back into the conversation, so Claude must fix it and try
# again. This is what makes "done" non-bypassable.
#
# Wired in .claude/settings.json under hooks.Stop. Receives the Stop event as
# JSON on stdin; `stop_hook_active` guards against infinite loops.
# ─────────────────────────────────────────────────────────────────────────────
input="$(cat)"

# Infinite-loop guard: if we're already inside a Stop-hook-triggered turn, let
# it stop. (Without this, a permanently-failing verify would loop forever.)
active="$(printf '%s' "$input" | (jq -r '.stop_hook_active // false' 2>/dev/null || echo false))"
if [ "$active" = "true" ]; then exit 0; fi

cwd="$(printf '%s' "$input" | (jq -r '.cwd // "."' 2>/dev/null || echo .))"
cd "$cwd" 2>/dev/null || true

# No verify script? Don't gate — fail open so the framework never traps a repo
# that hasn't wired verification yet.
if [ ! -f scripts/verify.sh ]; then exit 0; fi

log="$(bash scripts/verify.sh 2>&1)"
rc=$?

if [ "$rc" -ne 0 ]; then
  # Block the stop. Exit 2 = block; stderr is fed back to Claude.
  {
    echo "🚦 Verification gate FAILED — not done yet. Fix the failures below, then finish."
    echo
    echo "$log"
  } >&2
  exit 2
fi

# Passed — allow the stop.
exit 0
