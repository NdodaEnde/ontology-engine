# Pre-revenue build plan — the three things the Clinix proposal owes

**Status:** specification. Ordered by contractual due date.
**Date:** 2026-08-18
**Governs:** `PrognoLabs_Clinix_Discovery_Pilot_Proposal_v0.6.md`

Everything here is client-agnostic and can therefore be built **before signature**.
That is not an optimisation — it is the only way the Tier 1 commitment is safe. A
5-working-day go-live after gate pass is only achievable if the workflow is *done and
tested before T+0*, not started at gate pass.

---

## 0. Audit — what is built vs. what is only declared

| # | Deliverable | Contractual due | Status | Basis |
|---|---|---|---|---|
| **A1** | Validated data binding + validation report | **T+2** | **BUILT** (2026-08-17) | `ontology_engine/ingest/` — 960 lines, `source_system` + `source_mapping` registry tables, `ingest_run` / `ingest_reject` / `ingest_record`, `FlatFileAdapter`, `sync(dry_run=True)`, `run_report()` |
| **A2** | Generated capability & latency profile | **T+2** | **BUILT** (2026-08-18), derivation + registry persistence | `ontology_engine/capability.py` (mechanism, DB-free) + `packs/supply_chain/capability.py` (declarations) + loaders in `registry.py`; `object_type.source_tier`, `source_mapping.latency_class/provides/paces`, `alert_class` table. 23 tests green (15 DB-free, 8 registry-driven) |
| **B** | Replay analysis | **T+3** | **BUILT** (2026-08-17) | `packs/supply_chain/replay.py` + `synthetic.py`, 14 tests; shares `viability.assess` with live detection |
| **C** | Alert queue + instruction workflow | **gate + 5 working days** | **BUILT** (2026-08-17), incl. detection | Zero occurrences of alert / task / email / smtp / notification. Scaffolding exists: action engine, `runtime/app.py` (443 lines), `runtime/console.html` (420 lines) |

**The one genuinely good surprise: A1 is already built, and built for exactly this.**
`sync()`'s own docstring reads *"It is the first thing to run at a client site: it
turns 'your export is fine, surely' into a per-field list of what actually fails,
before anyone's data is touched."* `run_report()`'s reads *"the artifact you walk a
client through in pilot week 2."* The Discovery validation deliverable is a packaging
job, not a build.

**The one that should worry us: B.** It is the only item with zero prior art, and it
is the item the Tier 2 committed range is anchored to. Due-date order puts it second;
**risk order puts it first**, because it is simultaneously the least-built and the
most contractually load-bearing thing in the engagement.

### Grounded estimate

Solo, working days, from the audit above rather than from feel:

| | Estimate | Reasoning |
|---|---|---|
| A1 | 2–3 | Packaging and a written extract spec over working code |
| A2 | 3–4 | New registry columns + derivation + pre-flight gate + rendering; small surface, touches the generator |
| B | 4–6 | All new, but offline and analytic — no engine changes, no live path. Cost is in test design against synthetic history |
| C | 8–12 | Largest by far: two object types, actions, queue view, e-mail, closure endpoint, and the closure UX |
| **Total** | **17–25 days** | ≈ 4–5 calendar weeks solo |

**The implication for the proposal is direct: this must start now.** Signature plus a
2-week Discovery is not enough runway to build C, so C cannot be a
signature-triggered build.

---

## Spec A1 — Validated data binding and validation report

**Owed at T+2 (target) / T+2 (latest).** Discovery deliverable 1.

### What exists

`sync(conn, source, feed, dry_run=True)` already reads through the adapter, maps every
record, coerces types, resolves links, and files a `RecordRejected` row per failure
with a reason — writing nothing. `run_report(conn, run_id)` returns the run plus every
reject with its natural key, reason, and raw payload.

### What is new

