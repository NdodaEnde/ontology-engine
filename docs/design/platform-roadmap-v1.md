# Platform roadmap v1 — closing the distance to Foundry

**Status:** specification. Supersedes nothing; extends `pre-revenue-build-plan.md`
(which governs contractual deliverables) with the multi-year platform arc.
**Date:** 2026-08-18
**Governs:** what gets built after the Clinix Discovery commitments are met.

---

## 0. The thesis, stated honestly

Foundry is roughly four thousand engineers and twenty years. Matching it on
surface area is not a plan, it is a wish. "Comparable when you put them side by
side" has to mean something a buyer can actually test:

> On every axis a buyer evaluates, we are equal or better — and where we are
> thinner, we are *deliberately* thinner and have an answer.

Three moves get there, and the whole roadmap is an expansion of them.

**Move 1 — deepen where we already win.** Governance is enforced by Postgres, not
by an application tier. Tenancy is physical, not logical. The vertical is a
declarative pack, not a forward-deployed engagement. These are already true. They
must become unarguable.

**Move 2 — close the two gaps that lose deals.** There is no way for a client to
build their own screen, and there is no operation to receive their data. Neither
is optional and neither is interesting; both are mandatory.

**Move 3 — match the rest declaratively, not by product surface.** This is the
strategic core.

### The registry is the compounding asset

The schema generator worked because we stopped writing tables and started
declaring them: the registry holds object types as *data*, and one generic
mechanism turns that data into real tables with security attached. Adding an
object type costs a row, not a migration.

Foundry built Workshop as a product — an application, with a team behind it. We
will not. We will add `view_type` rows and render them generically. Then
`schedule` rows. Then `metric_type` rows. Then `scenario` rows.

**One trick, applied four more times.** That is how one person builds four more
Foundry layers in a year instead of forty. And every layer added this way
inherits the governance for free, because it is reading through the same
role-scoped, RLS-enforced substrate as everything else. Foundry has to remember
to secure each new product. We cannot forget, because there is nowhere to put the
mistake.

The test for every phase below is the same test the generator passes: **a pack
declares, core does not learn a domain.**

---

## 1. Where we actually stand

Not from memory — from the tree, 2026-08-18.

| Layer | Foundry | Here | Honest verdict |
|---|---|---|---|
| Data integration | Hundreds of connectors, transform DAGs, incremental compute, branching, lineage, health monitors | `ingest/` — 2 adapters, declarative field/link maps, coercion, natural-key upsert, provenance, rejects, idempotent re-run | Substrate right, fleet missing |
| Ontology | Semantic layer projected over datasets | Registry as data → generator emits physical tables + RLS + column masking | **Ours is stricter** |
| Workflow & apps | Workshop, Slate, Quiver, Contour, AIP Logic | One 420-line console, 3 tabs; ~20 REST routes | **Largest gap** |
| Decision feedback | Actions write back; action logs | propose → re-validate → gate → `FOR UPDATE` → mutate + audit in one transaction, append-only, exactly-once | **Ours goes further** |
| AI over the ontology | AIP | `llm_bridge.py`, 141 lines, same gate, same audit | Right shape, no depth |
| Operations | A platform install | One laptop | **Not a product yet** |

Things already built that the first-pass comparison undersold, and that several
phases below build directly on:

- **`capability.py`** — derives what an instance can actually run from what its
  sources actually provide, and refuses a workflow whose bindings cannot support
  its declared mode. Foundry has no direct equivalent. Phase 3's health monitors
  are this mechanism made continuous.
- **`replay.py`** — point-in-time reconstruction with a **no-lookahead invariant**
  and a planted-truth correctness oracle. This is Foundry's simulation territory,
  done more rigorously than Foundry does it.
- **`occupancy.py`** — the second instance of the same point-in-time pattern,
  which is the trigger `OUTSTANDING.md` set for extracting it to core (Phase 4).
- **`notify.py` + `signed_links.py` + the instruction record** — the decision
  loop actually reaching a human and coming back closed.

346 tests across 36 files. Every invariant has an adversarial test that
tries to break it rather than demonstrate it.

---

## 2. The phases

Seven phases, ordered. The numbering is real: each phase's exit gate is the next
phase's precondition, and skipping forward builds on ground that has not been
proven. Estimates are solo working days, in the grounded style of
`pre-revenue-build-plan.md` — derived from what exists, not from feel.

---

> **Phases 0 and 1 are one block — "Block A", the production-readiness block.**
> They are the only strictly horizontal-first work in this roadmap: nothing
> vertical matters until they pass. Their combined test is a single sentence:
>
> > *A client's data can arrive, be governed, be restored from yesterday, and be
> > proven un-leakable by someone who did not write the code.*
>
> Four clauses, four proofs — a live ingest run, a completed restore drill, the
> security review's report, and the redaction attempt failing on every path.
>
> After Block A the sequencing changes. "Finish the engine, then do the
> verticals" becomes the wrong instinct, because this project's own rule —
> *build it in the pack, extract to core only after seeing it twice* — applies to
> the roadmap as well. Phases 2 through 4 are **co-developed with a real
> vertical**, never built speculatively ahead of one, or you build a view
> registry that fits no screen anyone asked for.

