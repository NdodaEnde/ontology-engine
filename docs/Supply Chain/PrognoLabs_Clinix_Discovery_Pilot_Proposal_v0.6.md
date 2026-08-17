# Pharmacy Supply & Theatre Stock

**Discovery & Pilot proposal for Clinix Health Group**
Progno Labs · v0.6 · August 2026

---

## The problem

Hospital pharmacy networks routinely carry stock-outs and expiry write-offs at the
same time, on the same formulary — a coordination problem across sites, orders, and
theatre schedules, not a capacity problem. It is measurable from data your pharmacy
systems already produce, and it sits directly on your cost lines: expired stock
written off, emergency buy-outs at premium prices, theatre delays from missing items.

## How this engagement is structured

One 8-week engagement, two phases, separately priced, with an explicit gate between
them. **Discovery** (2–4 weeks) binds your data, builds your baseline, and defines the
pilot's expected outcomes. The **Pilot** runs live in the remainder of the envelope —
4 to 6 weeks — and proceeds only if Discovery passes the agreed gate criteria, so you
commit knowing exactly what your data supports and exactly what will be measured.
Neither phase obliges you to the next. Final pilot report: week 8 from first data.

The envelope creates a shared incentive worth stating plainly: Discovery's pace is set
largely by how quickly the data extract and historical records arrive (client
obligations 1 and 4). Every week Discovery finishes early is a week of live operation
you gain — prompt delivery on your side converts directly into a longer measured pilot
and a stronger evidence base for the results.

One protection in both directions: **the pilot never runs shorter than 4 live weeks.**
If client-side delays push Discovery past week 4, the envelope extends rather than the
pilot compressing — the measurement window is never sacrificed to the calendar. An
envelope extension under this clause carries no change in fees for either party.

## Phase 1 — Discovery (2–4 weeks, fixed fee R150,000)

We stand up a pharmacy supply intelligence layer alongside your existing pharmacy
systems — it reads from them and changes nothing in them. Discovery ingests a
scheduled extract from those systems and produces five deliverables, each of
standalone value whether or not the pilot proceeds:

1. **Validated data binding** — the extract specification, secure transfer channel,
   and a validation report stating exactly what your data does and does not support.
2. **Generated capability & latency profile** — which alert classes your bindings
   unlock (batch-level expiry dates unlock expiry-risk alerts; extract frequency sets
   same-day vs. weekly operation), produced mechanically from the actual feeds: a
   matter of record rather than interpretation.
3. **Baseline report** — 12 months of expiry write-off value and stock-out incidence
   per pilot site, constructed from your historical records and signed off with your
   pilot owner.
4. **Pilot design with defined expected outcomes** — the alert classes to run, the
   interventions in scope, quantified expected-outcome ranges, and the gate decision.
5. **Replay analysis** — from your 12 months of history, we compute retrospectively
   what fraction of last year's write-offs had a viable intervention window (time
   remaining before expiry, matching demand at another site) at the moment the
   platform would have alerted. This number, measured from your own data, is the basis
   of the committed outcome range — not our judgement, and not someone else's case
   study.

**The committed range is expressed as a fraction of the replay-identified
opportunity**, not as a free-standing rand figure. The replay analysis establishes
that an intervention window existed; converting it depends on execution, which is why
the conditions in Tier 2 below exist. Anchoring the commitment to the measurement that
justifies it keeps the arithmetic visible to both parties throughout.

### The gate — agreed in Discovery, applied before any pilot commitment

The pilot proceeds only if all criteria pass. Where a criterion fails, we say so and
either adjust scope before baseline or stop — never absorb it silently.

- Data supports the required alert classes (batch-level expiry dates present for the
  expiry-risk class).
- Baseline is constructible from the historical records provided.
- Expected outcomes are agreed and quantified between Progno Labs and the pilot owner,
  grounded in the replay analysis.
- Named pilot owner and 2–4 designated executors are confirmed and available.

## Phase 2 — Pilot (4–6 weeks live, fixed fee R300,000, on gate pass)

A monitored alert queue runs across the pilot site's pharmacy and theatre stock —
projected stock-outs, expiry-risk concentrations, reorder anomalies, redistribution
opportunities — each alert carrying a concrete, ranked recommendation.

**How actions work, stated plainly:** the platform recommends and instructs; your team
executes in your own systems. Every instruction is numbered, assigned to an owner, and
tracked to closure with a three-state outcome — executed as instructed, executed with
variance (what changed), or not executed (why). Nothing writes into your systems
automatically in this pilot. The instruction-and-closure log is itself a deliverable:
it is how results are measured, and it is the evidence base for any later automation
decision — which remains entirely yours.

## What is measured, and when — the honest structure

A short pilot is measured on **leading indicators** — value directly attributable to
actions taken during the pilot. The lagging commercial lines (write-off value,
stock-out incidence against baseline) move on procurement cycles longer than any pilot
window; they are measured in the continuation phase, against the Discovery baseline.
We state this up front because it is true, and because it is why every number we
report is defensible.

