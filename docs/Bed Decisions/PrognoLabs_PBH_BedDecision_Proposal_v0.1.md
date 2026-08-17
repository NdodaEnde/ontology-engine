# Ward Occupancy & Bed Decision

**Discovery & Projection proposal for `[Hospital group]`**
Progno Labs · v0.1 · August 2026

---

## The decision this is for

Deciding whether to build, convert or close a ward is a capital decision made,
in most groups, on a monthly average occupancy figure and a view about growth.
The average is the problem. A ward running at 78% on the month can be at 100%
for eleven days of it — turning away admissions, boarding patients in recovery,
or moving them to a ward that does not specialise in what they have. None of
that appears in the mean, and none of it is visible in a spreadsheet built from
admission and discharge dates alone, because a stay that crosses wards is
credited entirely to the first one.

Your admission, transfer and discharge messages already contain what is needed
to see it properly. This engagement turns two to three years of them into a
per-ward occupancy picture, a length-of-stay and arrival model, and a projection
for the ward you are deciding about — with the projection tested against your own
history before it is relied on.

## How this engagement is structured

One 10-week engagement, two phases, separately priced, with an explicit gate
between them. **Discovery** (2–4 weeks) binds your ADT history, validates it, and
reconstructs what your occupancy actually was. **Model & Projection** (6–8 weeks)
builds the length-of-stay and arrival models, backtests them against a held-out
period of your own data, and produces the projection and scenarios. It proceeds
only if Discovery passes the agreed gate criteria.

Neither phase obliges you to the next. Discovery's deliverables stand alone: even
if you stop there, you have a defensible reconstruction of your own historical
occupancy, which most groups do not have.

**The pilot never runs shorter than 6 modelling weeks.** If client-side delays
push Discovery past week 4, the envelope extends rather than the modelling
compressing — a projection produced in a hurry is worse than none.

## Phase 1 — Discovery (2–4 weeks, fixed fee `[R200,000]`)

We stand up an ontology alongside your existing systems — it reads from them and
changes nothing in them — and load your ADT history into it. Four deliverables,
each of standalone value:

1. **Validated data binding** — the extract specification, secure transfer
   channel, and a validation report stating exactly what your data does and does
   not support, with every rejected record named and the reason given.
2. **Generated capability profile** — which analyses your data supports, produced
   mechanically from the actual feed rather than asserted. Transfers present
   unlock ward-by-ward attribution; bed counts per ward unlock occupancy as a
   percentage rather than a census count; and where something is missing, the
   profile names the specific change that would enable it.
3. **Historical occupancy reconstruction** — per ward, per hour, across the whole
   period, with **every ward movement counted in the ward it touched**. A stay
   that crosses three wards contributes to three, which is the single most common
   place spreadsheet models drift from reality.
4. **Peak-versus-average analysis and the gate decision** — where your averages
   hide pressure, quantified: occupancy at the 50th, 90th, 95th and 99th
   percentile per ward, and the count of hours at or above capacity.

### The gate — agreed in Discovery, applied before any modelling commitment

The projection proceeds only if all criteria pass. Where one fails we say so and
either adjust scope before modelling or stop — never absorb it silently.

- **At least 24 months** of ADT history is present and continuous.
- **Encounters carry admit and discharge timestamps**, with unclosed encounters
  below an agreed threshold. An encounter that never closes occupies a bed
  forever in any reconstruction.
- **Ward identifiers are stable or mappable** across the period. Wards renamed or
  renumbered mid-history must be reconcilable, or occupancy is being measured
  against a moving definition.
- **Bed counts per ward are known for the period.** Without a denominator we can
  report census (how many patients) but not occupancy (what percentage) — a
  meaningful difference for a capital decision, and one to know before baseline.

## Phase 2 — Model & Projection (6–8 weeks, fixed fee `[R350,000]`, on gate pass)

- **Length-of-stay distributions** by ward, discipline and admission type
  (elective and emergency behave differently enough that a combined distribution
  describes neither).
