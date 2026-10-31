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

- ~~Thin app kit~~ — **built** (`ontology_engine/runtime/console.html`). Three screens,
  one file, no build step, no external requests. Plus `GET /types` for the shape.

- ~~Real auth~~ — **built** (`ontology_engine/auth.py`). Bearer tokens, scrypt passwords,
  `pii_cleared` as a granted role. `X-Role` / `X-Actor` are gone: a caller can no longer
  claim identity or clearance. Authority is read live from `user_role` on EVERY request,
  so revoking a role or disabling an account takes effect on the next call rather than
  at token expiry — "we revoked it, but not for another twelve hours" is not an answer
  a hospital accepts.

- ~~Ops hardening~~ — **built**. Connection pool (`runtime/db.py`) — an authenticated
  request used to open TWO connections; 60 requests now run on a pool of 1. Structured
  JSON logging with `X-Request-Id` correlation, and query params logged as NAMES only so
  `?sa_id=...` never reaches the aggregator. In-process login throttle by username AND
  address. `OE_ENV=production` refuses to boot without `OE_JWT_SECRET`, `OE_PACKS` and a
  real `DATABASE_URL`. Dockerfile + `OPERATIONS.md` (deploy, sizing, migrations,
  backup/restore, incident triage).

- ~~Healthcare pack breadth (capacity + activity)~~ — **built**. `ward`, `bed`,
  `encounter` object types with `patient_encounters`, `ward_encounters`,
  `bed_encounters`, `ward_beds`; ADT field maps and `install_adt_source()`.
  **Nothing on ward/bed/encounter is personally identifying** except
  `discharge_disposition` — so occupancy, length of stay and turn-aways can all be
  computed by an `app_read` analyst who cannot see whose admissions they are. That is
  the POPIA answer for the Clinix bed-scenario pilot.

  Two core gaps this exposed and closed:
  - **`source_mapping.link_map`** — ingest could not populate links at all, so a feed
    could only ever produce disconnected islands of objects.
  - **`source_mapping.update_mode`** (`replace` | `merge`) — ADT is an event stream;
    an A03 discharge carries no admit time, and replace semantics blanked the
    admission it was completing.

### Next, in order
1. **Bed-occupancy MECHANISM — build NOW, on planted synthetic** (decision resolved
   2026-08-13; supersedes the earlier "wait for client data" position, which
   conflated two things). The split that governs all of it:

   **Mechanism (build now, verify against planted truth):** ward-stay segmentation
   from A02 transfer events (`encounter_ward_stay` — the 2026-08-11 scope note);
   census reconstruction at time t; LOS and arrival computation (hour/weekday);
   percentile and peak analysis; the projection arithmetic's form; the backtest
   harness. Deterministic computation with an unambiguous right answer — synthetic
   data with planted ground truth is BETTER than real here, because real ADT gives
   no independent census to check against. Same epistemology as every adversarial
   test in this repo.

   **Parameters and conclusions (only ever from client data):** actual occupancy,
   actual LOS distributions, any calibration, any distribution family chosen for
   fit, any quoted number, the ward verdict. Fit nothing on synthetic; quote
   nothing synthetic.

   **The generator must plant:** a stay crossing three wards (counted in each, no
   double-count); an unclosed encounter (must not inflate occupancy forever); an
   admission recorded after its own discharge; the midnight boundary; a cancelled
   admission; merged patient records; and a SURGE WEEK where a ward touches 100%
   while the monthly mean reads ~78% — so "the peaks your averages hide" (DEMO.md
   beat 2) is a demonstrated property, not a script line.

   **Why now, concretely:** the PBH bed-decision proposal (committed 3646e57)
   promises "occupancy reconstruction and peak analysis delivered" at T+2 and
   backtest results at T+6. Those commitments must be BACKED before any signature
   — the mechanism runs off the sales critical path, but it is ON the delivery
   critical path from day zero. Domain logic → healthcare pack. If pilots 2 and 3
   also want scenario modelling, THEN extract a core mechanism — not before
   seeing it twice. **Coordination: this entry is the single spec — whichever
   session builds it, build it once, from here.**
- ~~POPIA evidence pack~~ — **built**. `POPIA.md` (responsible-party/operator split,
  the eight conditions, s19 safeguards, and an honest gap list), a **generated**
  register at `GET /privacy/register`, and subject access at
  `GET /privacy/subject/{type}/{id}`.

  **It found a real leak.** `audit_log.before_state`/`after_state` and
  `proposal.proposed_params` hold the values column masking removes from the object
  tables, and the governance tables have no RLS — so an uncleared caller could read a
  masked `drug_text` straight out of the audit trail. Now redacted on every path;
  `action_type.pii_params` lets a pack declare which parameters are personal.

  **Needs your legal sign-off before any client data arrives:** deletion (s24) versus
  the append-only audit log. See the gap list in `POPIA.md`.

### From the 2026-08-06 review
- ~~DB-enforced audit redaction~~ — **built 2026-08-18**. `audit_log_redacted` /
  `proposal_redacted` views redact with the SAME registry flags column masking
  enforces; app_read holds SELECT only on the views (base-table SELECT is a
  Postgres error); governance reads run under `SET LOCAL ROLE` as the caller.
  Adversarial proof in `tests/test_db_redaction.py`, including a test that
  DELETES the Python redaction layer and shows values stay redacted.

  **Building it found a real leak, now closed:** `audit_log.params` carries
  action inputs — the same class as `proposal.proposed_params` — and was
  returned raw to uncleared callers while the proposal path was redacted. Fixed
  in both the view and the Python depth layer; regression-pinned.
