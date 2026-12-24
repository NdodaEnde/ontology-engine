# Ontology Engine — Project Rules

> One-line description: A horizontal, registry-plus-generated-tables ontology
> engine (Progno Labs) — core is pure mechanism, vertical packs are pure
> declaration. This repo currently holds the action engine (write side) module.

## Workflow: task → verify → next (NON-NEGOTIABLE)

After every code change or new feature, **before moving to the next task**:

1. **Run it.** Use the actual flow — invoke an action through the engine, not
   just a unit of the part that changed. The fast path is `scripts/verify.sh`,
   which runs the whole spine.
2. **State what works**, concretely ("pytest: 13 passed", "reconcile wrote 2
   audit rows sharing one invocation_id").
3. **Surface what doesn't** — failed invariant, leaked audit row, deadlock,
   non-idempotent migration.
4. **Fix, then advance.** Only mark a task done once `scripts/verify.sh` is green.

A **Stop hook enforces this**: it runs `scripts/verify.sh` when I try to end a
turn and blocks "done" until it passes. So "done" means *verified*, not *claimed*.

The static layer always runs; runtime + tests need local Postgres and WARN+skip
if the DB is down (so the gate never traps you when `supabase start` isn't up).

## Stack

- Language / framework: Python 3.13, psycopg 3, jsonschema, pytest; Postgres via
  Supabase local (Docker). FastAPI is the eventual API surface (not yet built).
- Run it with: `supabase start` then `export DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:54322/postgres && ./.venv/bin/pytest`
- Verify it with: `bash scripts/verify.sh` (see VERIFY.md for what each layer checks)

## Conventions

- **Core is pure mechanism.** `ontology_engine/` must never import or reference a
  domain (NAPPI, healthcare, PO/delivery). Domain logic lives in `packs/` and is
  referenced by name through the registry. If domain logic leaks into core, the
  design is broken.
- **The action engine carries the weight.** Audit row is written in the SAME
  transaction as the mutation. `FOR UPDATE` for check-then-mutate atomicity; no
  slow/external I/O under a lock (that belongs in the propose step).
- **Tenancy is database-per-client** — no `client_id` column anywhere.
- Match the existing code's style: typed dataclasses, focused modules, comments
  that explain *why* (the invariant), not *what*.

## Before you decide how something should work

Read only what the task needs:
- `docs/PRODUCT.md`: what belongs in core and what belongs in a pack
- `docs/DESIGN.md`: before changing the console
- `docs/SECURITY.md`: the threat model, before touching access, audit, ingest or AI

This repository is public. Never add client names, commercial terms or personal data.

## A second pair of eyes

`verify.sh` catches crashes; it does not catch blind spots. For anything beyond a small fix, after the gate is green, have a fresh agent with no shared history review the diff (`/code-review medium`). Fix what it finds, run the gate again, and stop: one review round, not a loop.

## Loops

- `verify` skill — the gate, then the live server as different users.
- `/verify-e2e` — run the spine, report what works/breaks, fix red.
- `/babysit` — shepherd the current PR (CI + review comments).
- `/ship` — verify, then commit & push (gated).
- `/loop` — bare loop runs `.claude/loop.md` (tend to health → PR → cleanup).
