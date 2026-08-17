# Pharmacy Supply & Theatre Stock Pilot

**A proposal for Clinix Health Group**
Progno Labs · v0.2 · August 2026

---

## The problem

Hospital pharmacy networks routinely carry stock-outs and expiry write-offs at the
same time, on the same formulary — a coordination problem across sites, orders, and
theatre schedules, not a capacity problem. It is measurable from data your pharmacy
systems already produce, and it sits directly on your cost lines: expired stock
written off, emergency buy-outs at premium prices, theatre delays from missing items.

## What the pilot does

We stand up a pharmacy supply intelligence layer alongside your existing pharmacy
systems — it reads from them and changes nothing in them. It ingests a scheduled
extract from those systems, builds a live
picture of stock, batches, expiry dates, orders, and usage across the pilot sites,
and runs a monitored alert queue — projected stock-outs, expiry-risk concentrations,
reorder anomalies, and redistribution opportunities between your sites — each alert
carrying a concrete, ranked recommendation.

**How actions work, stated plainly:** the platform recommends and instructs; your
team executes in your own systems. Every instruction is numbered, assigned to an
owner, and tracked to closure with a three-state outcome — executed as instructed,
executed with variance (what changed), or not executed (why). Nothing writes into
your systems automatically in this pilot. The instruction-and-closure log is itself
a deliverable: it is how the pilot's results are measured, and it is the evidence
base for any later automation decision — which remains entirely yours.

## What is measured

The four metrics divide into two commercial measures, baselined from your historical
data and reported as a **change against that baseline**, and two operational measures
that the pilot establishes for the first time because the capability does not exist
today. We make no outcome promises ahead of measurement; the pilot exists to produce
the numbers.

### Commercial metrics — reported as measured change against baseline

| Metric | Definition | Baseline source |
|---|---|---|
| **Expiry write-off value** | Rand value of stock written off to expiry at pilot sites, per month | Pharmacy write-off records, 12 months |
| **Stock-out incidence** | Count and duration of formulary/theatre items unavailable when required | Dispensing gaps, buy-out and borrow records, 12 months |

### Operational metrics — new capability, established during the pilot

| Metric | Definition | Purpose |
|---|---|---|
| **Time-to-resolution** | Alert raised → instruction closed, per alert class | Shows how fast the network can actually respond; the input to any later automation case |
| **Instruction adherence** | Share of instructions executed as issued, with variance reasons coded | Validates that measured change reflects the recommendations rather than unrelated activity |

## Scope and term

**Sites.** One pilot hospital — pharmacy and theatre stock — comprising
`[hospital to be agreed]`. Additional sites may be added at binding for
`[R150,000 per additional site — to confirm]`, which covers that site's extract
binding, baseline construction, and reporting.

**Term.** 16 weeks: 4 weeks data binding and baseline, then 12 weeks live operation
with measurement reviews at weeks 8 and 12 and a final report at week 16.

**All week numbers run from T+0**, the date the first validated extract is received
(client obligation 1). This protects both parties: the delivery clock does not start
against a dependency neither of us controls until it is actually in place.

**Included.** Alert queue and recommendations; instruction workflow with e-mail task
delivery and closure tracking; redistribution and reorder recommendations; generated
capability and latency profile; monthly measured reports; final pilot report against
baseline.

**Not included, by design.** Automated write-back into your systems; freight and
telematics tracking; demand forecasting beyond reorder-point logic; WhatsApp task
delivery (available as an option once channel verification completes — not a
committed deliverable of this pilot). Each is a defined later phase, priced only on
measured pilot results.

## Commercial terms

**Fixed pilot fee: R450,000 excluding VAT**, covering the full 16-week term, all
platform costs, data binding, baseline construction, operation, and reporting.

**Payment schedule**

| Milestone | Share |
|---|---|
| On signature | 40% |
| On baseline sign-off (T+4) | 30% |
| On delivery of the final pilot report (T+16) | 30% |

**Start-date protection.** If the first validated extract (client obligation 1) is
not received within 6 weeks of signature, the schedule shifts accordingly. Beyond 12
weeks from signature, the fee and term are revisited by agreement before work
continues. This exists so that neither party carries an open-ended commitment
against a delayed dependency.

