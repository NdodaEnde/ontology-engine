# Clinix Theatre Operations Hub — the demo screens, reconciled

**Status:** sign-off checkpoint (GO given 2026-08-22); the build starts from
this page. Source: Luzuko's fifteen drafts in `docs/Operating Theatre
Booking /design/`, critiqued 2026-08-22. This page is the *demo set* —
eight screens the engine backs today — with names, copy and semantics
corrected. The *vision set* (resource availability, resource manager,
equipment maintenance, personnel tracking, override patterns) is roadmap and
appears nowhere in the demo.

## Identity — one of each

| | Decision |
|---|---|
| Product name | **Clinix Theatre Operations Hub** (header; configurable per deployment via `OE_CONSOLE_TITLE`) |
| Hospital | "Clinix — demo site" in the demo; never a fictional US hospital |
| Language | SA English: *theatre*, *anaesthetist*, *authorisation* |
| Dates | live — today is today; the seed is relative to now |
| People | the synthetic roster: Naidoo, Botha, Mokoena, van Wyk, Pillay; patients are "Synthetic Patient NNN" |
| Type | system-ui stack, self-contained — no CDN fonts, no Tailwind CDN (our CSP is `script-src 'self'` and blocks them by design) |
| Status colours | scheduled/ready **green** · authorisation pending / at-risk **amber** · cancelled **red** · in progress **blue** · emergency **purple** · theatre cleaning **grey hatch** |

## Build principle

Every screen below is the console **rendering a declared view better** —
the board layout becomes a time grid, the detail layout becomes a case
panel, a refusal becomes a conflict panel. Nothing is a bespoke page; every
future pack inherits the renderer. A left navigation replaces the tab strip.

## The eight screens

| # | Screen (draft it refines) | What it is, exactly | Engine behind it |
|---|---|---|---|
| 1 | **Today** (Operations Dashboard + Scheduling Board, merged) | KPI strip — booked · ready · authorisation pending · at-risk · cancelled · utilisation % — above a **time grid**: theatres as rows, 07:00–18:00 as columns, cases as positioned cards with status colour, a date picker, specialty filter. Theatre in cleaning renders as a hatched lane. | `theatre_board` view + new `day` filter on `list_objects`; KPIs computed from the day's rows |
| 2 | **Book a case** (Booking Wizard, collapsed) | One well-laid-out form generated from `book_case`'s schema: datetime inputs for `*_at`, theatre select from the registry, readiness toggles, the governance line ("executes immediately, audited"). No "AI suggested slots" — the **conflict panel** (#5) is where free slots appear, honestly computed. | generated action form |
| 3 | **Case** (Case Details) | Card click opens a panel: header with case number + status chip; **identity block rendered as policy** — "Patient identity is protected for this role" for the clerk, the patient link for cleared roles; procedure/surgeon masked likewise; readiness checklist with ✓/✗; **event log = the audit trail for this case** (book, move, cancel, approve — real transactional history, no invented CSSD events); action buttons Move / Cancel / Request emergency. | detail layout + `/audit?target_type=theatre_case&target_id=…` |
| 4 | **At-risk queue** (part of Dashboard) | Scheduled cases with authorisation pending, soonest first, ✓/✗ readiness marks. | `at_risk_cases` view |
| 5 | **Conflict panel** (Conflict Resolver, reframed) | Appears when a booking or move is **refused**: the conflict named (case, time, status) and the day's free gaps as **resolution cards** — "Use 12:30–14:00" prefills the form. Only theatre conflicts: no equipment, no personnel — we don't have that data and say so. | the refusal message from `_refuse_overlap` (already carries both) |
| 6 | **Request emergency** (Emergency Override, reframed) | The emergency form with the posture stated in red: *"This REQUESTS an emergency booking. Nothing changes until the theatre matron approves. Overlapping electives will be displaced on approval."* Shows which electives would be displaced (computed from the board). No "SYSTEM LOCKED", no "execute", no "seizure". | `emergency_book` (gated) |
| 7 | **Approvals** (new — the matron's screen) | Pending proposals as cards with the displacement impact; Approve / Reject with note. The approval shows the resulting invocation id. | Proposals tab, restyled |
| 8 | **Analytics + Audit** (Operational Analytics, Audit Log) | Cases by theatre · cases per day · cancellations by reason · **overrun minutes by theatre** (sum of actual − planned on completed cases). Never by surgeon. Audit log with filters, newest first. | `theatre_analytics` view (+2 chart panels) + Audit tab |

## Copy rules

- Refusals are sentences a nurse understands: *"Theatre 1 is taken 10:00–12:00 by OT-…; free today: 12:30–14:00."*
- Buttons say what happens: **Book** · **Move** · **Cancel** · **Request emergency** · **Approve** · **Reject**.
- The masked state is *named*, never blank: "Protected for this role."

## Out of scope for the demo (and said in the room)

Drag-to-move, anaesthetist/equipment conflicts, AI slot suggestions,
personnel tracking, daily summary export. Each has a stated reason in the
demo plan §7.
