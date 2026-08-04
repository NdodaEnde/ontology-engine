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

## Road to production (priority order, set 2026-08-04)

Target: horizontal platform + healthcare pack production-ready, ahead of hospital-group
and GP-network pilots. Deployment decision: **hosted by us in af-south-1**.

### Done
- ~~Write-through REST endpoints (POST actions via the action engine)~~ — **built**.
  `POST /actions/{api_name}`, proposal inbox, approve/reject, audit trail, `/health`.
- ~~Action-level authorization by role (who may even *propose*)~~ — **built**.
  `action_type.proposer_role`, enforced in core on BOTH initiation paths (propose +
  direct execute), so no HTTP or LLM caller can route around it.

- ~~Ingest core + first adapter~~ — **built** (`ontology_engine/ingest/`).
  Registry-declared `source_system` + `source_mapping`; one shared path does mapping,
  coercion, natural-key upsert, provenance (`ingest_record`), rejects (`ingest_reject`)
  and a run ledger (`ingest_run`). `flat_file` adapter ships. `sync(..., dry_run=True)`
  reports what a client's export would do without touching data — the week-2 tool.
  Ingest is deliberately NOT written to `audit_log`: that store answers "who *decided*
  to change this?", and 100k nightly sync rows would drown it.

- ~~HL7 v2 adapter~~ — **built** (`ontology_engine/ingest/hl7v2.py`), and it needed
  **zero pipeline changes**, which is the adapter contract proving itself. Handles the
  three things that break naive parsers: separators read from MSH-2 (not assumed),
  MSH's off-by-one, and \r / \n / \r\n terminators. Plus MLLP framing, escape
  sequences, message-type filtering, and `record_segment` for one-record-per-OBX.
  **Known limit:** repeating FIELDS (`~`) expose the whole field but component
  addressing reads the first repetition; repeating SEGMENTS are fully addressable
  as `SEG(n)-f`. Extend when a client feed needs it.

### Next, in order
1. **Real auth** — replaces the `X-Role` / `X-Actor` header stand-ins in
   `ontology_engine/runtime/app.py`. Until this lands the API MUST NOT be publicly
   exposed: a caller can currently claim any identity. Single trusted issuer is enough
   (we host), so this is JWT verification -> role + actor claims, nothing federated.
3. **Thin app kit** — object browser, proposal inbox, audit trail. Three screens, no more.
4. **Ops hardening** — hosted deploy, connection pooling, structured logging, secrets,
   backup/restore + migration-fleet runbooks.

### Still deferred (no external dependency)
- A real LLM run against the Anthropic API (bridge is proven offline with a stub; needs `ANTHROPIC_API_KEY`).
- Finer RLS row-level scoping (per-actor row filters; today RLS is intra-client + PII column masking).
- POPIA evidence pack: PII register, lawful-basis handling, retention policy. The
  subject-access-request *query* already works (`GET /audit?target_type=&target_id=`).
