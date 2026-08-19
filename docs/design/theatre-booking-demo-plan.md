# Operating Theatre Booking — the Clinix CIO demo, planned rigorously

**Status:** specification, for sign-off before a line is built.
**Date:** 2026-08-18.
**Trigger:** the Clinix CEO returned: the CIO and his team want a demo of an
Operating Theatre Booking System.
**Governs:** the demo build, the demo script, and — deliberately — the list of
things the demo will NOT claim.

---

## 0. What just happened, commercially

The pitch that landed with the CEO was four lines, and line one was *"give us
your greatest pain point."* **Theatre booking is their answer.** This is no
longer us proposing a use case — it is the client naming the wound and asking
us to show the remedy. The audience has also changed: the CEO conversation was
vision; the CIO conversation is **technical due diligence**. The CIO's team
will probe integration, security, POPIA, concurrency and exit — and a demo
that dazzles on screens but hand-waves on those loses the room.

One more fact shapes everything: **theatre booking's core hazard is the
double-booking race, and exactly-once execution under `FOR UPDATE` is this
engine's signature invariant.** We did not build a theatre feature; we built
the mechanism theatres need, eighteen months before being asked. The demo's
job is to make that visible.

## 1. The demo thesis

> Theatre booking lands on this platform as a **pack extension — rows, not a
> product** — and every hard property a CIO will probe (no double-booking
> under race, gated overrides, masked identities, an audit that cannot lie,
> screens the staff configure themselves) is inherited from the engine, not
> built for the demo.

Each demo beat below exists to prove one platform claim. If a beat proves
nothing a CIO cares about, it is theatre — cut it.

## 2. Ontology design (extends `packs/healthcare` — no new pack)

Theatre booking is hospital operations; it reuses `patient`, `encounter`,
`ward` and the ADT plumbing. New declarations only:

### Object types

| Object | Properties (pii flagged ⚠) | Notes |
|---|---|---|
| `theatre` | theatre_code (nk), name, discipline, active | scope-able by discipline/site later |
| `theatre_case` | case_number (nk), starts_at, ends_at, status, urgency, procedure_text ⚠, surgeon ⚠, cancellation_reason ⚠ | status: scheduled / in_progress / completed / cancelled; urgency: elective / emergency |

**POPIA posture, same trick as the bed model:** scheduling is OPERATIONAL —
theatre, times, status, urgency are unmasked, so a booking clerk and a
utilisation analyst work the whole board without seeing who anyone is.
Identity stays behind the `patient` link; `procedure_text` and `surgeon` are
special-personal/staff-personal and masked from `app_read`. **The board works
masked.** That sentence is a demo beat.

### Links

- `theatre_cases` (theatre → theatre_case, fk `theatre_id`)
- `patient_theatre_cases` (patient → theatre_case, fk `patient_id`)
- `encounter_theatre_cases` (encounter → theatre_case, fk `encounter_id`, optional)

### Actions — where the engine earns the room

| Action | Gate | The invariant it demonstrates |
|---|---|---|
| `book_case` | direct, validated | `lock_targets` locks the **theatre row** `FOR UPDATE`; `apply` revalidates **no active case overlaps [starts_at, ends_at) in that theatre** against CURRENT state. Two concurrent bookings of one slot: one succeeds, one gets a clean named refusal. **This is the centrepiece.** |
| `reschedule_case` | direct, validated | same lock + overlap revalidation at the NEW time; the world may have moved since the form was opened |
| `cancel_case` | direct, validated | requires a CODED reason (vocabulary, like the supply-chain closures); frees the slot atomically |
| `emergency_book` | **requires_approval**, approver_role `theatre_matron` | an emergency that displaces an elective is a HUMAN decision: proposer ≠ approver, params revalidated at approval time, rejection leaves no audit row — the whole governance store on one screen |

Validation beyond overlap: `ends_at > starts_at`, duration ≤ 24h, theatre
active, status transitions legal (no un-cancelling), booking in the past
refused for elective.

### Views — the pack ships its screens (Phase 2 doing its job)

| View | Layout | Declares |
|---|---|---|
| `theatre_board` | board, laned by `theatre_code` | today's cases, sorted starts_at; actions: book / reschedule / cancel bound |
| `theatre_schedule` | timeline on `starts_at` | filter: theatre_code, urgency |
| `theatre_utilisation` | chart: bar, cases by theatre; plus line, cases/day | the "Tuesday afternoons are idle" beat |