### Phase 0 — The operation
**~8–12 days.** *Nothing below is worth building on a laptop.*

**Corrected 2026-08-18.** This phase was first written at ~15–20 days against an
`ARCHITECTURE.md` line that is now partly out of date. An audit of the tree found
four of its items already built, so the estimate came down rather than up:

| First written as work | Actually |
|---|---|
| "CI on every push — the cheapest correctness win, currently unclaimed" | **Built.** `.github/workflows/verify.yml` runs `verify.sh` on every branch push and PR, and builds the runtime image |
| "a proxy terminating TLS" | **Written.** `deploy/Caddyfile` — automatic Let's Encrypt, plus CSP, HSTS, `nosniff` |
| Automated backup | `deploy/backup.sh` exists; the cron line, the off-machine copy and a performed restore are what remain |
| "Repo split — 35MB pulled by every CI checkout" | **Wrong rationale.** Largest tracked file is 37.6 KB; the pitch PDFs at root are untracked; `actions/checkout@v4` is depth-1 by default. Housekeeping, not a blocker |

`deploy/` already holds `deploy.sh`, `docker-compose.yml`, `Caddyfile`,
`backup.sh` and an `.env.example`, and `OPERATIONS.md` covers configuration,
sizing, onboarding, migrations, restore and incident triage.

**So the real gap is not that the operation is unbuilt — it is that nothing is
running.** The assets exist and have never met a server.

0. **Start the two items that run on someone else's calendar, on day one:**
   POPIA legal sign-off (Phase 1.5) and booking the independent security review
   (Phase 1.6). Same reasoning `notify.py` records about WhatsApp business
   verification — external lead time sits on the critical path and is not a
   coding task, so it should be elapsing while you build rather than after.
1. **A lock on `scripts/verify.sh`.** Half a day, and first, because every step
   after it trusts the gate. Layers 2 and 3 share one database, so two concurrent
   runs tear down each other's fixtures and both report failures unrelated to the
   code — which is exactly what happened on 2026-08-18 when a backgrounded run
   and the Stop hook's own run overlapped, producing "20 failed, 62 errors" from
   a suite that was green. A gate that cries wolf is a gate you learn to ignore.
2. **Run the deployment somewhere.** Server, domain, DNS, `deploy.sh`. The assets
   exist and are unexercised; this is the actual Phase 0 gap.
3. **Name the control plane.** We already have its two hard parts and have not
   called them that: `scripts/provision_tenant.py` is idempotent per-tenant
   provisioning, and `generator/fleet.py` is deterministic, halt-on-first-failure
   fleet migration. Give them a boundary and a name — a small multi-tenant
   control plane that provisions, migrates, monitors and bills, against many
   single-tenant client databases. This is the standard shape for isolated
   enterprise deployment, and we should claim it rather than reinvent it under a
   VPC-per-client scheme that costs fifty times more to make the same isolation
   claim.
4. **Backup made real, and a restore *drill*.** A backup that has never been
   restored is a hope, not a backup. The drill is the deliverable, not the cron
   entry.
5. **Metrics and alerting.** `/health/detail` is the only telemetry today. Add a
   metrics endpoint and an uptime alert that reaches a phone.
6. **Edge rate limiting.** The in-process throttle is per-replica — defence in
   depth only. Caddy does this, so it is configuration rather than code.
7. **Repo split** — housekeeping, deprioritised. See the table above: the working
   tree is clean and CI checks out at depth 1, so this buys tidiness rather than
   speed or safety.
8. **Secret hygiene.** The `rm -rf ~/Library/Caches/*` grant is **already
   committed** — it landed in `f1ac560`, not sitting as drift as `OUTSTANDING.md`
   still claims. Remove it, and correct that note.

**Exit gate:** a client's data could arrive tomorrow; if anything broke you would
know within five minutes, and you could restore yesterday's state and prove it.

---

### Phase 1 — The moat, made airtight
**~15–20 days.** *A differentiator has to be flawless, not merely good.*

Governance is the thing we sell. Every remaining soft edge in it is worth more
attention than any feature.

1. ~~**DB-enforced audit redaction.**~~ **Built 2026-08-18.** `audit_log_redacted`
   and `proposal_redacted` redact with the same registry flags column masking
   enforces; app_read holds SELECT only on the views; governance reads run under
   `SET LOCAL ROLE`. The adversarial proof (`tests/test_db_redaction.py`)
   includes deleting the Python redaction layer and showing values stay
   redacted. Building it also found and closed a real leak: `audit_log.params`
   carried action inputs raw while the proposal path was redacted.
2. ~~**Redacting reject store.**~~ **Built 2026-08-18.** Redaction at write:
   keys survive, values survive only when the registry declares them safe
   (non-personal mapping, or an explicit `reject_keep` — refused at load if it
   names a personal field). Reasons and personal natural keys covered too.
   Nothing raw is stored, so there is nothing to purge.