### Pilot metrics — leading indicators, directly attributable

| Metric | Definition |
|---|---|
| **Expiry-risk value actioned** | Rand value of at-risk stock identified and redistributed, consumed, or returned before expiry, per instruction log |
| **Stock-out interventions** | Alerts resolved before the projected stock-out occurred (count, and buy-out cost avoided where computable) |
| **Time-to-resolution** | Alert raised → instruction closed, per alert class |
| **Instruction adherence** | Share of instructions executed as issued, with variance reasons coded — validates that results reflect the recommendations |

### Continuation metrics — lagging commercial change vs. Discovery baseline

Expiry write-off value and stock-out incidence, reported as measured change against
the 12-month baseline, over a window long enough for the change to be honestly
attributable. Proposed only on pilot results — not before.

## Timeline — 8-week envelope from T+0

| Milestone | Target | Latest |
|---|---|---|
| Signature; extract specification issued | Week 0 | — |
| **T+0: first validated extract received — the 8-week clock starts here** | — | — |
| Discovery: binding, validation report, capability profile | T+1 | T+2 |
| Discovery: baseline report, replay analysis, pilot design delivered | T+2 | T+3 |
| Gate decision with pilot owner; pilot live within 5 working days of pass | T+2 | T+4 |
| Mid-pilot measured review | T+5 | T+6 |
| Final pilot report; continuation proposal only if supported by results | T+8 | T+8 |

On the target path, the pilot design is delivered for agreement at the start of week 2
and the gate workshop is held at the end of it. The **Target** column is the
prompt-delivery path: Discovery in 2 weeks, 6 live pilot weeks. The **Latest** column
is the guarded path: Discovery at its 4-week maximum, 4 live pilot weeks — the floor.
All week numbers run from T+0, the date the first validated extract is received: the
clock does not start against a dependency neither of us controls until it is actually
in place.

## Commercial terms

| Item | Fee (excl. VAT) | Payable |
|---|---|---|
| Discovery (2–4 weeks) | R150,000 | On signature |
| Pilot (4–6 weeks live) | R300,000 | 50% on gate pass; 50% on final report |
| Additional site — Discovery component | `[R50,000 — to confirm]` | On binding of that site |
| Additional site — Pilot component | `[R100,000 — to confirm]` | With the pilot schedule above |

The additional-site fee is split because a second site needs both its own Discovery
work (extract binding, validation, and a site-specific baseline — the extract
specification and transfer channel are already in place, so this is the smaller half)
and its own live operation. A site may be added for Discovery alone.

**Discovery stands alone.** If the gate is not passed or you elect not to proceed, you
keep the validation report, capability profile, baseline, and replay analysis —
deliverables with standalone value. No pilot obligation arises from Discovery.

**Start-date protection.** If the first validated extract is not received within 6
weeks of signature, the schedule shifts accordingly; beyond 12 weeks, fees and term are
revisited by agreement before work continues.

**Continuation.** On pilot completion, continuation converts to an annual platform
licence plus per-site fee, proposed against measured results — not before. **No licence
obligation arises from the pilot itself.**

**Not included, by design:** automated write-back into your systems; freight and
telematics tracking; demand forecasting beyond reorder-point logic; WhatsApp task
delivery (available as an option once channel verification completes). Each is a
defined later phase, priced only on measured pilot results.

## What we commit to — two tiers

A passed gate changes what we are willing to undertake. Our commitments divide into
what we control fully, committed without condition, and the outcome itself, committed
against the three conditions the outcome actually depends on — stated here so that
neither party discovers them in the final report.

### Tier 1 — unconditional service commitments (Progno Labs controls these)

- Alert queue live within **5 working days of gate pass**.
- Every alert carries a concrete, executable recommendation — no alert is raised
  without an action path.
- Alerts raised within a defined window of each validated extract, per the operating
  mode in the capability profile.
- Reviews and reports delivered on the dates in the timeline.

### Tier 2 — conditional outcome commitment

The quantified outcome range agreed at the gate (grounded in the replay analysis)
stands as a commitment, provided three conditions hold through the live window:

1. **Instruction adherence** at or above the threshold agreed at the gate — the
   platform recommends; the outcome requires your team to execute.
2. **Extracts continue arriving at the bound frequency** — the queue cannot see what it
   is not fed.
3. **Observed alert volume falls within the band the replay analysis estimated** —
   protecting both parties against an atypical window (a recall, a supplier failure, a
   demand shock). The band is two-sided, and a *below-band* outcome is assessed rather
   than treated automatically as a breach: reduced alert volume may reflect the
   intervention working, and that reading favours the pilot's results, not our defence.

**All three conditions are measured and reported at the mid-pilot review**, with
written notice if any is trending out of band. Conditions surface in flight, where they
can still be corrected — never for the first time in the final report.

**Measurement of the committed range** is made from the instruction log and the
Discovery baseline, on the method agreed and recorded at the gate. Both parties work
from the same computation.