Plus one **live** "Save as view" moment: a booking clerk saves "my emergency
cases" in front of the CIO — nobody writes Python, which is the exit gate
sentence Phase 2 already passed as a test.

## 3. The invariants, and the adversarial tests that prove them BEFORE the demo

The demo may only show what a test already proves. New table for README:

| Invariant | Test |
|---|---|
| Two concurrent `book_case` on one slot: exactly one succeeds, the loser's refusal names the conflict | `test_theatre_double_booking_race` (threading, mirrors `test_exactly_once`) |
| Overlap detection is [start, end): back-to-back cases 08:00–10:00 and 10:00–12:00 both book | same file |
| A cancelled case frees its slot; an in-progress one does not | ↑ |
| Reschedule revalidates at the new time against current state | ↑ |
| `emergency_book` mutates NOTHING until the matron approves; rejection leaves no audit row | ↑ |
| The board renders masked for `app_read` — operational columns visible, `procedure_text` policy-masked | ↑ |
| Booking-sheet CSV ingest is idempotent; re-run converges | ↑ |
| The three views + chart declare on `pack.load()` with zero core changes | ↑ |

**The one rule:** if the double-booking race test is not green, there is no
demo. It is the centrepiece and the first thing built.

## 4. Synthetic demo data — a story with planted truths

Like `synthetic.py`, the data carries its own oracle:

- 4 theatres, 2 disciplines, ~3 weeks of history + 1 week forward
- **A contested slot** the live race demo fights over (scripted twice: once
  UI vs UI, once UI vs `curl` — "your integration cannot cheat either")
- **An emergency bump** mid-demo: `emergency_book` proposed by the clerk role,
  approved live by the matron role, audit rows appearing under one invocation
- **A utilisation gap** planted: Theatre 3, Tuesday afternoons, ~40% idle —
  the chart finds it, and that is the ROI sentence
- **A cancellation cluster** with coded reasons — "your cancellations are
  data, not lost Post-its"
- Patients synthetic, obviously named as such (POPIA optics matter in a demo)

## 5. The demo script — 25 minutes, each beat proves a claim

| # | Beat (min) | What the CIO sees | The claim it proves |
|---|---|---|---|
| 1 | The board (3) | today's theatre board, masked role | screens ship with the pack; POPIA by construction — "the analyst computes utilisation without ever seeing who" |
| 2 | Book a case (3) | form generated from the schema, governance posture stated on the button | params_schema IS the form; validation is the server's |
| 3 | **The race** (5) | two sessions book the same slot; one wins, one refused with the conflict named; repeat with curl | `FOR UPDATE` + revalidation — **no double-booking, by the database, not by the UI** |
| 4 | Emergency bump (4) | clerk proposes, matron approves, elective bumped; the audit trail under one invocation id | the approval gate: proposer ≠ approver, nothing mutates until a human says so |
| 5 | The chart (3) | utilisation by theatre + per-day line; the planted Tuesday gap | governed aggregates — a chart can never count rows its viewer may not see |
| 6 | Save-as-view (2) | clerk saves "my emergencies" live | staff build their own screens; no Python, no vendor ticket |
| 7 | Ingest (3) | their-shaped bookings CSV synced; re-run converges; a bad row rejected WITH a redacted payload; `/lineage` on one case | overlay not replacement (pitch line 3); provenance per record |
| 8 | The close (2) | `verify.sh` green, the invariants table, POPIA.md | "everything you watched is a test that runs on every commit" |

Held in reserve (only if asked): LLM proposes a booking through the same gate;
row-scoping a discipline live; the restore drill story.

## 6. Build plan — gates, not vibes

Solo working days, grounded in what exists. **Nothing advances past a gate red.**