3. ~~**Row-level RLS.**~~ **Built 2026-08-18.** `object_type.row_scope_column`
   + `row_scope_grant`, enforced by generated policies keyed on the
   transaction-local `app.actor`. Fails closed (no actor / no grant / bad
   declaration all yield nothing), orthogonal to PII clearance, flipped by an
   ordinary generator re-run — and subject access refuses to be quietly
   incomplete under it.
4. ~~**Auth completeness.**~~ **Built 2026-08-18.** Refresh tokens (purpose-
   pinned, authority re-read at exchange), revocation-by-version (a password
   change ends every outstanding session, no blacklist), NIST-shaped strength
   rule, optional rotation policy, and self-service reset on the signed-link +
   notify machinery — single-use, expiring, oracle-free.
5. **POPIA legal sign-off** on deletion (s24) versus the append-only audit log.
   This is the one genuinely open legal question and it needs an answer before
   client data arrives, not after.
6. **Independent security review.** Someone who did not write it tries to break
   it.

**Exit gate:** an external reviewer attempts to read a masked value through every
path — object, audit, proposal, reject ledger, LLM tool, ops script — and fails on
all of them, in the database, not in Python.

---

### Phase 2 — Declarative applications
**~40–60 days. The largest single investment, and the biggest deal-unlock.**

This is the gap that loses deals. "Our people cannot build their own view" is the
first objection to expect from Clinix or PBH, and today the honest answer is that
they cannot.

The instinct is to build a drag-and-drop IDE. That is the wrong first move and it
is the move that would take a team. Do it in the order below and the editor
becomes the *last* and easiest step, because by then it is only a UI over rows
that already work.

#### The layout decision: four templates, not a canvas

**Decided.** We ship a small set of opinionated layouts, not an infinite canvas.

Palantir needs a canvas because Workshop sells to analysts in every industry on
earth and cannot know in advance what screen anyone wants. We sell to operations
in a named vertical, and we know what the screens are:

| Layout | What it is for | Status |
|---|---|---|
| **Queue** | alerts and tasks, each carrying an executable action | built, in `supply_chain/api.py` |
| **Board** | a grid of things with status — bed board, theatre slate | new |
| **Timeline** | throughput, length of stay, discharge planning | new |
| **Detail** | one object, its links, its actions and its audit | half-built, in the console |

Our own code already reached this conclusion before this document did. The
`/queue` route's docstring reads *"an alert queue rather than a dashboard,
deliberately — the primary interface."* That instinct is right. Generalise
**that**, not a canvas.

The payoff is larger than the effort saved. Four fixed layouts mean **a pack can
ship its screens**: a hospital opens the platform on day one and sees a bed board
with their own wards on it. Foundry's demo requires someone to build the app
first — that is what the forward-deployed engineer is for. Ours arrives built,
which is a better demo and a shorter time-to-value, on the axis we already win.

It also shrinks 2e from a canvas engine to a form that configures four layouts.

> **Sequencing note, 2026-08-18:** this phase was gated on the first pilot
> signature; the founder directed it to begin ahead of one, with the Block A
> external items (hosting, POPIA sign-off, security review) deferred and
> tracked in OUTSTANDING.md. Recorded so the change of plan is a decision with
> a date, not a drift.

**2a — Views as registry rows.** *(BUILT 2026-08-18 — `view_type` + panel/
column/filter/action tables, declare-time validation, `/views` endpoints, the
console rendering all four layouts generically, and the healthcare pack
shipping two screens on load: `admissions` (timeline) and `service_board`
(board), both PII-free by construction.)* `view_type`, `panel`, `column_set`, `filter_def`,
`action_binding`, with `view_type.layout` constrained to the four above. The
console learns to render any declared view generically. A pack then ships screens
exactly the way it already ships object types.

