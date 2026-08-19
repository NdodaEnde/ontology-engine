# Theatre demo — the script (G5)

**Internal.** Beat-by-beat, with the exact commands, so the rehearsal is a
checklist and the failure drills are pre-decided. Governs the room; the plan
(`theatre-booking-demo-plan.md`) governs the build. 25 minutes plus questions.

**Stage setup (before anyone arrives, ~10 min):**

```bash
supabase start                       # or the demo host
./.venv/bin/python scripts/demo_seed.py          # ADT story + theatre story
# two browser profiles, both at /console:
#   window A: clerk.sithole / demo-password   (app_read — the masked view)
#   window B: matron / demo-password          (approver)
# a terminal with TOKEN_A exported for the curl fallback:
TOKEN_A=$(curl -s localhost:8000/auth/token -d '{"username":"clerk.sithole","password":"demo-password"}' -H 'content-type: application/json' | python3 -c 'import json,sys; print(json.load(sys.stdin)["data"]["access_token"])')
bash scripts/verify.sh               # the gate is green BEFORE the room fills
```

**Failure drills, decided now:** projector dies → the curl race carries the
demo from a terminal. Wifi dies → everything is local. A beat errors → say
what the error proves (every refusal in this system is a governance feature),
move on. The database dies → `deploy/restore_drill.sh` is the story itself.

---

## Opening (2 min) — say this, not "nodes and edges"

> "The problem isn't booking a room. It's coordinating a patient, a surgeon,
> a theatre, readiness and authorisation in one operational view — safely,
> under pressure, with an audit trail. What you'll see is a **digital twin of
> a theatre suite**: every object on screen mirrors a physical room or a real
> case, and every rule you watch is enforced by the database, not by the
> screen. Everything I show you is a passing test in our build gate. This is
> a coordination system — it is not a clinical record and does not replace
> one."

## Beat 1 — the board is the twin (3 min)

Window A → Views → **Theatre board**. Lanes are rooms; cards are today.

- Point at T1's lane: "this object *is* Theatre 1 — its status, its list."
- **Say the masked sentence:** "I'm signed in as a booking clerk. Notice
  what's absent: no procedure, no surgeon, no patient identity. The clerk
  runs the whole day without ever seeing who — that's POPIA enforced by the
  database, and the analytics work the same way."
- Views → **At-risk cases**: "authorisation still pending, surfaced before
  it becomes a cancellation. Yesterday this was a phone-around."

## Beat 2 — book a case (3 min)

Board → **Book**. The form appears — *generated from the action's schema*.

- "Nobody built this form. The action declares its contract; the form is the
  contract. The button says what will happen before you commit."
- Book a valid afternoon slot in T4. Board refreshes; the card exists.

## Beat 3 — THE RACE (5 min, the centrepiece)

Windows A and B side by side, both open Book for **T1, 10:00–12:00 tomorrow**
(the contested slot — seeded free).

- Fill both forms. "Two schedulers, one slot. Watch."
- Submit A, then B immediately. A books. B gets:
  *"theatre 'T1' is taken 10:00–12:00 by OT-… ; free that day: 12:30–…"*
- **The line:** "It didn't just say no. It named the case that beat you and
  offered the free slots. And this isn't the screen being polite — the
  database serialized the two writes. The UI cannot double-book because the
  UI isn't what's deciding."