- ~~A redacting reject store~~ — **built 2026-08-18: redaction at write.** A
  stored payload keeps every KEY and keeps a VALUE only when the registry says
  it is safe (maps to a non-personal property, or the mapping's `reject_keep`
  declares it — MSH-10 traceability is a declaration now, and a keep on a
  personal field is refused at load). Reject REASONS withhold personal values
  too; a personal natural key is withheld from the reject row. The raw value is
  never stored, so there is nothing to purge. `tests/test_ingest_redaction.py`.
- **Repo split** — deprioritised 2026-08-18: the stated rationale was wrong.
  Largest tracked file is ~38KB, the root pitch PDFs are untracked, and CI
  checkout is depth-1. Housekeeping when convenient, not a blocker.
- ~~.claude/settings.json drift~~ — the note itself was stale: the
  `rm -rf ~/Library/Caches/*` grant was already COMMITTED (f1ac560), not drift.
  Removed 2026-08-18, along with the Caches additionalDirectories entry.

### Still deferred (no external dependency)
- A real LLM run against the Anthropic API (bridge is proven offline with a stub; needs `ANTHROPIC_API_KEY`).
- Finer RLS row-level scoping (per-actor row filters; today RLS is intra-client + PII column masking).

### Known gaps worth stating plainly
- ~~Row scope does not bind WRITES~~ — **fixed 2026-10-31.** Every action
  target is checked AS the actor (proposer at propose time, executor under the
  lock), and a created row must land in the actor's scope; moving a row out of
  your scope is allowed. One consequence to revisit: an LLM-proposed action
  runs as `llm:<name>`, which holds no row_scope_grant, so the bridge cannot
  act on scoped types until it proposes on behalf of its `scope_user`.
- **Caddy's access log records full query strings (security review,
  2026-10-31).** The app logs parameter NAMES only, but `/data/access.log`
  keeps `request.uri` whole, so `?sa_id=...` filters and closure-link tokens
  reach disk. Fix: a `format filter` on `request>uri` that strips the query,
  validated with the plugin-built Caddy image before deploy (it cannot be
  validated without it).
- ~~No edge rate limiting~~ / ~~no metrics endpoint~~ — **built 2026-08-18.**
  `/metrics` (Prometheus text, token-walled, route-template labels so a probing
  crawler cannot mint series) + Caddy `rate_limit` on the auth endpoints
  (custom image via `deploy/Dockerfile.caddy`; a Caddy without the module
  refuses to start rather than running silently unprotected). Restore drill
  scripted (`deploy/restore_drill.sh`) and REHEARSED against a provisioned
  tenant. Control plane named: `scripts/oe_admin.py`.
- ~~The engine's connection must bypass RLS (found 2026-08-18)~~ — **fixed
  2026-10-31.** Each tenant gets a runtime login `<tenant>_runtime`
  (`ontology_engine/runtime_role.py`): LOGIN with BYPASSRLS, no superuser,
  DML only, `audit_log` insert-only (so TRUNCATE, which no row trigger sees,
  is refused), and CONNECT to its own database only. Provisioning creates and
  grants it; compose connects with it; production refuses to boot as a
  superuser. `tests/test_runtime_role.py` runs the engine as that login.
- **No edge rate limiting.** The in-process throttle is per-replica, so it is defence
  in depth only; a distributed attack needs a limiter in front.
- **No metrics endpoint.** `/health/detail` is the only telemetry.
- **No TLS in the container** — run behind a proxy that terminates it.
- **No automated backup schedule** — `OPERATIONS.md` documents the manual commands.
- ~~No password reset or rotation flow~~ — **built 2026-08-18.** Self-service
  reset rides the signed-link + notify machinery the pilot built (HMAC token
  over username+stored nonce: single-use, expiring, superseded by re-request;
  the endpoint answers 202 identically for unknown/disabled/no-email accounts).
  NIST-shaped strength rule (length, not composition classes) enforced in
  `set_password` on every path. Rotation policy via `OE_PASSWORD_MAX_AGE_DAYS`
  (default off — cadence is the deployment's policy); an expired password
  refuses login and names the reset flow. `tests/test_auth_lifecycle.py`.
- ~~No refresh tokens~~ — **built 2026-08-18.** `/auth/refresh` exchanges a
  30-day single-purpose refresh token (typ pinned like the algorithm — a token
  cannot choose what kind it is) for a fresh access token with authority
  re-read live. Revocation lever: `app_user.token_version` rides in every
  token, and a password change bumps it — ending every outstanding session,
  access and refresh alike, with no blacklist to operate.
- **Console stores its token in localStorage** — acceptable while the page loads no
  third-party scripts (it loads none, by design), but revisit if that ever changes.
- **The signed-in console view has not been visually verified end-to-end** — driving a
  headless login needs a browser-automation dependency we do not have. The login screen,
  every endpoint, and the post-login rendering code were each verified separately.
