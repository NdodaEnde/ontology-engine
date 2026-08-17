# Supply Chain Pack — Ontology & Workflow Specification v0.2

**Progno Labs** · August 2026 · internal working draft
Supersedes *MedicData_SupplyChain_VerticalPack_Spec_v0.1.docx*
First binding: hospital pharmacy and theatre stock (Clinix)

---

## 0. What changed from v0.1, and why

v0.1 specified a horizontal supply-chain platform across retail, FMCG, pharma
distribution and public health, with 15 object types and three workflows. It was
a good ontology attached to an unbuildable go-to-market. v0.2 keeps the ontology
and fixes everything around it.

| # | Change | Reason |
|---|---|---|
| 1 | Brand corrected to **Progno Labs** throughout. | v0.1 said MedicData; brand changed 2026-08-10. |
| 2 | **Reuse claim corrected.** v0.1 claimed "~70% of pack primitives already exist in production-adjacent form." | What exists is the **engine** (registry, generated schema, read API, action engine, LLM bridge) and two packs running on it unchanged. Telematics ingestion is a *capability* in the fleet work, **not a binding into this pack** — the freight layer is zero code today. The corrected line is true and sells better: *"telematics ingestion is proven in our fleet vertical and gets bound into `supply_chain` when the freight layer is funded."* |
| 3 | **Pack renamed and re-homed.** Not a standalone vertical, not `pharmacy_supply`. It is **`supply_chain`**, depending on a new shared **`common`** pack, bound alongside **`healthcare`** at the client instance. | The ten core objects are general inventory/replenishment, not pharmacy-specific. Naming it for the first buyer forces a rename-with-migration or a duplicate pack the moment a distributor or PBH buys the same objects. |
| 4 | **Energy Window / Disruption Event moved out** of this pack into `packs/common`. | Cross-vertical (City Power outage response, ERWAT pump scheduling, transit headway). Mechanism (time-bounded links, interval-overlap queries) goes to core; content goes to `common`. Core must never carry grid-domain semantics. |
| 5 | **Source tier + latency class declared per object** (§3), in the registry rather than in prose. | The single most common cause of pilot failure is discovering in week three that the control tower cannot be real-time because inventory arrives monthly. Declared and machine-checked, it is a startup error instead. |
| 6 | **Compensability declared per action** (§5); verifiability declared per binding. | Every action writes into a system we do not own. See [`docs/design/cross-boundary-actions.md`](../design/cross-boundary-actions.md). |
| 7 | **Pilot scope reduced to W1, one corridor, CSV/SFTP, recommend-and-instruct.** | Automated write-back into a client ERP is not a pilot-scope problem. Deferring it costs nothing the pilot needs and removes the largest delivery risk. |
| 8 | **W2 and W3 relabelled** from "expansion phases" to separate products on the same ontology. | Forecasting and network-twin simulation are each a product. Calling them phases understates them and invites unfunded scope. |
| 9 | **Buyer order inverted; TAM figure removed** from anything buyer-facing. | Retail chains run entrenched stacks and are unreachable direct. The buyer-facing number is the client's own expiry write-off line, not a sector top-down. |

**Object count note.** The earlier working figure was ten pack objects. It is
**eleven**: `Shipment` is restored at Tier 2. Without it, an in-flight
reallocation is indistinguishable from one not yet started, which breaks
time-to-resolution — a pilot metric. It carries no telematics in the pilot and
degrades to dispatch-note timestamps. `Vehicle/Asset` and `Route` remain deferred
to the freight layer.

---

## 1. Pack structure and dependencies

```
ontology_engine/          mechanism only — time-bounded links, interval overlap.
                          No domain semantics. Never grid state, never NAPPI.
        │
        ├── packs/common          Energy Window, Disruption Event, `impacts`.
        │        │                Shared across every vertical.
        │        ▼
        ├── packs/supply_chain    this document. Depends on common.
        │
        └── packs/healthcare      NAPPI resolution, GDP batch/recall, POPIA.
                                  Existing, unchanged.

Clinix instance binds:  common + supply_chain + healthcare
```

**Versioning posture for `common`, fixed before the first dependent ships:**
`common` is **append-only until further notice**. Breaking changes require a major
version and simultaneous migration of every dependent. Without this, `common`
changes under four dependents and nobody owns the blast radius.