- **Repeat via curl** (the integration can't cheat either):

```bash
START="$(date -v+1d +%F)T10:00:00"; END="$(date -v+1d +%F)T12:00:00"
curl -s localhost:8000/actions/book_case -H "authorization: Bearer $TOKEN_A" \
  -H 'content-type: application/json' \
  -d "{\"case_number\":\"OT-CURL\",\"theatre_code\":\"T1\",\"patient_id\":\"<any SYN id>\",\"starts_at\":\"$START\",\"ends_at\":\"$END\"}"
# → 409 with the same named refusal
```

## Beat 4 — the emergency bump (4 min)

Window A: Board → **Emergency** on T1, overlapping the case that just won.

- "An emergency that displaces an elective is a *human* decision. Submitting
  **proposes** — nothing has moved." Show the board unchanged.
- Window B (matron): Proposals → the pending emergency → **Approve**.
- Board: elective cancelled (`emergency_bump`), emergency scheduled.
- Audit tab, filter by the invocation: **two rows, one id**. "The bump and
  what it bumped, permanently tied. A rejection, by contrast, leaves no audit
  row at all — a decision *not* to act is recorded as exactly that."

## Beat 5 — the chart finds the Tuesday (3 min)

Views → **Theatre analytics**.

- Cases by theatre; cases per day. Then filter the schedule view to T3:
  "Tuesday afternoons, Theatre 3, three weeks running: idle — while Theatre 1
  runs a 14:00 list the same day. That gap is theatre time your averages
  hide, and this chart can only count rows its viewer may see — an analyst
  scoped to one discipline charts *their* theatres, not the hospital."
- **Analytics are by theatre and specialty — never by surgeon.** (Say it.)

## Beat 6 — save-as-view (2 min)

Window A: Views → New → "My emergencies" (filter urgency=emergency, private).

- "The clerk just built a screen. No developer, no ticket, no Python. Shared
  views share the *screen*, never a privilege — whoever opens it still sees
  only what their own role allows."

## Beat 7 — the overlay (3 min)

Terminal:

```bash
./.venv/bin/pytest tests/test_theatre_synthetic.py::test_their_shaped_booking_sheet_ingests_idempotently -q
```

- "That test just ingested a booking sheet shaped like *a* hospital's export
  — their column names, our registry — twice. Second run: nothing duplicated.
  We sit **on top of** your systems; we replace nothing." (Pitch line 3,
  verbatim.) If asked, show `/lineage` on one case: "every record answers
  where it came from — file, row, run, time."

## Beat 8 — the whiteboard (2 min, marker not software)

Sketch: Room 1 delay → kit delivery for Room 2 shifts; drag-a-case
simulation with down-funnel impact.

- "These two are roadmap, and I'll tell you exactly why they're not on
  screen: the kit story needs your sterile-stores data — and kits are batches
  with expiry dates, a shape this platform already runs for hospital pharmacy
  stock. The simulation needs your historical durations. Which brings me to
  the close."

## The close (2 min) — the checklist is the ask

Hand over the **data checklist** (leave-behind 1).

> "Everything you watched runs today, on synthetic patients — your data
> enters only under a signed agreement, and that discipline is deliberate.
> Give us two to three years of these anonymised logs and the next
> conversation is measured: actual durations, turnaround, cancellations by
> cause — the eight-week measurable result we committed to. Here's what we'd
> need, and here's the phased way in." (Leave-behind 2.)

**Reserve beats (only if asked):** LLM assistant proposing a booking through
the same gate (synthetic data only); row-scoping a discipline live;
`verify.sh` on screen — "done means verified"; the restore drill story.

**Questions we expect** (answers, one line each): *Integration?* — exports or
HL7 today, FHIR on the roadmap; the mapping is per-deployment declaration.
*Security?* — enforcement is in the database: masking, row scope, gate; ask
us anything, or send your reviewer. *Exit?* — it's Postgres; your data leaves
as SQL. *Hosting/residency/retention?* — for the compliance conversation,
which we'd like to have with your team early.

---

## Rehearsal checklist (twice before the room, timed)

- [ ] Full run ≤ 25 min, timer visible
- [ ] Race staged twice (UI/UI then curl) without fumbling tokens
- [ ] Failure drill once: kill the browser mid-beat-3, finish from terminal
- [ ] Every claim spoken maps to a test name (the script's italics)
- [ ] Leave-behinds printed, QA'd (G6), in the bag