| Gate | Deliverable | Est. |
|---|---|---|
| **G0** | This spec signed off (Luzuko) — scope frozen for the demo | — |
| **G1** | Registry declarations + actions + validators; **the race test green** | 2 d |
| **G2** | Full adversarial suite green (§3 table complete); `verify.sh` green | 1–1.5 d |
| **G3** | Views + chart ship on pack.load; console walk-through by hand | 0.5 d |
| **G4** | Ingest mapping + synthetic story data with planted truths | 1 d |
| **G5** | Demo script rehearsed end-to-end twice, timed; failure drill (what if the projector dies → curl script) | 0.5–1 d |
| **G6** | **Buyer-facing QA pass** per `docs/BUYER_FACING_QA.md` on every artifact the CIO's team might keep (script, one-pager, screenshots) — peripheral-capability inflation is the known failure mode | 0.5 d |
| | **Total** | **~5.5–7 days** |

Dependencies that are NOT code: a date with the CIO's team; whether the demo
is in-person or remote (affects the two-session race staging); whether they
want it against a sample of THEIR data shape (get their booking-sheet columns
early — the extract spec pattern from the Clinix pilot work applies verbatim).

## 7. What we will NOT claim (say it in the room before they ask)

- **Not a scheduling optimizer.** We do not sequence lists, predict durations
  or allocate anaesthetists. We make bookings safe, governed, visible and
  measurable. Optimisation is a later, data-fed conversation.
- **Not an EMR, not replacing anything** — pitch line 3, kept verbatim.
- **The demo runs on synthetic data.** Their data enters only under a signed
  agreement — that discipline is a selling point to a CIO, not an apology.
- **NAPPI/ICD-10 remain gated** on licence and clinical sign-off; nothing in
  this demo touches either (procedure_text is free text on purpose).
- Anything shown IS a passing test. Anything not shown is not implied.

## 8. Risks

| Risk | Mitigation |
|---|---|
| Race demo fails live | it is a TEST first; rehearse the curl fallback; the failure mode of a lost lock is a clean refusal, which still demonstrates the point |
| CIO asks "our real booking sheet looks like X" | ask for their columns at scheduling time; the field_map is per-deployment by design |
| Scope creep toward optimizer promises in the room | §7 said aloud early; the roadmap exists to point at |
| Demo machine/DB issues | the restore drill + `deploy.sh` make a rebuild boring; rehearse from clean |

---

## Addendum v1.1 (2026-08-19) — two feedback rounds, folded in at G0

**GO given 2026-08-19; no fixed demo date — build the full plan (7–9 solo days).**

**Adopted from round 1:** "twins, not graphs" as the demo language; theatre
`status` (open/cleaning/closed) + `lock_for_cleaning`/`reopen` actions, with
booking revalidation refusing a non-open theatre; coded `delay_reason` on
reschedule; `actual_starts_at`/`actual_ends_at` for planned-vs-actual; the
historical-data checklist as the demo's CLOSING ask (2–3 years of anonymised
logs = pitch line 4's 8-week measurable result); whiteboard beats for the
what-if simulation and the kit-alert story (sketch, never fake).

**Adopted from round 2:** readiness fields on the case (`consent_ok`,
`bloods_ok`, `preop_ok`, `authorisation_status`) and an **at-risk** declared
view — the pending-authorisation beat is the strongest new material; refusals
OFFER ALTERNATIVES (free gaps that day) alongside the named conflict; the case
event log is the audit trail filtered to one object (free, and transactional
truth); demo name **"Clinix Theatre Operations Hub"** positioned as
operational coordination, explicitly NOT part of the formal patient record;
**no surgeon-level rankings** in any analytics (political/labour-relations
catch — utilisation by theatre and specialty only); §10's discovery questions
adopted as the demo-day question sheet; the phased commercial model goes into
a SEPARATE buyer-facing one-pager, not this spec.

**Refused, with reasons stated in the room:** a standalone app beside the
platform (the feedback's own pricing says that is an 8–12-week build; the pack
demos its core in days because the engine is the head start — that gap IS the
pitch); a booking wizard (the schema-generated form is the trick, a wizard
would hide it); drag-to-move (canvas); equipment/implant objects and the
resource screen (same overlap invariant demonstrated twice — pilot scope, once
their asset list exists); staff/anaesthetist availability objects (no roster
feed = a demo lie; capability honesty is the differentiator); optimiser and
predictions (post-data, per both feedbacks and §7).

**Denormalisation note:** `theatre_case.theatre_code` is carried alongside the
`theatre_id` FK (the water_ops sample_number precedent) so board lanes and
row-scoping can key on the code.