**Pre-binding test (risk register item 1).** Before the Clinix instance binds, run
resolution-order and version-compatibility against a **synthetic tenant** binding
all three packs. This is the only genuinely new machinery in the client instance,
and an afternoon's work converts it from a known unknown to a tested path.

**Commercial framing note.** Registry truth and buyer-facing framing may differ in
emphasis, but never in fact. Specifically: **do not describe this as an extension of
SurgiScan.** SurgiScan is an occupational-health examination platform, it is not
deployed at Clinix, and Clinix is a prospect rather than a client — the phrase
"the existing SurgiScan/Clinix relationship" in the v0.1 one-pager is not a
deployment. The pilot is a first engagement and is strong enough stated as one. The
general rule the pack applies to itself applies here too: what we say we have, we
can demonstrate.

---

## 2. Source tiers and latency classes

The two declarations that gate everything else.

### 2.1 Source tiers

| Tier | Name | Meaning |
|---|---|---|
| **0** | pack-native | The pack *is* the system of record. Always exists, no client dependency, no binding. |
| **1** | required external | If the client cannot produce it, there is no pack. Full stop. |
| **2** | degradable | Available at several fidelities; the pack works at any of them, but the fidelity chosen sets the latency class of everything built on it. |
| **3** | optional enrichment | Absence narrows the *contextualise* step and nothing else. |

v0.1's source column conflated two kinds of provenance, listing "Pack rules/ML"
for Alert alongside "WMS" for Inventory Position as if they were the same kind of
fact. They are not: one is born inside the platform, the other is a dependency
that can fail to arrive.

### 2.2 Latency classes

| Class | Binding fidelity | What W1 becomes |
|---|---|---|
| `realtime` | event stream / webhook | Live control tower. |
| `intraday` | polled ≤ 4h | Near-live queue; alerts age by up to a shift. |
| `daily` | nightly batch | Daily stock-out projector. |
| `weekly` | weekly extract | Weekly replenishment review. |
| `monthly` | monthly extract | Retrospective exception report. Not a control tower. |

**The derivation rule, and the reason this is in the registry:**

> **W1's mode is the worst latency class among the Tier-1 dependencies that
> actually pace it.**

**Correction, found while building the derivation:** the first draft of this rule
read "the worst latency class among its Tier-1 dependencies", which is wrong. It
conflates *required-ness* with *tempo-setting*. An item master is Tier-1 — there is
no pack without one — and is refreshed monthly in most hospital groups, but master
data is slow-changing by nature and its refresh cadence says nothing about how
quickly an alert can fire. Under the original rule, a perfectly healthy weekly queue
would be reported to the client as MONTHLY — *"retrospective exception report, not a
control tower"* — because a reference table is monthly. Bindings therefore carry a
`paces` flag alongside `latency`: latency says how fresh a feed is, pacing says
whether that freshness bounds the workflow's tempo.

**Open question for v0.3:** should Tier-2 dependencies pace? A stock-out projection
is arguably only as timely as its slowest input, including a degradable demand feed.
The rule above deliberately keeps Tier-1-only for now; changing it would silently
alter every derived mode, so it needs a decision rather than a drift.

The engine refuses to enable a workflow in a mode its bindings cannot support —
*"W1 real-time mode refused: Inventory Position is bound at `monthly`"* — as a
startup error, not a week-three discovery.

Two things fall out of this at no extra cost. The **generated latency profile** is
a sales artefact: walking a CIO through their own instance's derived profile is a
credibility move no hand-filled table matches. And it pre-writes the
variation-order conversation — when they ask why the control tower is not live,
the answer names the exact binding to upgrade and what upgrading unlocks.

---

## 3. Object types

Eleven in `supply_chain`, two inherited from `common`. Properties are indicative;
full schemas land in v0.3 after first client system binding.

### Tier 0 — pack-native (no client dependency)

| Object | Role | Notes |
|---|---|---|
| **Alert** | System-generated condition instance — projected stock-out, expiry risk, cold-chain breach, late movement, supplier OTIF degradation. Carries severity and state. | Born in the pack. Also the home for engine self-monitoring: an outbox row stuck in `UNKNOWN` beyond SLA raises one of these (see cross-boundary note §5). |
| **Task** | Assigned action arising from an Alert, with owner, SLA, and **three-state closure** (§6.3). | In pilot mode the Task *is* the issued instruction. |
| **Forecast** | Predicted demand per SKU-Site over a horizon, with model version and confidence band. | Tier 0 by construction, but note it *consumes* Tier 1/2 inputs — a forecast over a monthly extract is a monthly forecast. |