- **Arrival patterns** by hour, weekday and season.
- **Backtest** — the model is built on the earlier part of your history, then used
  to project a held-out later period, and compared against what actually
  happened. This is the honest test, and it is what the accuracy commitment below
  is grounded in: not our judgement, and not someone else's case study.
- **Projection for the ward under decision**, with confidence bands, plus
  scenarios you specify (demand growth, a discipline moving, a ward closing).
- **Final report** — the numbers, the method, the limits, and what the data does
  not support.

## What is measured, and when — the honest structure

A projection cannot be validated against a future that has not happened yet. It
can be validated against a past the model was not shown, and that is what a
backtest is. Everything committed below is measured that way, on your data, before
you rely on any of it.

| Measure | Definition |
|---|---|
| **Backtest accuracy** | Projected versus actual occupancy over the held-out period, per ward, reported as mean absolute error and at the 90th percentile |
| **Peak recovery** | Whether the model reproduces the historical peaks, not just the mean — the failure that matters most for a capacity decision |
| **Coverage** | Share of held-out hours falling inside the model's stated confidence band |
| **Data completeness** | Share of encounters with usable admit, ward and discharge information — the ceiling on everything above |

## Timeline — 10-week envelope from T+0

| Milestone | Target | Latest |
|---|---|---|
| Signature; extract specification issued | Week 0 | — |
| **T+0: first validated ADT extract received — the clock starts here** | — | — |
| Discovery: binding, validation report, capability profile | T+1 | T+2 |
| Discovery: occupancy reconstruction and peak analysis delivered | T+2 | T+3 |
| Gate decision; modelling begins on pass | T+2 | T+4 |
| Mid-point review: backtest results | T+6 | T+7 |
| Final report: projection, scenarios, method and limits | T+10 | T+10 |

All week numbers run from T+0, the date the first validated extract is received:
the clock does not start against a dependency neither of us controls until it is
actually in place.

## Commercial terms

| Item | Fee (excl. VAT) | Payable |
|---|---|---|
| Discovery (2–4 weeks) | `[R200,000]` | On signature |
| Model & Projection (6–8 weeks) | `[R350,000]` | 50% on gate pass; 50% on final report |
| Additional ward under decision | `[R60,000]` | At scope confirmation |

**Discovery stands alone.** If the gate is not passed or you elect not to
proceed, you keep the validation report, capability profile and occupancy
reconstruction. No modelling obligation arises from Discovery.

**Start-date protection.** If the first validated extract is not received within 6
weeks of signature the schedule shifts accordingly; beyond 12 weeks, fees and term
are revisited by agreement before work continues.

**Continuation.** The same ontology, pointed at a live ADT feed, gives ongoing
per-ward occupancy and early warning of pressure. Proposed only on the results
above — not before. No licence obligation arises from this engagement.

**Not included, by design:** live feed integration; bed-level assignment or
scheduling; clinical decision support; theatre or staffing models. Each is a
defined later phase, priced only on measured results.

## What we commit to — two tiers

### Tier 1 — unconditional service commitments (Progno Labs controls these)

- Validation report and capability profile delivered on the dates above.
- Occupancy reconstructed at hourly resolution across the full supplied period,
  with every ward movement attributed to the ward it touched.
- Backtest run on a held-out period, with method and results stated in full —
  including where the model performs worst.
- Every number in the final report traceable to a record in your own extract.

### Tier 2 — conditional accuracy commitment

The backtest accuracy threshold agreed at the gate stands as a commitment,
provided three conditions hold:

1. **Data completeness at or above the level agreed at the gate** — the model
   cannot see stays your extract does not describe.
2. **No structural change inside the backtest window** — a ward reconfigured,
   opened or closed mid-period changes what is being measured, not how well we
   measure it.
3. **Ward mapping stable as supplied** — if identifiers shift and the mapping is
   revised mid-engagement, the earlier reconstruction is measuring a different
   thing.

**All three are reported at the mid-point review**, with written notice if any is
trending out of band — never for the first time in the final report.

**Remedy.** If the agreed accuracy is missed with all three conditions held, we
extend the modelling at no charge until it is met or by 4 additional weeks,
whichever comes first. **This extension is the entire remedy: no fee adjustment,
credit or refund arises from it**, and fees already paid stand. If a condition
fails, results are reported exactly as measured with an attribution analysis
showing which condition broke and what it implies.

