# Outstanding items

Things deliberately deferred. Each notes *why* it's deferred and *what unblocks it*,
so picking the work back up doesn't require re-deriving the context.

## Healthcare pack — gated on external/commercial events

### 1. NAPPI catalogue (the licensed drug data)
- **Status:** the resolver *mechanism* is built and tested (`packs/healthcare/validators/nappi.py`),
  running against a tiny OTC sample (`packs/healthcare/data/nappi_sample.csv`).
- **Outstanding:** the full NAPPI catalogue is a **proprietary, licensed dataset**. We do
  **not** have a license yet — and the plan is to acquire it only **when there's a paying
  client** (matches the guiding constraint: no spend ahead of a client who pays for it).
- **What unblocks it:** a signed NAPPI license. The license terms also decide an architecture
  point — whether the catalogue may be **cached per-client in each tenant DB** (preferred,
  fast) or must be hit via a **per-client NAPPI API**.
- **How to resume:** load the licensed CSV via `NappiReference.from_csv(<licensed file>)`;
  no code change needed for the cached-table path. If it must be API-based, add an adapter
  behind `resolve_nappi`.

### 2. SA ICD-10 MIT edit table (the authoritative rules)
- **Status:** the MIT edit *engine* is built and tested (`packs/healthcare/validators/icd10.py`),
  running against an illustrative sample (`packs/healthcare/data/icd10_mit_sample.csv`).
  The file is marked **DRAFT — needs clinical sign-off**.
- **Outstanding:** load the **official NDoH 2021 Master Industry Table** and have a clinical
  coder sign off on the encoding before any production use.
- **Source:** https://www.health.gov.za/icd-10-master-industry-table/ (2021 Excel + the
  "Excel File Lay-out" PDF).
- **How to resume:** map the official column headers into `icd10.COLUMN_MAP`, then
  `MITTable.from_csv(<official file>, column_map=...)`. Engine logic shouldn't need changes;
  only the data + the column mapping + sign-off.

## Engine — smaller deferred slices (no external dependency)
- Write-through REST endpoints (POST actions via the action engine) — runtime is read-only today.
- A real LLM run against the Anthropic API (bridge is proven offline with a stub; needs `ANTHROPIC_API_KEY`).
- Action-level authorization by role (who may even *propose* an action), beyond the approval gate.
- Finer RLS row-level scoping (per-actor row filters; today RLS is intra-client + PII column masking).
- Real auth replacing the runtime's `X-Role` header stand-in.
- React app kit (the last spec module; not started).
- Hosted Supabase deploy (currently local Postgres via `supabase start`; upgrade is a connection-string + deploy, not a port).