**Continuation.** On completion, continuation converts to an annual platform licence
plus per-site fee, proposed against the measured results — not before. **No licence
obligation arises from the pilot itself.**

## Your capability profile, generated

Which alert classes the pilot can run is determined mechanically by which data
bindings are in place — batch-level expiry dates unlock expiry-risk alerts; extract
frequency sets whether the queue runs same-day or weekly. At binding we generate your
instance's capability and latency profile from the actual feeds and attach it to the
baseline report, so what the pilot monitors is a matter of record rather than
interpretation.

`[Profile: populated on binding.]`

## Data handling and residency

Your data is held in a **dedicated database, physically isolated from every other
client** — separation is structural, not a permission setting. Hosting is in
South Africa (AWS af-south-1). The extract specification requires **no
patient-identifying data**: dispensing is supplied aggregated to site and day, and
no patient identifiers, names, or file numbers are requested or accepted. The
specification is issued for your information officer's review before any transfer
takes place (client obligation 6).

## Claims discipline

**Our standard: no outcome is promised ahead of measurement.** Results reported from
comparable international deployments are cited, where used, as reported by their
vendors or integrators, and are not commitments by Progno Labs. Every number in the
final report traces to the baseline established at T+4 and the instruction log
accumulated from T+4 to T+16.

---

# Annex — Schedule and Mutual Obligations

## Client obligations (schedule-critical)

The single most common cause of pilot delay is the data extract. It is therefore
named first, with an owner and a date, and **the go-live clock (T+0) starts only when
it is received and validated.**

| # | Obligation | Owner (Clinix) | Due |
|---|---|---|---|
| 1 | **Pharmacy system extract** — stock on hand with batch numbers and expiry dates, purchase orders, receipts, issues/dispensing, write-offs, per pilot site. Weekly preferred; **frequency sets the alert queue's operating mode.** | `[Pharmacy systems owner]` | `[Date]` |
| 2 | Pilot site confirmed, with pharmacy and theatre stock locations enumerated. | `[Pilot sponsor]` | `[Date]` |
| 3 | Named pilot owner with authority to receive and route instructions, plus 2–4 designated executors per site. | `[Pilot sponsor]` | `[Date]` |
| 4 | Historical data for baselining — minimum 12 months of write-off and buy-out records per pilot site. | `[Pharmacy systems owner]` | `[Date]` |
| 5 | Sign-off on instruction vocabulary and variance reason codes (one workshop, ½ day). | `[Pilot owner]` | `[Date]` |
| 6 | POPIA / information-security review of the extract specification. | `[Information officer]` | `[Date]` |

## Progno Labs obligations

| # | Obligation | Due |
|---|---|---|
| 1 | Extract specification document and secure transfer channel | On signature |
| 2 | Data binding, validation report, and generated capability/latency profile | T+2 |
| 3 | Baseline report (all four metrics, commercial metrics from historical data) delivered for agreement | T+3 |
| 4 | Baseline agreed and signed off with pilot owner | T+4 |
| 5 | Alert queue live; instruction workflow operating with e-mail delivery and closure tracking | T+4 |
| 6 | Measured reviews against baseline | T+8, T+12 |
| 7 | Final pilot report: measured deltas, adherence and variance analysis, and — only if supported by results — a priced continuation proposal | T+16 |

Baseline sign-off precedes go-live. This ordering is deliberate and is the reason no
result in the final report can be reconstructed after the fact.

## Schedule risks, stated up front

**Extract delivery (obligation 1) is the top schedule risk and the item that sets the
system's operating mode.** Weekly extracts run a same-week queue; monthly extracts run
a monthly review cadence. Both are workable; the choice is Clinix's and is recorded in
the capability profile.

**Batch-level expiry dates are required** for the expiry-risk alert class and the
expiry write-off metric. If a pilot site's system cannot produce them, that site's
scope is adjusted at binding and noted in the profile — before baseline, not after.

**Instruction execution depends on the designated executors** (obligation 3). The
adherence metric is reported at every review, so capacity issues surface at the first
review rather than the last.

**Data quality is discovered at binding, not assumed.** The validation report at T+2
states what the extract does and does not support. Where it narrows the alert classes
available, that is recorded in the capability profile and reflected in the baseline —
never absorbed silently.