1. **Extract specification document** (client-facing, owed on signature): required
   fields per entity — stock-on-hand with batch and expiry, purchase orders, receipts,
   issues/dispensing, write-offs — with types, nullability, and the aggregation rule
   for dispensing (site/day, no patient identifiers).

   **Hard requirement discovered while building B:** the stock feed must be a
   **running snapshot of current on-hand per batch**, not an append-only record of
   arrivals. Without depletion visible, on-hand accumulates monotonically, every
   receiving site looks permanently glutted, and *every write-off is adjudicated
   unrescuable* — the analysis fails conservatively and silently, which is the worst
   way for it to fail because the output still looks like an answer. If Clinix's
   extract carries movements only, either periodic snapshots must be added or on-hand
   must be reconstructed from receipts minus issues, and the validation report must
   say which. This is a gate-criterion-level requirement, not a nice-to-have.
2. **A renderer** turning `run_report()` output into the client-presentable validation
   report: per-entity read/inserted/updated/rejected counts, rejects grouped by reason
   with representative examples, and an explicit *"what this data does not support"*
   section that feeds directly into A2.
3. **A `supply_chain` source mapping** for the pharmacy extract, using the existing
   `source_mapping` registry table.

### Done when

A synthetic pharmacy extract with deliberate defects (missing expiry dates, unparseable
dates, orphan site codes, duplicate natural keys) produces a validation report that
names every defect class, and a clean extract produces a clean report — both via
`dry_run`, with nothing written.

---

## Spec A2 — Generated capability and latency profile

**Owed at T+2.** Discovery deliverable 2. Declaration only today.

### Registry changes

On the object-type definition: `source_tier` (`0` pack-native / `1` required-external /
`2` degradable / `3` optional-enrichment) and, per binding, `latency_class`
(`realtime` / `intraday` / `daily` / `weekly` / `monthly`).

Alert-class dependencies are declared as data, per `SupplyChain_Pack_Spec_v0.2.md`
§3.1 — expiry-risk requires Inventory Position **plus Batch with expiry**; stock-out
projection requires Inventory Position plus Demand Signal or Forecast; and so on.

### Derivation, which is the whole point

Two rules, both machine-checked:

- **Enablement:** an alert class is available iff every object it depends on is bound.
- **Mode:** W1's operating mode is the **worst latency class among its Tier-1
  dependencies.**

The engine refuses to enable a workflow in a mode its bindings cannot support — a
startup error, not a week-three discovery.

### Output

A rendered profile listing, per alert class, enabled/disabled and the binding that
decides it; the derived operating mode and the binding that sets it; and, for each
disabled class, **the specific binding change that would enable it**. That last column
is what makes the profile a commercial artefact as well as a technical one: it names
the upgrade path in the client's own terms.

### Done when

Three synthetic binding sets — full, no-batch-expiry, monthly-inventory — produce three
correct profiles, and the no-batch-expiry set causes the expiry-risk class to be
refused rather than silently absent. The refusal is the feature.

### Contract note

A2 is what makes the gate criterion *"data supports the required alert classes"*
objective rather than a judgement call. It is also the artefact that makes a scope
adjustment at the gate a recorded fact instead of an argument.

---

## Spec B — Replay analysis

**Owed at T+3.** Discovery deliverable 5, and the anchor for the Tier 2 committed
range. **Zero prior art. Build this first despite its due date.**

### What it computes

Over 12 months of client history: for each unit of stock that was written off to
expiry, reconstruct the state of the network at the moment the platform *would have*
alerted, and decide whether a viable intervention existed then.

An intervention window is viable when, at alert time, all of:

- **Time** — days to expiry ≥ the transfer/consumption lead time for that site pair.
- **Demand** — another site's consumption rate over the remaining shelf life would have
  absorbed the quantity, net of that site's own stock.
- **Eligibility** — the item is transferable (cold-chain handling available at both
  ends, not already quarantined, not batch-recalled).

Output: **the fraction of last year's write-off value that had a viable intervention
window**, with the distribution behind it — by site pair, by item category, by days of
warning available.

### Why this shape

The committed range is expressed as a **fraction of the replay-identified
opportunity**, never as a free-standing rand figure (proposal, Phase 1). Replay
establishes that a window existed; execution is what converts it, which is exactly what
Tier 2 condition 1 (adherence) governs. Keeping the anchor visible keeps the
commitment defensible.

### It must also emit the Tier 2 condition-3 band

