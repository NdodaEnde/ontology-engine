# Operations

What an operator needs at 2am, and what has to be true before a client's data
goes in. Written to be followed under pressure, not read for pleasure.

## Configuration

| Variable | Required in production | Meaning |
|---|---|---|
| `DATABASE_URL` | **yes** | This tenant's database, with no credentials in it. One database per client — never shared. |
| `PGUSER` / `PGPASSWORD` | **yes** | The tenant's runtime login `<tenant>_runtime` (created by provisioning), read by libpq. Never the admin login: in production the app refuses to start as a superuser. |
| `OE_RUNTIME_PASSWORD` | **yes** (deploy) | The runtime login's password, at least 24 characters. Provisioning re-sets it on every run, so change it in `.env` and redeploy to rotate. |
| `OE_JWT_SECRET` | **yes** | Token signing key. Unset ⇒ a per-process random secret, so tokens break on restart and across replicas. |
| `OE_PACKS` | **yes** | Comma-separated pack modules. Unset ⇒ gated actions are accepted and then fail at approval time. |
| `OE_SURGISCAN_URL` | no | The SurgiScan Supabase project URL (`https://<ref>.supabase.co`). Set it to let SurgiScan staff sign in with their SurgiScan token; keys are fetched from its JWKS. Unset ⇒ engine logins only. |
| `OE_SURGISCAN_TENANT_ID` | **yes** if the above is set | The SurgiScan `tenant_id` this database serves. A token for any other practice is refused. Link each person with `oe_admin.py link-surgiscan`; their roles are the ones granted here, never SurgiScan's. |
| `OE_INGEST_TOKEN` | no | Lets a source push records to `POST /ingest/<source>` (SurgiScan sends FHIR this way). At least 32 random bytes; the sender holds the same value. Unset ⇒ the route answers 404. |
| `OE_ENV` | set to `production` | Makes the three above fatal at boot rather than advisory. |
| `OE_POOL_MAX` | no (default 10) | Connections per process. See sizing below. |
| `OE_POOL_TIMEOUT` | no (default 5s) | How long a request waits for a connection before a fast 503. |
| `OE_LOGIN_MAX_FAILURES` | no (default 8) | Failed logins per 5-minute window before 429. |
| `OE_LOCK_TIMEOUT_MS` | no (default 3000) | Row-lock timeout in the action engine. |
| `OE_TOKEN_TTL` | no (default 12h) | Bearer token lifetime. |

**With `OE_ENV=production` the app refuses to start if any required variable is
missing.** That is deliberate: a deployment signing tokens with a random
per-process secret appears healthy until a second replica rejects the first
one's tokens. A failed deploy is cheaper than that outage.

## Sizing the pool

```
replicas × OE_POOL_MAX  <  postgres max_connections − headroom
```

Headroom means: migrations, a backup job, and one human with `psql` during an
incident. If the pool is sized to consume every connection, the first thing you
lose in a crisis is your ability to look at the database.

Symptoms of undersizing show up in `GET /health/detail` → `pool.waiting` above
zero. Symptoms of oversizing show up as `FATAL: sorry, too many clients` in the
Postgres log while the app looks fine.

## Deploying

Everything needed is in `deploy/`.

```bash
cd deploy
cp .env.example .env            # fill it in; openssl rand -base64 48 for secrets
./deploy.sh                     # pulls, starts, waits for health
```

Three containers on one machine: Caddy (the only thing exposed, terminates TLS),
the API, and Postgres. **Neither the API nor Postgres is published to the host**,
so a misconfigured host firewall cannot expose them — reaching the database means
being on the machine.

One image serves every tenant; the database and packs are configuration. Never
bake a client into an image — onboarding would need a rebuild, and the wrong
image could reach the wrong hospital.

### Onboarding a client

`deploy.sh` provisions the tenant named in `.env` automatically on every run
(idempotent, so it doubles as the per-tenant upgrade step). To provision a
FURTHER tenant, or to create the first user, run the script **inside the compose
network** — the stack deliberately publishes no Postgres port, so from the host
shell every `localhost:5432` command gets connection-refused by design:

```bash
cd deploy
docker compose run --rm --no-deps -e OE_ENV=development -e OE_RUNTIME_PASSWORD api \
  python scripts/provision_tenant.py \
    --admin-url postgresql://postgres:$POSTGRES_PASSWORD@postgres:5432/postgres \
    --database clinix \
    --pack packs.healthcare \
    --user luzuko --roles pii_cleared,approver
```

Creates the database and its runtime login (`clinix_runtime`, password from
`OE_RUNTIME_PASSWORD`), applies the baseline fixtures, loads the pack, runs the
generator, grants the runtime login DML only, and creates the first user. **Idempotent** — re-running is also the
single-tenant upgrade path. (On a dev machine with its own Postgres, the script
also runs directly from the repo with a reachable `--admin-url`.)

### Backups

`deploy/backup.sh` in cron:

```
0 2 * * * /opt/ontology/deploy/backup.sh >> /var/log/oe-backup.log 2>&1
```

It writes to `deploy/backups/` on the host and prunes after 14 days. **That is
not off-machine storage** — copy it somewhere else, or a lost machine is a lost
client.

**Rotating `OE_JWT_SECRET` signs everyone out.** There is no key-rollover
window yet, so rotate during a quiet period and expect users to log in again.

## Migrations

The schema generator is state-based: it diffs the registry against the database
and emits only the delta. Re-running against an unchanged registry is a no-op.

```bash
# 1. ALWAYS dry-run first, per tenant. Read the plan.
python -c "from ontology_engine.generator import build_plan; ..."
# 2. Destructive changes require an explicit flag — they are never implicit.
#    apply_plan(conn, plan, allow_destructive=True)
```

Across a fleet: **deterministic order, halt on first failure.** Do not continue
past a failed tenant to "get the rest done" — a half-migrated fleet is far
harder to reason about than a fleet stopped at a known tenant.

Take a backup before any migration whose plan contains a `destructive` or
`needs_backfill` change.

## The control plane

One named tool for tenant operations — `scripts/oe_admin.py`. It wraps the
provisioning, fleet-migration, credential and row-scope machinery the test
suite already exercises; state lives in the tenant databases, never in the
tool.

```bash
# migrations: dry-run is the DEFAULT; nothing applies without --apply.
# --apply re-applies the baseline fixtures FIRST (idempotent) and then the
# generator plan: fixtures carry the PLATFORM's schema (auth columns,
# governance views, the view registry), the plan carries the TENANT's —
# a tenant upgraded by plan alone 500s on its first login.
python scripts/oe_admin.py migrate --url $TENANT_DSN
python scripts/oe_admin.py migrate-fleet --targets tenants.txt --apply

# people: authority in one place, consequences stated
python scripts/oe_admin.py show-user     --url $TENANT_DSN --user alice
python scripts/oe_admin.py set-password  --url $TENANT_DSN --user alice
python scripts/oe_admin.py grant-scope   --url $TENANT_DSN --user alice --type encounter --value W1
python scripts/oe_admin.py disable-user  --url $TENANT_DSN --user alice
```

## Metrics and alerting

`GET /metrics` — Prometheus text format, no client library. Per-replica and
in-memory (like the throttle): scrape every replica and sum. Request counts
and latency histograms by ROUTE TEMPLATE (never raw paths — cardinality is the
failure mode), login outcomes, pool gauges, uptime.

Two walls: the endpoint requires `Authorization: Bearer $OE_METRICS_TOKEN`
when set (production warns when unset), and the Caddyfile answers 404 for
`/metrics` from the internet — scrape over the compose network.

Alert on: the process not answering `/health` (up), 5xx rate, request p99,
`oe_db_pool_waiting` sustained above zero, and login failure bursts.

## The pipeline's cron lines

```bash
# run whatever is due, in derived dependency order (masters first)
*/15 * * * *  /opt/ontology/scripts/oe_admin.py sync-due --url $TENANT_DSN
# page when a feed outlives its declared cadence (exit 1 = something is stale)
7 * * * *     /opt/ontology/scripts/oe_admin.py feed-health --url $TENANT_DSN || notify-oncall
```

`sync-due --dry-run` prints what would run and why. `/health/feeds` and the
`oe_feed_*` gauges on `/metrics` carry the same facts for dashboards.

## Live HL7 from a hospital (MLLP)