## Data handling — and what we do not want

**The occupancy model needs no patient identity, so we do not ask for any.**

The extract we request carries a pseudonymous encounter reference, ward, admit and
discharge timestamps, admission type and discipline. It does **not** carry names,
SA ID numbers, file numbers, dates of birth or diagnoses, and we will not accept
them. Where your export produces them by default, they should be removed or
hashed before transfer; we will specify exactly how.

Your data is held in a **dedicated database, physically isolated from every other
client** — separation is structural, not a permission setting — hosted in South
Africa (AWS af-south-1). Access is role-scoped at the database level, so an
analyst computing occupancy is technically incapable of reading a patient
identifier even where one exists. The extract specification is issued for your
information officer's review before any transfer takes place.

## Claims discipline

**Our standard: no outcome is promised ahead of measurement — and after
measurement, commitments are made only on measured ground.** That is exactly the
structure above: Discovery measures your history, the backtest measures the model
against a part of that history it was not shown, and the gate converts that
measurement into a stated accuracy commitment with named conditions. Results
reported from comparable deployments elsewhere are cited, where used, as reported
by their vendors or integrators, and are not commitments by Progno Labs.

---

# Annex — Mutual Obligations

## Client obligations (schedule-critical)

The most common cause of delay is the data extract. It is therefore named first,
with an owner and a date, and **T+0 starts only when it is received and validated.**

| # | Obligation | Owner | Due |
|---|---|---|---|
| 1 | **ADT history extract** — pseudonymous encounter reference, ward, admit timestamp, discharge timestamp, **every transfer with its timestamp**, admission type (elective/emergency), discipline. Minimum 24 months, 36 preferred. | `[Systems owner]` | `[Date]` |
| 2 | **Ward register** — ward identifiers, names, disciplines, and **licensed bed count per ward for each period**, including any changes during the history. | `[Nursing/ops owner]` | `[Date]` |
| 3 | Ward(s) under decision confirmed, with the question being asked stated plainly. | `[Pilot sponsor]` | `[Date]` |
| 4 | Named clinical or operational reviewer to sanity-check the reconstruction against lived experience. | `[Pilot sponsor]` | `[Date]` |
| 5 | Gate workshop attendance and sign-off on scope, accuracy threshold and conditions (½ day). | `[Pilot sponsor]` | `[Date]` |
| 6 | POPIA / information-security review of the extract specification. | `[Information officer]` | `[Date]` |

## Progno Labs obligations

| # | Obligation | Target | Latest |
|---|---|---|---|
| 1 | Extract specification and secure transfer channel | On signature | On signature |
| 2 | Data binding, validation report, capability profile | T+1 | T+2 |
| 3 | Occupancy reconstruction and peak-versus-average analysis | T+2 | T+3 |
| 4 | Gate decision recorded; scope adjustments stated in the profile | T+2 | T+4 |
| 5 | Backtest results at the mid-point review, including the three conditions | T+6 | T+7 |
| 6 | Final report: projection, scenarios, method, limits | T+10 | T+10 |

## Risks, stated up front

**Transfers are the difference between this and a spreadsheet.** If your extract
carries admissions and discharges but not transfers, a stay that crossed wards is
credited entirely to the first — which systematically overstates the admitting
wards and understates the receiving ones. If transfers cannot be supplied, that
limitation is recorded in the capability profile and the reconstruction is
labelled accordingly, before baseline rather than after.

**Unclosed encounters occupy a bed forever** in any naive reconstruction. The
validation report counts them and states the rule applied.

**Bed counts are the denominator.** Without them per ward per period we can report
census but not occupancy percentage. That is a materially weaker input to a
capital decision, and the choice is yours to make with the number in front of you.

**A backtest measures the model, not the future.** It shows how well the method
reproduced a period it had not seen. Structural change — a new referral pattern, a
service line moving, a competitor opening — is outside what any historical model
can anticipate, and the final report says so where it applies.
