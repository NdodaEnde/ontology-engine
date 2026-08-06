# Architecture — and the path from a laptop to a client's data

Two different questions get confused with each other, so this document separates
them:

- **Is the product ready?** Yes. 187 tests, governance enforced by the database,
  a container image, an operations runbook.
- **Is the operation ready?** No. It runs on one laptop. Nothing is hosted,
  nothing is backed up, nothing runs the tests but a human, and no contract
  exists to receive a client's data under.

The gap between those is roughly **a week of work and a few hundred rand a
month** — and most of it is not code.

---

## 1. The shape of the thing

The platform sits *above* the client's systems. It reads from them and never
writes back. Nothing they run gets replaced.

```mermaid
flowchart TB
  subgraph estate["CLIENT ESTATE — unchanged, we only read"]
    PAS["Patient admin / EHR"]
    LAB["Lab, pharmacy, theatre"]
    FIN["Finance"]
  end

  subgraph platform["THE PLATFORM"]
    ING["**Ingest**<br/>adapters: file drop, HL7 v2<br/>natural-key upsert, provenance, rejects"]
    REG["**Registry**<br/>the ontology as data:<br/>object types, properties, links, actions"]
    GEN["**Schema generator**<br/>registry → real tables<br/>+ row-level security + column masking"]
    ACT["**Action engine**<br/>validate → lock → mutate → audit,<br/>in ONE transaction"]
    GOV["**Governance**<br/>proposals, approvals,<br/>append-only audit"]
    API["**Runtime API + console**<br/>role-scoped reads, gated writes"]
    LLM["**LLM bridge**<br/>same gate, same audit"]
  end

  PAS --> ING
  LAB --> ING
  FIN --> ING
  ING --> GEN
  REG --> GEN
  GEN --> ACT
  ACT --> GOV
  GEN --> API
  ACT --> API
  API --> LLM
```

**The one idea worth holding onto:** the registry describes the client's world as
data, and the generator turns that description into real tables with security
already attached. Nothing about a hospital is written into the engine — the
engine is the same everywhere, and a *pack* declares what a hospital is.

That is why the second client costs less than the first.

---

## 2. What actually runs

One process serves one client. Tenancy is **database-per-client** — physical
separation, no `client_id` column anywhere, so cross-client access is not a
missing `WHERE` clause away. It is a different database.

```mermaid
flowchart LR
  U["Analyst / clinician<br/>browser"] -->|HTTPS| P["Reverse proxy<br/>TLS termination"]
  P --> A["API container<br/>uvicorn + FastAPI<br/>pool: 10 connections"]
  A -->|"pooled, role-scoped"| DB[("Postgres<br/>client database")]
  F["Nightly extract<br/>file drop / HL7"] --> J["Ingest job<br/>same image"]
  J --> DB
  A --> L["Structured JSON logs<br/>request id, actor, no PII"]
```

Reads run as a Postgres *role* — the database decides what the caller sees, so
the API cannot over-share because it never receives the masked values. Writes run
through the action engine, which enforces the approval gate and writes the audit
row in the same transaction as the change.

---

## 3. Lab → world, in stages

Do not build stage 3 while you are in stage 0. Each stage is triggered by
something real.

| Stage | Trigger | What exists | Rough cost |
|---|---|---|---|
| **0 — Lab** *(today)* | — | Laptop, Docker, local Postgres | **R0** |
| **1 — Showable** | CIO wants to click something | One small VM in SA, TLS, synthetic data only, CI running | ~R400–800/mo |
| **2 — Pilot** | Contract signed | Their database, backups, monitoring, restore tested | ~R1 500–3 000/mo |
| **3 — Multi-client** | Client 2 signs | Same server, more databases; replicas when load demands | grows per client |

You are in stage 0 and should stay there until the CIO meeting produces a
commitment. **Stage 1 is the only one worth pre-buying**, because "can I see it?"
is a question you want to answer with a link rather than a calendar invite.

### What stage 1 actually is

One virtual machine in a South African region — Cape Town (`af-south-1`),
Johannesburg (Azure South Africa North, Vultr, Fly) — running three containers:

```
docker compose:
  caddy      TLS + reverse proxy, automatic certificates
  api        the ontology-engine image
  postgres   one server, one database per client
```

That is genuinely enough for the first two or three clients. A single Postgres
server hosting several client databases is the *correct* expression of
database-per-client, not a compromise — and it is far cheaper than one managed
instance per tenant.

**Verify current pricing and region availability yourself; these move.**

### When to stop doing it this way

Split off managed Postgres when **any** of these becomes true: you cannot afford
the restore window, a client contractually requires a defined RPO/RTO, or you
pass roughly five clients on one machine. Not before — managed database pricing
is where small platforms quietly lose their margin.

---

## 4. Go-live checklist

The honest list of what stands between today and a client's data.

### Infrastructure
- [ ] Cloud account, South African region
- [ ] VM, Docker, Compose
- [ ] Domain + DNS
- [ ] TLS via Caddy or a load balancer — **bearer tokens over plaintext are
      bearer tokens given away**
- [ ] `OE_JWT_SECRET` generated and stored somewhere that is not a shell history
- [ ] Postgres tuned: `max_connections` above `replicas × OE_POOL_MAX` with
      headroom for migrations, backups, and one human with `psql`
- [ ] Nightly `pg_dump`, off-machine
- [ ] **A restore actually performed** — a backup you have not restored is not a
      backup
- [ ] Uptime check hitting `/health`

### Engineering
- [ ] **CI running `scripts/verify.sh` on every push.** This is the single
      biggest lab→product gap: today the suite runs only when you remember. It
      is free, and it is what makes the repo a product rather than a notebook.
- [ ] Image built and tagged by commit, pushed to a registry
- [ ] A one-command deploy, so a fix at 22:00 is boring
- [ ] Log retention somewhere you can grep

### Commercial and legal
- [ ] **Operator agreement (POPIA s21)** — required before any personal
      information moves. Must carry the audit-retention position from `POPIA.md`.
- [ ] The entity that signs, invoices, and carries the liability
- [ ] Professional indemnity / cyber cover — hospitals ask
- [ ] Pricing you can defend line by line
- [ ] An exit clause: their data in standard `pg_dump` format, on request

None of the engineering items take more than a day. The legal ones take weeks,
which is why they start now and not when the contract arrives.

---

## 5. Scaling, when someone asks

**Client 2 through 5.** A new database on the same server, the same image with a
different `DATABASE_URL`. The pack is already built, so onboarding is
configuration: declare the source, map the fields, generate, ingest.

**Upgrading everyone.** The schema generator is state-based — it diffs the
registry against each database and emits only the delta. Across a fleet it runs
in deterministic order and **halts on the first failure**, because a
half-migrated fleet is far harder to reason about than one stopped at a known
tenant.

**Isolation under audit.** Nothing in the query path takes a tenant parameter.
There is no code path that could return client A's row to client B, because the
connection points at one database and that database contains one client.

---

## 6. What we deliberately do not have

State these before someone finds them.

- **No high availability.** One VM. An outage is minutes-to-hours, not seconds.
  Acceptable for an analytics platform; not for anything a clinician needs at 3am
  — and we are not that.
- **No metrics endpoint.** `/health/detail` is the only telemetry.
- **No edge rate limiting.** The login throttle is per-process.
- **No password reset, no refresh tokens.**
- **No automated retention enforcement.** Retention is policy; nothing expires
  on its own.
- **No second engineer.** The honest mitigation is standard technology, a
  documented runbook, no proprietary formats, and source escrow if a client asks.

---

## 7. The exit answer

Worth rehearsing, because every CIO buying from a young company asks it.

> Your data lives in a standard PostgreSQL database. Nothing is in a proprietary
> format — the ontology is rows in four metadata tables, and your records are
> ordinary tables you could query with any SQL client. You can take a full dump
> at any time, and if we disappear tomorrow you keep everything, readable, with
> the audit trail intact.

That is true today. It is worth more than any assurance about our longevity.
