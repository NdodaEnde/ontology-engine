# Buyer-facing document QA

Every document that leaves the building — proposal, one-pager, concept note, pitch
deck, investor pre-read — passes this check first. It applies equally to documents
Claude drafts; the SurgiScan defect below was introduced by Claude and shipped, and
caught by Luzuko on read-back.

The checklist exists because the failures are not random. Each item below traces to
a real defect found in an actual document, named in the right-hand column.

---

## 1. Capability claims

**For every capability named: can it be demonstrated today, and by whom?** Sort each
claim into one of three buckets and use language that matches:

| Bucket | Permitted phrasing |
|---|---|
| Built and demonstrable in this repo | "is built", "runs today", "we can show you" |
| Capability exists elsewhere in the business, not bound into this product | "proven in our *X* work; binds into this pack when funded" |
| Not built | say nothing, or "a defined later phase" |

> *Defect:* v0.1 one-pager claimed "~70% of pack primitives already exist in
> production-adjacent form across our fleet, healthcare, and transit verticals",
> citing Cartrack ingestion and WhatsApp digests. There is no fleet pack and no
> transit pack; `generator/fleet.py` is *migration* fleet. Zero hits for
> cartrack/telematics/whatsapp in the repo.

## 2. Deployment and relationship claims

**Is this organisation a client or a prospect?** Never imply an installed base, a
live deployment, or an existing integration that does not exist. Watch for the
constructions that smuggle it in: *"your existing X"*, *"extension of"*, *"the
existing X/Y relationship"*, *"across all deployments"*, *"as with our other
clients"*.

Progno Labs currently has **zero deployed clients**. Any sentence that presumes
otherwise is false until that changes.

> *Defects:* (a) the Clinix proposal opened "We extend your existing SurgiScan
> platform" — SurgiScan is an occupational-health examination platform, not deployed
> at Clinix, and Clinix is a prospect. (b) the same document claimed a standard
> "consistent with MedicData's standard across all deployments."

## 3. Outcome claims — the standing discipline

No outcome is promised ahead of a measured baseline. External results are cited as
reported by their vendors or integrators, clearly attributed, never as our
commitments. Every number in a final report traces to an agreed baseline.

This discipline was always applied to *outcomes*. **It applies to capability and
relationships too** — that inconsistency is what produced items 1 and 2.

## 4. Brand

**Progno Labs**, not MedicData — in the filename, the headers, the obligations
tables, and the boilerplate. Check the template you copied from, not just the body.

> *Defect:* three consecutive documents said MedicData, including a table header and
> the claims-discipline paragraph.

## 5. Commercial terms

- **Payment schedule present**, milestoned. Silence means the client's standard
  terms, which means funding delivery in arrears.
- **Scope matches the price anchor.** If scope grew after the number was set, either
  the number moves or the scope does.
- **Bounded exposure where the start date is client-controlled.** A fixed fee gated
  on a client deliverable needs a clause for what happens when it is late.

> *Defect:* the v0.1 Clinix proposal had no payment terms at all, and had grown from
> one hospital to 2–3 on a fee anchored against one.

## 6. Schedule integrity

- **The arithmetic closes.** Add the weeks up. A client PMO will.
- **Dates are relative to dependencies you do not control** (T+0 = first validated
  extract), never absolute, when a client deliverable gates the start.
- **Ordering invariants are stated** — e.g. baseline sign-off precedes go-live.

> *Defect:* "4 weeks + 12 weeks live = 16" against an annex with go-live at week 5
> and final report at week 16, alongside a clause saying the clock starts on extract
> receipt.

## 7. Client obligations

Every client-side dependency is named with an **owner and a date**, never implied.
The one most likely to slip is named first, with the consequence of slipping stated.

## 8. Data, POPIA, residency

State where data lives, how it is isolated, and what identifiers are excluded.
Database-per-client physical isolation and af-south-1 hosting are genuine
differentiators — pre-empt the information officer rather than waiting for them.

## 9. Numbers shown to buyers

No top-down TAM. A buyer discounts "1–2% of segment logistics cost implies R1bn+" to
zero. The buyer-facing number is **their own** figure: their expiry write-off line,
their stock-out log, their buy-out premium.

---

## The pattern behind all of it

The claims that overreach are consistently about things at the **edge** of the work —
adjacent projects, prior conversations, capabilities in another codebase — never
about the work itself. The engine and the two packs are built, tested, and
demonstrable; nothing in the core needs inflating. So the highest-yield question on
any draft is:

> **For each thing this document says we have — can I show it running today, and who
> is it already delivered to?**
