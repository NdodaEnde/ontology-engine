# Ontology Engine — Action Engine reference implementation

This is the **first** module of the Ontology Engine, built first because it has
the highest blast radius: everything writes through it. It is runnable reference
code plus an **adversarial test suite** — the tests, not the prose, are the
proof that the transaction/concurrency invariants hold.

## What this proves

| # | Invariant | Test file |
|---|-----------|-----------|
| 1 | Mutation + audit row commit together or roll back together | `test_transaction_atomicity.py` |
| 2 | Exactly-once execution under concurrent approval (no double-run) | `test_exactly_once.py` |
| 3 | Params re-validated against current state at approval time | `test_revalidation.py` |
| 4 | proposer ≠ approver, and approver must hold the required role | `test_separation_of_duties.py` |
| 5 | Audit log is append-only, enforced at the DB level | `test_append_only_audit.py` |
| 6 | Deterministic lock ordering (no deadlock) + clean `lock_timeout` | `test_lock_ordering_and_timeout.py` |

## Layout

```
db/fixtures.sql        baseline / per-tenant version anchor: registry tables,
                       audit_log, proposal store, append-only trigger, roles
ontology_engine/       core (pure mechanism): engine, proposals, registry, ...
packs/demo/            a tiny demo pack (stub object tables + domain functions)
tests/                 the adversarial suite
```

`db/fixtures.sql` is the identical SQL that the schema generator will later lay
down in *every* tenant database before it reads a pack. The demo pack's
`objects.sql` stands in for generator output so the engine has real tables to
lock and mutate.

## Run it

```bash
# 1. Local Postgres (free, full fidelity — needs Docker running)
supabase init       # once, if supabase/ doesn't exist
supabase start      # boots Postgres on 127.0.0.1:54322

# 2. Python deps
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# 3. Run the proof
export DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:54322/postgres
pytest
```

`DATABASE_URL` defaults to the Supabase-local connection string, so the export
is optional if you used `supabase start`.

## Why local Postgres and not SQLite

SQLite has no `SELECT … FOR UPDATE` (it serializes all writers), no RLS, and no
`lock_timeout` — so it cannot host the proof for this module. The deferred cost
is *hosted* Supabase; Postgres itself runs locally for free. Moving to hosted
later is a connection-string change, not a port.
