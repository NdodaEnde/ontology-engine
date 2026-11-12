# Ontology Engine

A horizontal, registry-plus-generated-tables ontology engine. **Core is pure
mechanism; vertical packs are pure declaration.** The same engine already runs a
hospital, a water utility and a pharmacy supply chain — only the pack changes.

Ingest is file- and message-shaped today (`flat_file`, `hl7v2`), with three
update modes: `replace` (full exports), `merge` (event streams), and `append`
(telemetry — each reading a new fact, idempotent on re-run). Continuous sensor
sources still need their transports (MQTT/OPC-UA); see
`docs/design/platform-roadmap-v1.md` §3g.

The claim it has to earn is that data is *governed*: every read is scoped by the
database, every write passes an approval gate, and everything that happened is
recorded in the same transaction that made it happen.

## The six modules

| Module | What it does | Where |
|---|---|---|
| **Registry** | The ontology as data: object types, properties, links, actions | `db/fixtures.sql` |
| **Schema generator** | Registry → real tables, declaratively and risk-gated, with RLS and PII masking | `ontology_engine/generator/` |
| **Object runtime** | Registry-driven read API; role-scoped through RLS | `ontology_engine/runtime/` |
| **Action engine** | The write side: `FOR UPDATE`, approval gate, exactly-once, append-only audit | `ontology_engine/engine.py` |
| **Ingest** | Reads the client's existing systems; flat-file and HL7 v2 adapters | `ontology_engine/ingest/` |
| **LLM bridge** | Actions-as-tools and scoped retrieval, through the *same* gate and audit as a human | `ontology_engine/llm_bridge.py` |

Governance is woven through all of them rather than bolted on: authentication
(`auth.py`), the proposal store, and the audit log.

## The invariants, and the tests that prove them

The tests, not the prose, are the proof. All are adversarial — they try to break
the guarantee, not demonstrate the happy path.

| Invariant | Test |
|---|---|
| Mutation + audit row commit together or roll back together | `test_transaction_atomicity.py` |
| Exactly-once execution under concurrent approval | `test_exactly_once.py` |
| Params re-validated against current state at approval time | `test_revalidation.py` |
| proposer ≠ approver, and the approver holds the required role | `test_separation_of_duties.py` |
| Audit log is append-only, enforced by the database | `test_append_only_audit.py` |
| Deterministic lock ordering, clean `lock_timeout` | `test_lock_ordering_and_timeout.py` |
| PII masking holds at the HTTP layer | `test_runtime.py` |
| A gated action reached over HTTP mutates **nothing** | `test_write_api.py` |
| A caller cannot claim identity or clearance; revocation is immediate | `test_auth.py` |
| Re-running an ingest feed converges, it does not duplicate | `test_ingest.py` |
| A new ingest adapter needs no pipeline change | `test_ingest_hl7v2.py` |
| Masking holds on the audit and approval paths, not just the object path | `test_privacy.py` |
| Governance redaction is enforced by the database — it survives a Python layer that forgot | `test_db_redaction.py` |
| Row scoping fails closed — no actor, no grant, or a bad declaration all yield nothing | `test_row_scope.py` |
| Two schedulers, one theatre slot: exactly one booking, a refusal that names the conflict | `test_theatre.py` |

## Two rules that shape everything

**Core never names a domain.** `ontology_engine/` must not import or reference
NAPPI, healthcare, or any vertical. Domain logic lives in `packs/` and is
referenced *by name* through the registry. If domain logic leaks into core, the
horizontal thesis is broken.

**Tenancy is database-per-client.** There is no `client_id` column anywhere;
isolation is physical. RLS therefore only ever expresses intra-client role and
PII concerns.

## Run it

```bash
supabase start                     # local Postgres on 127.0.0.1:54322 (needs Docker)
python3 -m venv .venv && ./.venv/bin/pip install -r requirements.txt

export DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:54322/postgres
./.venv/bin/pytest                 # or: bash scripts/verify.sh
```

Serve the API and console:

```bash
export OE_JWT_SECRET=$(python3 -c "import secrets;print(secrets.token_urlsafe(48))")
export OE_PACKS=packs.healthcare.functions
./.venv/bin/python -m uvicorn ontology_engine.runtime.app:app --port 8077
# console at http://127.0.0.1:8077/console
```

A one-command demo stage (six ADT admissions, a ward transfer, gated
prescriptions) is `scripts/demo_seed.py`; the practice walkthrough is
[`DEMO.md`](DEMO.md).

The intelligence-layer demo (the Operational twin and Patient insights) has
its own stage in its own database: `scripts/intelligence_demo_seed.py` builds
seven months of ward history ending today and one synthetic patient's chart,
chest X-ray and flags, and prints how to serve it. Re-run it before each
demo; its dates are relative to today.

| Variable | Meaning |
|---|---|
| `DATABASE_URL` | This tenant's database |
| `OE_PACKS` | Comma-separated pack modules to import. **Without it, gated actions accept proposals and then fail at approval time** — the implementations register by import side-effect. |
| `OE_JWT_SECRET` | Token signing key. If unset, a random per-process secret is generated: tokens then break on restart and across replicas, which is deliberate — there is no hardcoded default to leak. |
| `OE_LOCK_TIMEOUT_MS` | Row-lock timeout (default 3000) |
| `OE_ENV` | Set to `production` to make the three above **fatal at boot** rather than warnings |
| `OE_POOL_MAX` | Connections per process (default 10). `replicas × this` must stay under Postgres' `max_connections` |

Deployment, pool sizing, migrations, backup/restore and incident triage are in
[`OPERATIONS.md`](OPERATIONS.md); the data-protection position for a client's
Information Officer is in [`POPIA.md`](POPIA.md). A `Dockerfile` is included; one image serves
every tenant, with the database and packs supplied as configuration.

## Verifying

`bash scripts/verify.sh` is the gate: static checks always run; the runtime and
test layers warn and skip if Postgres is down, so the hook never traps you when
Docker isn't up. See `VERIFY.md`.

**Running the app is not optional.** A green suite has already missed a bug that
one `curl` against a live server caught — the tests imported packs directly, so
they never noticed the server had no way to load one.

## Why local Postgres and not SQLite

SQLite has no `SELECT … FOR UPDATE`, no RLS, and no `lock_timeout` — it cannot
host the proof. Postgres runs locally for free; moving to a hosted instance is a
connection-string change, not a port.

## Status

See `OUTSTANDING.md` for what is built, what is next, and what is blocked on
licensing (the NAPPI catalogue) or clinical sign-off (the ICD-10 MIT encoding).