**Remedy.** If the committed range is missed with all three conditions held, the pilot
is extended at no charge until the range is met or by 4 additional weeks, whichever
comes first. **This extension is the entire remedy: no fee adjustment, credit, or
refund arises from it**, and the fees already paid stand. If a condition fails, results
are still reported exactly as measured, with an attribution analysis showing which
condition broke and what that implies — never absorbed silently.

## Data handling and residency

Your data is held in a **dedicated database, physically isolated from every other
client** — separation is structural, not a permission setting. Hosting is in South
Africa (AWS af-south-1). The extract specification requires **no patient-identifying
data**: dispensing is supplied aggregated to site and day, and no patient identifiers,
names, or file numbers are requested or accepted. The specification is issued for your
information officer's review before any transfer takes place (client obligation 6).

## Claims discipline

**Our standard: no outcome is promised ahead of measurement — and after measurement,
commitments are made only on measured ground.** That is exactly the structure above:
Discovery measures your history (the replay analysis), the gate converts that
measurement into a committed range with stated conditions, and the final report traces
every number to the Discovery baseline and the instruction log. Results reported from
comparable international deployments are cited, where used, as reported by their
vendors or integrators, and are not commitments by Progno Labs.

---

# Annex — Mutual Obligations

## Client obligations (schedule-critical)

The single most common cause of delay is the data extract. It is therefore named
first, with an owner and a date, and **T+0 starts only when it is received and
validated.**

| # | Obligation | Owner (Clinix) | Due |
|---|---|---|---|
| 1 | **Pharmacy system extract** — stock on hand with batch numbers and expiry dates, purchase orders, receipts, issues/dispensing, write-offs, per pilot site. Weekly preferred; **frequency sets the alert queue's operating mode.** | `[Pharmacy systems owner]` | `[Date]` |
| 2 | Pilot site confirmed, with pharmacy and theatre stock locations enumerated. | `[Pilot sponsor]` | `[Date]` |
| 3 | Named pilot owner with authority to receive and route instructions, plus 2–4 designated executors per site, **briefed and available from the gate date.** | `[Pilot sponsor]` | `[Date]` |
| 4 | Historical data for baselining — minimum 12 months of write-off and buy-out records per pilot site. | `[Pharmacy systems owner]` | `[Date]` |
| 5 | Gate workshop attendance and sign-off on pilot design, instruction vocabulary, and variance reason codes (½ day). | `[Pilot owner]` | `[Date]` |
| 6 | POPIA / information-security review of the extract specification. | `[Information officer]` | `[Date]` |

## Progno Labs obligations

| # | Obligation | Target | Latest |
|---|---|---|---|
| 1 | Extract specification document and secure transfer channel | On signature | On signature |
| 2 | Data binding, validation report, and generated capability/latency profile | T+1 | T+2 |
| 3 | Baseline report, replay analysis, and pilot design (committed outcome range and conditions quantified) delivered for agreement | T+2 | T+3 |
| 4 | Gate decision recorded with pilot owner; scope adjustments, if any, stated in the capability profile | T+2 | T+4 |
| 5 | Alert queue live; instruction workflow operating with e-mail delivery and closure tracking | Within 5 working days of gate pass | Within 5 working days of gate pass |
| 6 | Mid-pilot measured review against pilot metrics, including all three Tier 2 conditions | T+5 | T+6 |
| 7 | Final pilot report: leading-indicator results, adherence and variance analysis, and — only if supported by results — a priced continuation proposal | T+8 | T+8 |

Baseline sign-off and the gate precede go-live. This ordering is deliberate: it is the
reason no result in the final report can be reconstructed after the fact, and the
reason you commit to the pilot knowing what your data supports.

## Schedule risks, stated up front

**Extract delivery (obligation 1) is the top schedule risk**, the item that sets the
system's operating mode, and the item that sets how much pilot you get. The 8-week
envelope is fixed; Discovery consumes its front. Prompt, clean extract delivery means
Discovery closes at 2 weeks and the pilot runs 6 — delay narrows the pilot toward its
4-week floor, and client-side delay beyond week 4 extends the envelope rather than
compressing the pilot further. Weekly extracts run a same-week queue; monthly extracts
run a review cadence; the choice is Clinix's and is recorded in the capability profile.

**Batch-level expiry dates are a gate criterion.** If the pilot site's system cannot
produce them, scope is adjusted at the gate and noted in the profile — before any pilot
commitment, not after.

**Instruction execution depends on the designated executors** (obligation 3). In a 4–6
week live window there is no slack for a slow start: executors must be briefed and
available from the gate date. Adherence is reported at the mid-pilot review, so
capacity issues surface with time to correct rather than at the end.

**Data quality is discovered at binding, not assumed.** The validation report states
what the extract does and does not support. Where it narrows the alert classes
available, that is recorded in the capability profile and reflected in the gate
decision — never absorbed silently.