### Tier 1 — required external (no pack without these)

| Object | Role | Typical source | Degradation |
|---|---|---|---|
| **SKU / Product** | Atomic unit of demand. Pack size, shelf life, cold-chain flag, NAPPI code, category. | ERP item master; NAPPI file via `healthcare` | None — this is a master-data extract or there is no pack. |
| **Site** | Any node holding or moving stock: DC, store, depot, hospital pharmacy, theatre store, clinic. Geo, capacity, energy profile. | Facility register, ERP | None. |
| **Inventory Position** | Quantity of a SKU at a Site at a point in time, with batch, expiry, status (available / reserved / quarantined / expired). | WMS, pharmacy stock system | **This is the object whose latency sets W1's mode.** |

### Tier 2 — degradable

| Object | Role | Fidelity ladder (high → low) | What is lost at the bottom |
|---|---|---|---|
| **Batch / Lot** | Manufacturing batch with expiry and recall status. | Per-position batch+expiry → aggregate expiry buckets → none | **Expiry-risk alerts are impossible without batch-level expiry.** Since expiry write-off value is a pilot metric, this binding is *effectively Tier 1 for the Clinix pilot* — see §3.1. |
| **Purchase Order** | Commitment to a Supplier for SKUs into a Site; promised date, price, tender ref. | Live ERP procurement feed → weekly open-PO extract → none | Expedite recommendations degrade to "order more", losing the in-flight picture. |
| **Supplier** | Manufacturer, importer, wholesaler. Lead-time distribution, OTIF history, contract linkage. | Transactional receipt history → vendor master only → none | OTIF-degradation alerts disappear; lead times fall back to a default. |
| **Customer Order / Demand Signal** | Requisition, dispensing volume, theatre case schedule, or POS sell-through. | Line-level dispensing → daily aggregate → issue history as proxy | Forecast confidence bands widen; stock-out projection gets coarser. |
| **Shipment** | Physical movement of stock between Sites or from a Supplier. | Live telematics + temperature trace → dispatch/receipt timestamps → inferred from position deltas | At the bottom, in-transit is indistinguishable from not-started; **time-to-resolution becomes unmeasurable**. Pilot binds the middle rung. |

### Tier 2/3 — inherited from `packs/common`

| Object | Tier | Role | Fidelity ladder |
|---|---|---|---|
| **Energy Window** | 2 | Scheduled or actual power availability at a Site (stage, start, end, backup status). First-class object, not an attribute — it gates cold chain and throughput. | Site generator/BMS telemetry → utility schedule by area → none |
| **Disruption Event** | 3 | Exogenous event degrading flow: outage block, rail/port failure, protest, road closure, weather. | Curated feeds → manual entry → absent |

### Deferred to the freight layer (not in v0.2)

**Vehicle / Asset**, **Route**. Built when a 3PL, distributor, or second hospital
group funds them. Zero code today — stated plainly because a freight buyer will ask.

### 3.1 Tier is per (object, workflow), not per object

`Batch` is Tier 2 in the pack and Tier 1 for this pilot, because the pilot commits
to an expiry-write-off metric. Rather than argue the label, the registry declares
what each **alert class** depends on, and the pre-flight check reports which alert
classes a given binding set enables:

| Alert class | Requires |
|---|---|
| Projected stock-out | Inventory Position, Demand Signal *or* Forecast |
| Expiry risk | Inventory Position **+ Batch with expiry** |
| Supplier OTIF degradation | Purchase Order + Supplier receipt history |
| Late movement | Shipment at dispatch-timestamp fidelity or better |
| Energy-gated cold chain | Inventory Position (cold-chain SKUs) + Energy Window |

This is the honest version of "what do we get for what we give you", and it is
generated, not asserted.

---

## 4. Link types

Unchanged from v0.1 except for provenance of `impacts`.

| Link | From → To | Purpose |
|---|---|---|
| `stocked_at` | SKU → Site | Inventory relationship, via Inventory Position. |
| `supplied_by` | SKU → Supplier | Approved supply relationships. |
| `replenishes` | Site → Site | Network topology: store-to-theatre, central-to-pharmacy, depot-to-clinic. |
| `belongs_to_batch` | Inventory Position → Batch | Expiry and recall traceability. |
| `substitutes_for` | SKU → SKU | Approved alternates — generic equivalence validated by `healthcare`. |
| `fulfils` | Shipment → PO / Order | Ties movement to commercial demand. |
| `forecast_for` | Forecast → SKU + Site | Demand plan attachment. |
| `raised_on` | Alert → any object | Every alert anchored to what triggered it. |
| `resolves` | Task → Alert | Closes the loop; feeds measurement. |
| **`impacts`** | Energy Window / Disruption Event → Site / Shipment | **Provided by `common`.** The interval-overlap mechanism lives in core; the energy semantics live in `common`. |
| `carried_by`, `travels_on` | — | Deferred with the freight layer. |

