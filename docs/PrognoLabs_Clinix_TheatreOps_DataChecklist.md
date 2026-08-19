# Theatre Operations — historical data checklist

**Progno Labs** · prepared for Clinix Health Group · 2026-08-19
*The ask behind this page: with 2–3 years of the anonymised records below, the
demonstration you saw becomes a measured conversation about your theatres —
actual durations, turnaround, cancellations by cause — within the first eight
weeks of an engagement.*

Everything requested is **operational and anonymised**: no patient names, no
identity numbers, no clinical notes. Patient-level rows need only an opaque
reference (e.g. your file number) so cases can be linked without identifying
anyone. Data is received only under a signed agreement that names Clinix as
responsible party and Progno Labs as operator.

## 1. Surgical case logs (per case)

| Field | Why it matters |
|---|---|
| Case reference, theatre, date | the spine everything joins on |
| Scheduled start / end | the plan |
| Actual times — wheels-in, anaesthesia start, incision, closure, wheels-out | the reality; duration prediction trains on the plan-vs-actual gap |
| Procedure code or description (ICD-10 / your codes) | duration varies by procedure before anything else |
| Surgeon and assistant references (opaque IDs are fine) | duration varies by team second |
| Urgency (elective / emergency) and how emergencies were inserted | the displacement pattern |
| **Delay codes with reasons** (surgeon late, equipment missing, previous case overran…) | delays become countable the day they are coded |
| Cancellation records with reasons and how late they occurred | the recoverable capacity |

## 2. Resource and operational data

| Data | Why |
|---|---|
| Turnaround: clean-up and setup durations between cases, per theatre | the second-largest recoverable time after cancellations |
| Theatre master list: rooms, specialities, sessions/blocks and their owners | how capacity is actually allocated |
| Staff rosters (opaque IDs): who was scheduled where, per day | prerequisite for honest staffing checks — we do not simulate availability we cannot see |
| Surgical kit / high-value consumable usage per procedure type | the sterile-supply coordination story, when you want it |
| Authorisation records: requested, granted/declined dates, scheme | the at-risk pipeline, calibrated to your reality |

## 3. Format — pragmatic on purpose

- **CSV or Excel exports are fine.** Column names don't need to match
  anything of ours — the mapping is declared per deployment, and the first
  deliverable back to you is a validation report on your own extract:
  per-field, what parses, what doesn't, and what the data does and does not
  support.
- One caution from experience: for anything stateful (kit stock, slates),
  **snapshots or full exports beat change-only logs** — a change-only feed
  silently understates what was true between changes.
- HL7 v2 feeds are already supported; FHIR is a planned adapter.

## What happens to it

Loaded into a single-tenant database provisioned for Clinix alone — no shared
database, no other client in the same schema, ever. Every field that could be
personal is masked from general users by the database itself. It is analysed
for the baselines above and reported back with every number traceable to your
own records. Retention, hosting location and deletion are agreed in writing
before the first file moves.

*Contact: Luzuko Bhungane · Progno Labs*
