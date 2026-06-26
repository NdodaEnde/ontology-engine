# Verification Contract — Ontology Engine

This file defines what **"done" means** for this project. It is the human-readable
companion to `scripts/verify.sh` (the machine-checkable version). If you change
what "correct" means, change both.

## The gate

`scripts/verify.sh` exits `0` when the project is in a correct state, `1` when
it isn't. A Stop hook (`.claude/hooks/verify-gate.sh`, wired in
`.claude/settings.json`) runs it whenever Claude tries to finish a turn and
**blocks completion on a non-zero exit**, feeding the failure back so it gets
fixed before "done".

## The three layers

| Layer | Question it answers | This project's check |
|-------|--------------------|----------------------|
| 1 · Static | Does it parse? | `py_compile` over `ontology_engine/`, `packs/`, `tests/` — no DB needed, always runs |
| 2 · Runtime / E2E | Does it actually *work*? | Postgres reachable, then `db/fixtures.sql` + pack migrations apply **idempotently** (run twice, both clean) |
| 3 · Tests | Do the invariants hold? | `pytest` — the six adversarial action-engine invariants |

WARN ≠ FAIL: a layer can warn (e.g. "Postgres unreachable — skipping runtime +
tests") without failing the gate. Only a hard ❌ makes verify.sh exit 1. This is
deliberate: the gate enforces everything it can always check (static), and
enforces the DB-backed layers only when `supabase start` is up — so it never
traps you for not having booted the stack.

## What this project CANNOT self-verify

Things the human must confirm (Claude flags these, never claims them):

- **NAPPI / ICD-10 / POPIA domain correctness** — the moat's rules and licensing
  are sourced/contracted externally; the engine can't assert their truth.
- **Production RLS posture under real client roles** — the local fixtures model
  roles minimally; real per-client RLS behaviour needs review on deploy.
- **Migration safety across a real fleet** — idempotency is checked here, but
  destructive-change classification and fleet rollout are not yet built.

## Enabling / disabling the gate

- **On (default):** the `hooks.Stop` block in `.claude/settings.json` is present.
- **Off:** delete that block (leave the `permissions` block intact). Loops and
  `/verify-e2e` still work — you just lose non-bypassable "done" enforcement.

## Adding a check

Edit the matching layer in `scripts/verify.sh`. Keep them cheap-first (static
before runtime before tests) so the common failure is caught in milliseconds.