---

## 5. Action types

Every action is typed, permissioned, and logged against the objects it touches
through the existing engine gate. What v0.2 adds is the **cross-boundary
declaration**: because these all write into systems we do not own, each declares
compensability, and each *binding* declares verifiability. The dispatch strategy
is derived from the pair, not chosen. See
[`docs/design/cross-boundary-actions.md`](../design/cross-boundary-actions.md) §3.

| Action | Effect | Compensability | In pilot? |
|---|---|---|---|
| **Reallocate stock** | Move Inventory Position between Sites (inter-pharmacy transfer, store-to-theatre). | `compensatable` — reverse transfer | ✅ as instruction |
| **Dispatch task** | Assign a Task to an owner with SLA. | `compensatable` — reassign/cancel | ✅ native (Tier 0) |
| **Acknowledge / close alert** | State transition with three-state outcome capture. | `compensatable` | ✅ native |
| **Adjust forecast / safety stock** | Human override with reason code. | `compensatable` — pack parameter store, ours | ✅ native |
| **Trigger substitution** | Offer approved alternate SKU; equivalence validated by `healthcare`. | `compensatable` | ✅ as instruction |
| **Expedite movement** | Change priority or source on an in-flight Shipment. | `semi_compensatable` | ✅ as instruction |
| **Raise / amend purchase order** | Create or adjust a PO against an approved Supplier. | `semi_compensatable` — cancellable while uncollected | ⚠️ instruction only, never automated in pilot |
| **Quarantine / release batch** | Block or release a Batch on quality, recall, or cold-chain breach. | `not_compensatable` | ⚠️ **synchronous confirm-or-fail with mandated human fallback, always.** Regulatory. Never fire-and-reconcile, in pilot or after. |
| **Pre-position for energy window** | Advance picking, pre-cool, shift dispatch ahead of a scheduled outage. | `compensatable` | ✅ as instruction (needs `common`) |

**Design rule retained from v0.1, and it is the right one:** an Alert with no
attached action path is a design defect, not a feature.

---

## 6. Workflows

### 6.1 W1 — Network Control Tower *(the pilot; the only funded workflow)*

Detect → contextualise → decide → dispatch, with an **alert queue as the primary
interface, not a dashboard**.

- **Detect.** Rules raise Alerts per the classes in §3.1, at the latency the
  bindings permit.
- **Contextualise.** Each Alert resolves through links to everything it touches:
  which theatres or wards the at-risk pharmacy serves, which Sites hold cover
  stock, which approved substitutes exist, which Energy Window or Disruption Event
  is upstream.
- **Decide.** Ranked options with service and cost impact, each mapped to a typed
  action from §5.
- **Dispatch.** In pilot mode this issues a **signed, numbered instruction** and
  spawns a Task with owner and SLA. Closure updates the ontology and the
  measurement base.

### 6.2 Not in the pilot

- **W2 — Demand Forecasting and Replenishment.** A separate product on this
  ontology. Human overrides captured as data so the model-vs-planner gap is itself
  measurable.
- **W3 — Disruption Simulation on the Network Twin.** A separate product. Scenario
  propagation through links; outputs saved as comparable, auditable artefacts.

Neither is an "expansion phase". Each is scoped and priced on its own.

### 6.3 Recommend-and-instruct: the pilot's execution model

**The platform recommends and instructs; the client's team executes; every
instruction is tracked to closure with variance captured.** Stated plainly to the
buyer, not hidden — it is the correct maturity sequence and it removes the largest
delivery risk from a fixed-fee pilot.

Closure is **three-state**, never binary:

| Outcome | Captured |
|---|---|
| `executed_as_instructed` | — |
| `executed_with_variance` | reason code (controlled vocabulary) + what changed (free text) |
| `not_executed` | reason code (controlled vocabulary) + why (free text) |