**2b — Generated detail and action surfaces.** *(Action surfaces BUILT
2026-08-18: forms generated in the console from the catalogue's
`params_schema` — enum→select, boolean→checkbox, required marked; the
governance posture stated BEFORE commit ("needs approval by X — submitting
proposes, nothing changes yet" vs "executes immediately, audited"); panel-level
buttons open blank forms for create-shaped actions, row buttons prefill by
name-match; the POST branches on proposal_id/invocation_id. Remaining in 2b:
link-traversal panels inside declared views — the Objects tab has traversal,
declared detail views do not yet.)*

**2c — Saved views and visibility.** *(BUILT 2026-08-18 — POST/DELETE /views;
a saved view is the SAME kind of registry row a pack ships, owned by its
creator, private by default or shared; a pack view is nobody's to overwrite or
delete; another user's private view answers 404, not 403 — its name is not
information the caller is owed. Sharing a view shares the screen, never a
privilege: data still flows through each viewer's own role-scoped reads. The
console gains "Save as view" on the Objects tab and owner badges + delete on
the Views tab.)*

**2d — Declared charts.** *(BUILT 2026-08-18 — a chart is a panel declaration
(kind/dimension/agg/bucket, validated at declare time: a line is a shape over
TIME and refuses a non-temporal dimension). The aggregation runs in the
database AS THE VIEWER — `/objects/{type}/aggregate` under SET LOCAL ROLE +
app.actor — so a chart never counts rows its viewer may not see (row scoping
applies to aggregates, tested) and grouping by a masked column is a Postgres
refusal, because per-value counts of a masked column are still a disclosure.
Console draws inline-SVG bars/lines on its own theme tokens; the healthcare
pack ships `admission_volume` — admissions per day, "the shape your averages
hide".)*

**2e — The visual editor.** *(BUILT 2026-08-18 — and it needed ZERO server
code, which is the whole thesis proven: New / Edit / Duplicate in the console
drive a form over layout, type, columns (pii marked), filters, board lanes,
timeline time, chart spec and action bindings (gated ones labelled), and its
"brain" is the server's validator — the one-loud-sentence errors ARE the form's
messages, so form and validator cannot disagree, and anything the API accepts
the editor can build. Single-panel per view for now; the API takes more.)*

**The exit gate passed 2026-08-18** — as a test, verbatim
(`test_the_phase_2_exit_gate`): an app_read, ward-scoped analyst builds a board
with filter, chart and gated action through nothing but the editor's HTTP calls;
her rows are her ward, her chart omits other wards even as counts, and her
button lands in the approval gate having mutated nothing.

**A dependency worth stating before anyone sells a "command centre."** Phase 2
gives you the screen; **Phase 3f gives you the freshness**. A bed board fed by a
nightly file is a lie a CIO will find in the first meeting. Until live transport
lands, the honest product is a *daily operations review* — and that is genuinely
fine, because most throughput decisions are daily-cadence anyway: discharge
planning happens on morning rounds, bed allocation is a shift decision. The
sub-second surfaces are ER triage and theatre, and neither is the first pilot.
Poll every thirty seconds. Build the websocket layer when a screen needs it.

**Exit gate:** a hospital analyst who has never seen the source builds a working
ward-occupancy screen — filter, chart, action button — and it obeys row-level
security and the approval gate without anyone writing Python.

---

### Phase 3 — The pipeline layer
**~45–60 days** — larger than first estimated, because §6 pulls 3g, the
MQTT/OPC-UA adapters and event-table partitioning into this phase. *We have the substrate; we are missing the fleet around it.*

`ingest_record` provenance, the `ingest_run` ledger, and `source_mapping`'s
declared `latency_class` are already in place. What is missing is everything that
turns a script you run into a pipeline that runs itself.

**3a — Scheduler.** *(BUILT 2026-08-18 — as a cron line, deliberately: no
resident daemon at this scale. `oe_admin sync-due` asks `due_feeds` what to run
(never-ran / failed / outlived its latency budget, each with a printed reason —
a scheduler that cannot say WHY it ran something is one nobody trusts) and runs
it in derived order. An undeclared cadence means a manual feed, never a
manufactured alarm.)*

**3b — Derived dependency order.** *(BUILT 2026-08-18 — `feed_order` derives
the DAG from `link_map` (a feed whose links resolve against a table another
feed populates runs after it); a cycle is a loud FeedCycle refusal, never a
quiet coin toss. The extract.py memory is retired.)*

**3c — Row-level lineage.** *(BUILT 2026-08-18 — `GET /lineage/{type}/{id}`:
which source rows fed this record, per feed, first/last seen, last run. Gated
on the caller being able to SEE the object — their role, their row scope — 
because provenance describes the record, and a caller who may not read the row
is not owed the fact that it exists. Foundry's lineage is dataset-level; this
answers per record.)*

**3d — Data health monitors.** Freshness against the declared `latency_class`,
volume deltas, reject-rate thresholds. `capability.py` already refuses a workflow
whose bindings cannot support its declared mode — monitors make that check
continuous instead of once, which is the difference between catching a dead feed
and discovering in week three of a pilot that the real-time control tower has been
reading a monthly extract.

**3e — Backfill and feed replay** to a point in time.

**3f — Live HL7 transport, and the honest gap it closes.** `hl7v2.py` is a
*parser*. It strips MLLP framing bytes out of text, but there is no socket
listener, no ACK/NACK, no connection management, no retry, and no persistence on
drop — today we read HL7 out of files. The moment a client wants a live feed that
is a data-loss risk, not an inconvenience: MLLP has no native error handling, so a
listener that dies quietly loses patient events permanently and nothing in the
protocol tells you it happened.

**Buy this one.** Mirth Connect (or Apache Camel) handles the socket, the queue,
the acknowledgement and the retry, and has done for twenty years at thousands of
hospitals. Terminate the transport there and hand parsed messages to our adapter,
which keeps earning its keep on the three things naive parsers break on. This is
the one place in the roadmap where writing it ourselves would be ego rather than
architecture — the adapter contract is the moat, the socket is not.

**3g — Append-only ingest, and the boundary it moves.** `mapping.py` validates
`update_mode` to exactly `replace` or `merge`, and every record upserts against a
`UNIQUE (source_system, feed, natural_key)` with change-detection hashing and a
`last_seen` touch. That is right for masters, snapshots, and event streams that
describe a *stateful entity* — an A03 discharge updating the admission it
completes. It is wrong for **telemetry**, where each reading is a new fact rather
than an update to an existing one.

It does not hard-fail: a pack can key on `sensor + timestamp` and every upsert
becomes an insert. The cost is that `ingest_record` then grows one provenance row
per reading, the source-hash comparison is pure overhead on data that never
changes, and `last_seen` means nothing. At one reading per second per sensor the
provenance ledger dwarfs the data it describes. So this is a cost-and-semantics
problem rather than a correctness wall — but it is the difference between
"supported" and "supported well".

*(BUILT 2026-08-18 — `update_mode='append'`: no update path, no
change-detection hash, no `last_seen` churn; a re-arriving key is already-seen
and can never rewrite history. **One deliberate deviation from this sketch:**
it proposed aggregating provenance per run; the build keeps the ledger row per
reading, because that row is what makes a re-run CONVERGE instead of duplicate
— idempotency was not the part of this pipeline that was for sale. Coercion
and redacted rejects still guard the path. Remaining for the telemetry
verticals: the MQTT/OPC-UA transports and event-table partitioning, which need
a real sensor volume to build against.)*

*Note the inconsistency this closes.* `capability.py` already reasons about
latency classes and refuses a workflow whose bindings cannot support its declared
mode — so the declaration vocabulary already anticipates real-time sources the
pipeline cannot yet consume well. The two layers should eventually meet.

**3d note (BUILT 2026-08-18):** `feed_health` compares the run ledger against
each declared `latency_class` (with grace — a daily feed an hour late must not
page at 24h01); surfaced three ways: `GET /health/feeds`, `oe_admin
feed-health` (exit 1 when anything is stale — cron-and-alert friendly), and
`oe_feed_*` gauges on `/metrics`. This is `capability.py`'s startup check made
continuous. Volume-delta monitors and 3e backfill remain.

**Exit gate:** a feed silently stops and the platform tells you before the client
does; any field on any object traces back to the source record and run that
produced it. *(Both clauses now demonstrable: `test_health_flags_the_feed_that_stopped`,
`test_lineage_names_the_row_that_fed_the_record`.)*

---

### Phase 4 — The scenario and analysis engine
**~35–45 days.** *The extraction `OUTSTANDING.md` said to wait for.*

The rule was: build domain logic in the pack, extract to core only after seeing it
twice. We have now seen it twice. `replay.py` reconstructs the past at simulated
alert time; `occupancy.py` reconstructs a census at time *t*. Both are the same
mechanism wearing different domain clothes. The trigger has fired.

**4a — Point-in-time query as a core primitive, with the no-lookahead invariant
enforced by the engine.** Today each analysis has to remember not to peek at data
that had occurred but not yet been *recorded*. Move that into core and it becomes
impossible to get wrong. This is genuinely world-class, and Foundry does not
enforce it — an analyst there can silently build a model on information that would
not have existed at decision time, and nothing stops them.

**4b — Bitemporality as a declarable pattern.** `occurred_at` / `observed_at` as a
property pattern a pack declares, with the generator emitting both columns and the
indexes the point-in-time join needs.

**4c — Scenario branches.** A named what-if over the ontology — change capacity,
change length-of-stay, re-run — without copying the database.

**4d — Backtest harness in core.** Any declared model, from any pack, measured
against planted or historical truth. `synthetic.py` already proves the
epistemology: planted ground truth turns precision and recall into *measured
properties* rather than claims. Generalise it.

**4e — Metric definitions as registry rows.** A `metric_type` defined once and
used by the console, the LLM bridge and the client report, so the same number
cannot disagree with itself across three surfaces. This is the failure mode that
destroys trust in a platform faster than an outage.

**4f — The improvement loop, which is the half of "decision feedback" we do not
yet have.** Foundry's pitch is that the platform "captures user actions and
updates the system so the data stays current and *continuously improves business
processes*". We are ahead on the first two clauses — our audit row commits with
the mutation, is append-only, and is exactly-once — and we do nothing at all
about the third.

We are nonetheless already collecting exactly the data that closes it, and
leaving it unjoined. `viability.assess` makes a **prediction** ("a viable
intervention exists here"); an instruction goes out; `supply_chain/api.py` records
a **three-state closure outcome** — what actually happened. Prediction and ground
truth, in the same database, never compared.

`replay.py` already measures precision and recall against *planted* truth on
synthetic history. Point that same harness at closure outcomes and it becomes the
live version: a queue whose false-positive rate is a measured, improving number
rather than a claim.

This is also the most defensible AI claim available to us, because it rests on
outcomes rather than on model quality. *"Our alert queue was right 71% of the time
last quarter, up from 58%"* is a sentence almost no vendor in this market can say
— and the false-positive rate it reports is already load-bearing commercially,
since the Tier 2 committed range is set net of it.

**Exit gate:** a pack declares a new scenario and receives projection, backtest
and lineage with no core change — the same test the schema generator passes.

---

### Phase 5 — Scale
**~20–30 days, demand-driven. Do not build ahead of a client who needs it.**

The honest position, which should be said out loud rather than hidden: one
Postgres per client comfortably serves a six-hospital group. Palantir's scale
story is not our scale story and pretending otherwise invites a comparison we
lose for no reason.

- Read replicas for analytic queries. (Partitioning of the event tables moved
  forward to Phase 3 — see §6; telemetry volume arrives with the first sensor
  client, not gradually.)
- Columnar offload — Parquet/DuckDB — for scan-heavy analysis, with the ontology
  remaining authoritative.
- Query budgets and timeouts so one analyst cannot take down a ward's dashboard.

**Exit gate:** five years of ADT history answers an occupancy query in under two
seconds.

---

### Phase 6 — Governed agency
**~30–40 days.** *AIP's shape, our gate.*

- Multi-step agent loop over the ontology, every write still through the same
  gate, still audited under the same invocation id.
- Retrieval scoped by the caller's own RLS role — not a side index that quietly
  leaks what the database refused.
- **Natural language → declared view.** The agent writes Phase 2's registry rows.
  The two phases compound: the app layer becomes something you can ask for.
- An evaluation harness, because an LLM that proposes must be measured — and
  conveniently, everything it proposed is already in the audit log.

**Exit gate:** an agent asked "which ward breaches capacity next month, and what
should we do about it" produces a proposal a human approves, and the entire chain
is reconstructible from the audit log.

---

### Phase 7 — Connectors
**Continuous, demand-driven.**

FHIR R4, generic ODBC/JDBC, S3 and SFTP watchers, a REST poller. (MQTT and
OPC-UA moved forward to Phase 3 — see §6.) The adapter
contract is already proven — HL7 v2 needed zero pipeline changes — so each new one
is volume, not risk.

**The rule: never build a connector without a client who needs it.** Foundry's
connector count is a marketing number. Ours should be a demand signal.

---

## 3. Running throughout

Not a phase — the discipline that makes the phases mean anything.

- **`scripts/verify.sh` stays green.** Every phase, every day. Done means
  verified, not claimed.
- **Every new invariant gets an adversarial test** that tries to break the
  guarantee rather than demonstrate the happy path. That standard is why the
  existing 346 tests are worth something.
- **Core never learns a domain.** If any phase above puts a hospital into
  `ontology_engine/`, that phase was built wrong and the horizontal thesis is
  broken.
- **Keep the documented numbers true.** `ARCHITECTURE.md` claims 187 tests; there
  are 346. Small drift, but it is exactly the class of defect
  `docs/BUYER_FACING_QA.md` exists to catch, and buyer-facing accuracy is not a
  thing you can switch on later.

---

## 4. Sequencing against runway

The plan above is a technical order. Money imposes a second one, and pretending
otherwise would make this document useless.

**Phases 0 and 1 (~5–6 weeks) are not a detour from revenue — they are its
precondition.** They are exactly what Clinix Discovery and the PBH bed decision
require in order to receive client data at all. Do them first regardless of what
is signed, because no engagement can start without them.

**Phase 2 starts after the first pilot signs**, and runs alongside delivery. It is
the largest investment in the roadmap and it is funded by, not ahead of, the first
contract. It is also the phase most likely to *win* the second contract.

**Phases 3 through 7 are funded by revenue.** Each is independently valuable and
each has a clean exit gate, so any of them can be paused at a boundary without
leaving the platform in a half-built state. That property is deliberate: a solo
builder with variable runway needs a plan that survives being interrupted.

Phases 0 through 4 are roughly **eleven to sixteen months of solo work**. That is
the point at which "comparable to Foundry, side by side" stops being a claim and
becomes a demonstration.

---

## 5. The scoreboard

What the side-by-side actually looks like — today, and after Phase 4.

| Axis | Foundry | Today | After Phase 4 |
|---|---|---|---|
| Ontology as governed layer | Strong — projection over a lake | Strong — generated tables, DB-enforced | **Better** |
| Write-back governance | Actions and action logs | Gate, exactly-once, transactional audit | **Better** |
| Outcome feedback loop | Claimed — "continuously improves" | Outcomes captured, never joined to predictions | **Better** — measured, not asserted |
| Tenancy isolation | Logical, sophisticated | Physical, simple | **Better** |
| Vertical reuse | Bespoke, FDE-built per client | Declarative packs | **Better** |
| Lineage | Dataset-level | Record-level provenance, not exposed | **Better** — field-level |
| Point-in-time correctness | Not enforced | Enforced per-analysis | **Better** — enforced in core |
| Application building | Workshop — strong | None | Parity for declared apps |
| AI over the ontology | AIP — strong | Bridge only | Parity on governed agency |
| Pipeline orchestration | Very strong | Thin | Parity on scheduling and health; **thinner on transform DAG** |
| Analytics workbench | Contour, Quiver — strong | None | **Still thinner** — declared charts, not free exploration |
| Scale | Petabyte | Single Postgres | Enterprise-hospital, **not petabyte** |
| Time and cost to first value | Months, millions | Weeks, thousands | **Our biggest edge, unchanged** |

Three rows stay honestly behind. That is the plan working, not the plan failing —
those three are where Foundry's four thousand engineers went, and buying that
ground would cost the ground we actually win on. The answer to a buyer who asks
about them is not a roadmap slide. It is: *"we don't do that, here is what we do
instead, and here is what it costs you."*

---

## 6. Target verticals, and the one thing they change

**Named 2026-08-18:** healthcare, supply chain, telecoms, utilities, rail,
mining, retail, agriculture.

Sorting them by the shape of their data — not by their industry — produces the
single most consequential fact in this document.

| Vertical | Data shape | Runs on today's ingest? |
|---|---|---|
| Healthcare | HL7 v2, ADT, flat extracts | **Yes** — pack built |
| Supply chain | Stock, PO, movement extracts | **Yes** — pack built |
| Retail | POS and inventory extracts | **Yes** — nearest new pack; same shape as supply chain |
| Utilities | Lab batches *and* SCADA / smart meters | **Half** — water_ops covers the batch side |
| Telecoms | Network element counters, OSS/probe streams | **No** — telemetry |
| Rail | Telematics, signalling, asset condition | **No** — telemetry |
| Mining | Fleet telematics, plant-floor sensors | **No** — telemetry |
| Agriculture | Soil, weather, irrigation IoT | **No** — telemetry |

**Five of the eight are telemetry-heavy, and a sixth is half.** That reclassifies
Phase 3g.

### 3g is a prerequisite, not a trigger

The roadmap wrote 3g as demand-gated: *build the append-only ingest mode when the
first sensor-stream client appears.* That rule was right when the target list was
hospitals and pharmacies. Against this list it is wrong — **3g gates five of the
eight verticals we intend to sell**, so waiting for a client to ask means being
unable to answer the first serious conversation in any of them.

It drags two items forward with it, and they should move now rather than be
discovered late:

- **MQTT and OPC-UA adapters** move from Phase 7 to Phase 3. They are cheap once
  the append-only mode exists, and useless before it.
- **Partitioning of the event tables** moves from Phase 5 to Phase 3. Telemetry
  volume does not arrive gradually; it arrives with the first sensor client.

Nothing else in the sequence changes. Phases 0, 1 and 2 are untouched — they are
vertical-independent, which is the whole point of a horizontal engine.

### The constraint nobody costs: packs are the unit of work

Eight verticals is not eight configuration files. **A pack is a real build** —
object types, validators, field maps, capability declarations, screens — and it
is where the domain knowledge we do not yet have has to be acquired. Two exist
(healthcare, supply chain), one is partial (water_ops), and it took months of
domain work to reach that.

So the list is a *direction*, not a plan. Sequence it:

1. **Healthcare and supply chain** — built; deepen them against live pilots.
2. **Retail** — nearest, because it is the supply-chain pack's shape with
   different nouns. Cheapest second market.
3. **Utilities** — the batch half exists (ERWAT); the SCADA half needs 3g.
4. **Telecoms, rail, mining, agriculture** — after 3g, ordered by *which one has
   a buyer in the room*, never by which is most interesting.

The mistake to avoid is building packs speculatively. A pack without a client is
a guess about a domain we do not work in; a pack built beside a client is the
asset that makes the next client cheaper. Same rule as the connectors.

---

## 7. Positions we have rejected, and why

Every item below is standard advice for building a Foundry-alike, and every one
of them will come back — from a CIO's technical advisor, from an investor's
diligence engineer, from a well-read board member. Each is a *reasonable*
recommendation for someone on day zero. None of them is right for a platform
that already works, and two of them would destroy the thing we sell.

The answers are written down here so they are not improvised in a room.

### 6.1 A generic `properties JSONB` object store

**The proposal.** One table — `ontology_objects (id, object_type_id, properties
JSONB)` — plus `ontology_links` and `ontology_actions`. Adding an industry
becomes a config file. It is pitched as the thing that makes the platform
horizontal.

**Why we reject it.** We are already horizontal, by a different and stronger
mechanism: the registry declares object types as data, and the generator emits
*real physical tables* from that declaration. Both designs are metadata-driven.
Ours takes one further step, and that step is the whole product:

- **Column-level PII masking becomes impossible.** Postgres cannot grant on a key
  *inside* a blob. Our POPIA answer — `app_read` computes occupancy across the
  hospital while being unable to see whose admissions they are — depends on
  `sa_id` and `ward_code` being different columns with different privileges. In a
  blob they are the same column. Masking would move back into the application
  tier, which is precisely the "safe by remembering" failure Phase 1 exists to
  eliminate.
- **Type enforcement becomes impossible.** `mapping.py` rejects a value that will
  not coerce *because* the registry declared the property and the generator built
  that column. A blob accepts `"1975/03/14"`, `""` and `"Y"` alike. Its own
  docstring names the cost: a null that should have been a date is a data-quality
  bug you will not find for months.
- **Referential integrity becomes impossible.** Our links are join tables with
  real foreign keys. A `VARCHAR` pointing into a blob store permits a link to an
  object that does not exist.
- **It stops answering queries** at the first ward with five years of encounters.

**What we do instead.** Registry as declaration, generated tables as
implementation. Adding an object type still costs a row, not a migration — we
just get types, constraints, indexes and database-enforced privacy for free.

### 6.2 A `webhook_url` column on the action

**The proposal.** Each action carries the URL it calls to make the real-world
change happen.

**Why we reject it.** It puts external I/O in the execution path, which
`functions.py` forbids in as many words — the transaction holds row locks and a
remote host's latency has no business being held under one. Worse, a webhook
cannot participate in the transaction: the mutation commits and the call fails,
or the call succeeds and the mutation rolls back. That is the dual-write problem,
and it has no clean solution once you are in it.

**What we do instead.** The instruction record *is* the outbox record, carrying
the `invocation_id` of the action that issued it — the same id its audit rows
share, and the same id an automated dispatcher would later use as its idempotency
key. Sending happens after commit, and is non-fatal: the instruction is already
committed and visible in the queue, so a failed send is a re-send, not a
rollback.

### 6.3 `required_roles TEXT[]` on the action

**The proposal.** Store permitted roles in an array on the action definition; the
API checks it.

**Why we reject it.** It relocates a guarantee from the database into a
convention. Every future caller — a new endpoint, an ops script, an LLM tool —
has to remember to check. One that forgets is not a failed check, it is no check.

**What we do instead.** Postgres roles and RLS, with `proposer_role` and
`approver_role` enforced in core on *both* initiation paths, so no HTTP or LLM
caller can route around them.

### 6.4 The lakehouse stack — Kafka, Iceberg, Spark, dbt, Airflow

**The proposal.** Stream into Kafka, land in Iceberg on object storage, transform
with dbt on Spark, orchestrate with Airflow.

**Why we reject it, for now.** This is the correct architecture for a petabyte
estate and the wrong one for a six-hospital group. It is five distributed systems
to operate, secure, back up and pay for, in service of volumes a single Postgres
answers comfortably. Adopting it pre-revenue would convert our lowest cost-to-serve
— the thing we actually win on — into our largest fixed cost.

**What we take from it.** The parts that are genuinely missing are *scheduling*
and *dependency order*, and those are Phase 3a and 3b. We need what Airflow does,
at the scale of a dozen feeds, not Airflow.

**When we would revisit.** A client whose volume breaks a partitioned Postgres
with read replicas. That is Phase 5, and it is demand-driven on purpose.

### 6.5 Apache Ranger, and a graph database

**Ranger** is a policy engine that sits *in front of* Hadoop-era storage. Ours
sits *inside* the database. In-database enforcement is strictly stronger: there is
no bypass path, because there is no path that is not the database.

**Neo4j** buys traversals that Postgres performs well at our scale, in exchange
for a second datastore to run, secure, back up and keep consistent with the
first. Our `link_type` rows already generate typed foreign keys and join tables —
a graph with constraints, which is more than a graph database gives us.

### 6.6 The forward-deployed engineer, as a business model

**The proposal.** Send engineers to sit on-site and build each client's ontology
next to them. It is how Palantir grew.

**Why we reject half of it.** As a *discovery tactic* it is right, and it is what
our Discovery phase already is — you cannot write a pack for hospital pharmacy
without standing in one. As a *delivery model* it is the thing our architecture
was built to avoid. FDE is why Palantir's margins trail a product company's and
why profitability took twenty years: every client is an engagement. Our whole bet
is that the second hospital costs less than the first because the vertical is a
declarative pack.

**What we do instead.** Deploy forward to *harvest* — then fold what we learn into
a pack, so the next client gets it as configuration. FDE to learn, packs to
deliver.

### 6.7 A VPC per client

**The proposal.** Isolate each client in their own cloud VPC, provisioned with
Terraform.

**Why we defer it.** Database-per-client already makes the isolation claim that
matters, and makes it in a sentence a hospital CIO can check: it is a different
database, so there is no query path that could return another client's data. A
VPC per client multiplies infrastructure cost and operational surface to
strengthen a claim that is already true.

**When we would revisit.** A client contractually requires their own VPC, or
bring-your-own-key, or data residency we cannot otherwise meet. Then it is a
deployment change — the control plane in Phase 0 is the seam that makes it one —
not an architecture change.

### 6.8 What none of this advice contains

Read any of these blueprints and notice the absence. They are shopping lists of
*components*. There is almost nothing in them about *correctness*.

No point-in-time reconstruction and no lookahead rule — nothing stopping an
analyst from fitting a model on data that had not been recorded yet at decision
time, which is the entire difference between a demo and a number safe to put in a
contract. No separation of duties. No exactly-once under concurrent approval. No
idempotent, risk-gated migration. No reject ledger. No capability derivation that
refuses a workflow whose bindings cannot support its declared latency. No
provenance.

They describe a system that works when everything goes right. Ours is built out
of tests that assume everything goes wrong. **That gap — not Kafka, not Iceberg,
not a drag-and-drop canvas — is the actual distance between a data platform and
one a hospital will trust with admissions.**