Condition 3 is *"observed alert volume falls within the band the replay analysis
estimated."* That band has to come from somewhere, and this is the somewhere. Replay
must output an **expected alert volume per week, with an upper and lower bound**,
derived from the historical rate of qualifying events. The proposal makes the band
two-sided and makes a below-band outcome *assessed* rather than auto-breached — so the
output needs enough resolution to support that assessment: volume by alert class, so a
collapse in one class can be distinguished from a uniform drop.

### Method discipline — structural prevention, then verification

The replay must use **only information available at simulated alert time** — no
lookahead. A replay that quietly uses end-of-year knowledge inflates the opportunity
and inflates the commitment built on it. This is the single largest correctness risk in
the module.

Perturbation testing catches lookahead that flows through *data values*, but can miss
leakage baked into **joins and schema** — an expiry date corrected retroactively in the
source, or a write-off record carrying information about when it was *entered* rather
than when it *occurred*. So structure prevents the class and the test verifies the
residual:

- **As-of semantics throughout.** Every feature is computed at simulated alert time via
  point-in-time joins.
- **Effective time and entry time are distinguished on every record** (`occurred_at` /
  `observed_at` vs `recorded_at`) wherever the extract allows, and the as-of filter
  requires **both** to precede alert time.
- Retrofitting as-of joins is a rewrite, which is why this is decided before the first
  line.

### Development dataset: synthetic with planted ground truth

B is built pre-signature and therefore cannot develop against the real extract.
Synthetic is the **correct** choice here, not the fallback, because it supplies
something real data never can: a **correctness oracle**.

The generator plants known rescuable expiries (redistribution window existed, matching
demand existed), known unrescuable ones, and known stock-out precursors. Replay's
**recall and precision against planted opportunities then become measurable properties
of the analysis itself**, and the lookahead perturbation test gets an unambiguous
pass/fail rather than a judgement.

This has a contractual job, not just an engineering one: **the Tier 2 range is set as a
fraction of replay opportunity net of the measured false-positive rate.** That is the
difference between a committed range with engineering behind it and one with optimism
behind it.

### Band confidence — B must state its own limits

**Open issue for the gate workshop, found on first run:** with weekly buckets the
empirical 10th percentile is frequently **zero** even when support is strong (68
events across a year still leaves most weeks quiet). A band whose floor is zero gives
Tier 2 condition 3 no working lower bound — "below band" can never trigger. That is
benign for the client and weak for us, so it should be a conscious choice rather than
an artefact: either aggregate the band monthly, or state it over the whole live window
rather than per week. Decide before the range is agreed, not after.

Per-alert-class weekly volume with two-sided bounds, but 12 months of history gives
some classes thin support: a class that would have fired 9 times all year has no
meaningful weekly band. B must be able to mark a class band **low-confidence** rather
than manufacture false precision. The gate workshop then decides whether low-confidence
classes sit inside Tier 2 condition 3 or are carried as report-only — the same
never-absorb-silently posture, applied to B's own limits.

### Done when

Run against synthetic 12-month histories with known-by-construction answers: a history
where every write-off was unavoidable returns ≈0%; one where every write-off had an
obvious neighbouring sink returns ≈100%; a mixed history returns the constructed
fraction within tolerance. Plus an explicit lookahead test — perturbing only
post-alert-time data must not change the result.

---

## Spec C — Alert queue and instruction workflow

**Owed within 5 working days of gate pass.** Largest build. Must be finished and
tested **before T+0**.

### Scope — Tier 1 verbatim, and nothing else

1. Alert queue live.
2. Every alert carries a concrete, executable recommendation — no alert without an
   action path.
3. Alerts raised within a defined window of each validated extract, per the operating
   mode in the capability profile.
4. Closure tracking; reviews and reports on the timeline dates.

**Not included** — fenced to the same ground as the proposal's own exclusions, so the
two documents cannot drift: no automated write-back into client systems; no dispatcher
or outbox daemon; no freight or telematics; no forecasting beyond reorder-point logic;
**no WhatsApp** (the proposal moved it to an option pending channel verification).

### Constraint 1 — the instruction record *is* the outbox record with a human executor

Not a slogan, a schema constraint. Automation swaps the executor, not the bookkeeping.