A hospital's admission system and laboratory send HL7 v2 over MLLP, a TCP
link where every message is acknowledged. Declare the source once (ADT and lab
results share one link):

```python
from packs.healthcare import pack, lab_hl7
pack.install_adt_source(conn, "clinix_his", {})
lab_hl7.install_lab_feed(conn, "clinix_his")
```

then run the listener, a separate process from the API, with the same image:

```bash
cd deploy
OE_MLLP_ALLOW=10.20.0.15,10.20.0.16 docker compose --profile hl7 up -d mllp
```

| Ack | Meaning | Sender does |
|---|---|---|
| `AA` | Processed. Records the mapping refused are in the reject ledger, and MSA-3 says how many | Sends the next |
| `AE` | Processing failed (database down) | Retries |
| `AR` | Not an HL7 message | Alerts its operator |

MLLP has no authentication of its own: run it on the hospital network or a
VPN, and always set `OE_MLLP_ALLOW` to the sending systems' addresses.

## Backup and restore

Per-tenant, because tenancy is per-database.

All through `docker compose exec`, because Postgres is not reachable from the
host — that is the point of the topology, and it means the restore drill must
be rehearsed with THESE commands, not the bare-metal ones:

```bash
cd deploy
# Backup — custom format so restore can be selective. (backup.sh does this
# nightly; this is the manual form.)
docker compose exec postgres pg_dump -U postgres --format=custom \
    -d "$OE_TENANT_DB" -f /backups/manual-$(date +%F).dump

# Restore into a NEW database, never over a live one.
docker compose exec postgres createdb -U postgres tenant_restore
docker compose exec postgres pg_restore -U postgres --dbname=tenant_restore \
    --no-owner /backups/manual-2026-08-06.dump
```

**A backup you have not restored is not a backup.** Restore one into a scratch
database on a schedule and run `scripts/verify.sh` against it. The first restore
you attempt should never be during an incident.

Retention is a POPIA question as much as an operational one: backups contain
patient data and are subject to the same retention policy as the live database.
A subject-access or deletion request that ignores backups is not complete.

## The restore drill

`deploy/restore_drill.sh <admin-url> <db> [dump-file]` — dump (or take an
existing dump: that is how you prove last night's cron file), restore into a
scratch database with `--exit-on-error`, diff per-table row counts against the
source, drop the scratch. Exit 0 means the backup is real. Run it on a
schedule, not during an incident. Rehearsed 2026-08-18 against a provisioned
tenant: 22 tables, counts identical.

Note it refuses Supabase's own `postgres` database (realtime internals do not
restore cleanly) — drill TENANT databases, which is what you would restore.

## Incident triage

Every response carries `X-Request-Id`, and every log line carries the same id
plus the acting user. Ask the reporter for the id.

```bash
# What happened to one request
grep '"request_id": "abc123def456"' /var/log/oe.log

# What a user did — the audit trail is the authority, not the app log
GET /audit?actor=dr.pillay
```

| Symptom | Look at |
|---|---|
| Slow responses | `/health/detail` → `pool.waiting`, `pool.available` |
| `503` from an action | Row-lock contention; the same call is safe to retry |
| `409` from an approval | Someone else decided, or state changed — re-read, do not retry blindly |
| `500` on a gated action | `OE_PACKS` is probably not set; check `/health/detail` → `functions` |
| Everyone logged out | `OE_JWT_SECRET` changed or is unset (check `warnings`) |
| `429` on login | Throttle; per-process, so it resets on restart |

**Logs never contain passwords, tokens, or PII.** Query parameters are logged as
names only — `?sa_id=…` records `sa_id`, never the value. If you find yourself
wanting the value to debug something, use the audit trail, which is access-
controlled, rather than adding it to a log.

## What is still missing

Honest list; none of it is hidden behind a "TODO" in code.

- **No password reset or rotation flow**, and no password-strength rule.
- **No refresh tokens** — a 12h token expires and the user logs in again.
- **Backups are automated only once the cron entry is installed** — deploy/backup.sh
  exists but nothing installs its crontab line for you, and it writes to the SAME
  machine; off-machine copy is still manual.
- **No TLS termination in the container.** Run it behind a proxy that does TLS;
  bearer tokens over plaintext are bearer tokens given away.