Controlled vocabulary **plus** free text, never free text alone — otherwise the
variance log is anecdotes rather than a dataset, and the phase-2 argument ("83%
executed as instructed; here are the three systematic variance reasons") cannot be
computed. The free text is what we mine at pilot end to find the reason code we
failed to anticipate.

Two things depend on this and neither can be backfilled: the **measured delta** (a
fixed-fee measured pilot in which people quietly improvised is measuring the wrong
intervention) and the **phase-2 training set**.

### 6.4 The pilot is the test harness for phase-2

Verification needs only a **read** path into the client's systems, and read access
is far easier to negotiate than write access — faster security review, no change
control, nothing at risk. So every human-executed instruction can be reconciled
exactly as an automated one would be: *the human says they executed it; does the
target system agree?*

The symmetry is the phase-2 sales argument in miniature: **the issued instruction
is the outbox record, and the human's closure is `CONFIRMED`. Automation swaps the
executor, not the bookkeeping.** By pilot end we have empirical verifiability per
connector, observed failure modes on the client's real systems, and a phase-2 quote
priced off facts instead of a guess.

---

## 7. Pilot definition

| | |
|---|---|
| **Scope** | W1 only, one corridor (central pharmacy → theatre stores + ward pharmacies at one hospital). |
| **Ingestion** | CSV / SFTP. No ERP integration project. |
| **Execution** | Recommend-and-instruct (§6.3). No automated write-back. |
| **Commercial** | Fixed fee, R350k–R500k band, **anchored at R450k**. Converts to annual platform licence plus per-site fees on measured results. |
| **Metric set** | Expiry write-off value · theatre stock-out incidence · time-to-resolution · instruction adherence rate. |
| **Baseline** | Defined and agreed **before go-live**, per claims discipline (§8). |

### 7.1 Client obligations (named, dated — not implied)

The most common cause of pilot schedule slip is a client-side data deliverable
with no owner. These belong in the proposal with a name and a date against each:

1. **Pharmacy stock extract** — monthly minimum, **weekly strongly preferred**;
   named owner, first delivery date. *This single item sets W1's mode (§2.2) and is
   the top schedule risk.*
2. **Read access for reconciliation** (§6.4) — read-only, no write.
3. **Named Task owners** — a pharmacy manager or stock controller per Site, with
   authority to execute instructions.
4. **Baseline sign-off** before go-live.
5. **SKU master and Site register** — Tier 1; without these there is no pilot.

### 7.2 Risk register

| Risk | Mitigation |
|---|---|
| Client extract late or lower fidelity than promised | Named owner + date in the proposal; latency profile regenerates and the mode downgrade is visible and explainable rather than a surprise. |
| Inter-pack dependency machinery load-bearing at first paying client | Synthetic-tenant test of resolution order + version compatibility before binding (§1). |
| Humans improvise instead of executing instructions | Three-state closure with controlled vocabulary (§6.3) — variance becomes data instead of noise. |
| Buyer expects a live control tower from a monthly extract | Latency profile presented at binding, before go-live, with the upgrade path named. |
| Quarantine/release used casually | Declared `not_compensatable`; synchronous confirm-or-fail with a mandated human fallback, permanently out of automation scope. |

---

## 8. Claims discipline

Unchanged from v0.1 and still correct: **no outcome promises ahead of a measured
pilot.** External reference results may be cited as reported by their vendors or
integrators, clearly attributed, never as Progno Labs commitments. Every pilot
defines its baseline and measurement protocol before go-live. Expansion cases are
built only on measured pilot deltas.

**v0.2 extends the discipline from outcomes to capability**, because v0.1 was
scrupulous about the first and loose about the second — which is internally
inconsistent and is the claim most likely to be tested in a technical review. What
we say we have, we can demonstrate on a laptop in ten minutes. What is capability
elsewhere in the business but not bound into this pack is described exactly that
way. The freight layer is zero code today.

---

## 9. Open items for v0.3

1. Full property schemas per object type, after first client system binding.
2. Controlled vocabulary for variance reason codes — seed list from the Clinix
   pharmacy team, revised at pilot end from the free-text field.
3. Returns and reverse logistics; recall workflow detail against GDP (`healthcare`).
4. Multi-echelon safety stock: build vs integrate — a W2 question, not a pilot one.
5. Freight layer object definitions, held until funded.
6. Cisco alignment: sensor ingestion points and telemetry join. Stronger as a
   platform claim now that grid state lives in `common` — *"every vertical inherits
   grid state from the shared layer"* is architecture; a pack feature is a bullet.