- **Same identity.** The instruction carries the `invocation_id` minted inside the
  mutation transaction at [engine.py:104](../../ontology_engine/engine.py#L104) — the
  same value the audit rows share, and the same value the outbox will later use as its
  idempotency key.
- **Same state machine shape.** Issued → closed, with closure carrying the three-state
  outcome plus reason code, mapping onto the `PENDING → DISPATCHED → CONFIRMED` shape
  in [cross-boundary-actions.md](cross-boundary-actions.md) §4. The human's closure
  *is* `CONFIRMED`.
- **Same audit posture.** Issuing an instruction is an action through the existing
  engine gate, with its audit row in the same transaction.

**This spec must be checked field-by-field against the cross-boundary note before a
line is written.** Designed this way, phase-2 automation is a new dispatcher against an
existing table. Designed as a standalone pilot tool, phase 2 opens with a migration —
and a migration of the very records the continuation proposal cites as evidence.

### Constraint 2 — closure UX is the highest-risk component, and the risk is not code

The executors are pharmacists and stock controllers, not software users. Instruction
adherence is now **contractually load-bearing** under Tier 2 condition 1. So adherence
measures willingness to close instructions at least as much as willingness to act on
them.

Required shape:

- **E-mail carries the instruction** — what, why, which sites, by when, the alert it
  resolves.
- **Closure is one click from that e-mail** to a minimal form: three buttons (executed
  as instructed / executed with variance / not executed), a reason-code dropdown drawn
  from the gate-workshop vocabulary, and one optional free-text field.
- **No login.** Signed, single-use links, expiring, scoped to one instruction.
- Mobile-first: it will be completed on a phone in a dispensary.

The failure mode this prevents is specific and expensive: heavier closure UX means
closures stop happening, adherence reads artificially low, and **Tier 2 condition 1
fails for UX reasons while presenting as a client-behaviour failure.** That is the one
misattribution the entire measurement design cannot absorb — it would void the
committed range on a false reading and poison the continuation sale at the same time.

Corollary: the free-text field is not decoration. Per the pack spec, controlled
vocabulary plus free text is what makes the variance log a dataset rather than
anecdotes, and the free text is mined at pilot end for the reason code we failed to
anticipate.

### Objects and actions

Both Alert and Task are **Tier 0 pack-native** — ordinary object types plus actions on
an engine that already works. No new engine mechanism is required.

- `Alert` — class, severity, state, `raised_on` (polymorphic soft ref, per the
  governance store convention), raised-at, resolving task.
- `Instruction` (Task) — number, alert ref, owner, SLA, issued-at, `invocation_id`,
  closure outcome, reason code, free text, closed-at, closed-by.
- Actions: `raise_alert`, `issue_instruction`, `close_instruction`,
  `acknowledge_alert` — each typed, permissioned, audited through the existing gate.

### Surfaces

- **Queue view** — extend `runtime/console.html` (420 lines, already a working read
  surface) rather than starting a new app.
- **Closure endpoint** — signed-link handler in `runtime/app.py`, the only unauthenticated
  route in the system and therefore the one place worth a focused security test:
  single-use, expiring, scoped, non-enumerable.
- **E-mail** — SMTP, plain. No provider dependency, no verification lead time.

### Done when

An end-to-end run on synthetic data: extract lands → alerts raise per the capability
profile → instructions issue by e-mail → closure links complete all three outcomes →
the instruction log yields adherence, time-to-resolution, and expiry-risk-value-actioned
without hand assembly. Plus: a signed link cannot be replayed, cannot be guessed, and
expires.

---

## Sequencing

Due-date order is A → B → C. **Build order should be B → A2 → C → A1**, because:

- **B first** — zero prior art, and the Tier 2 range depends on it. If replay says the
  opportunity is thin, that changes the committed range, the pricing conversation, and
  possibly whether to sign this shape of deal at all. Everything downstream is cheaper
  to know early.
- **A2 second** — small, and it gates B's presentation as well as the gate criterion.
- **C third** — largest, but the best understood, and it has the most existing
  scaffolding to lean on.
- **A1 last** — mostly packaging over working code, and the least likely to surprise.

**Nothing here is client-specific, so all of it can be built before signature — and C
must be.**
