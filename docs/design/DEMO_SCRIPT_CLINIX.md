# Clinix Theatre Operations Hub — the presenter's script

*For Luzuko. Audience: CEO, CIO and Group IT Manager. 25 minutes plus questions. Spoken
lines are in quotes — rehearse them until they're yours, then loosen them.
[Bracketed lines] are stage directions. The `WORKFLOW` strip at the top of
each act is for YOU only: which window, which screen, exactly where to click,
so the display is seamless. The motto governs every spoken sentence:
simplicity is the ultimate sophistication — the engineering lives in the Q&A
appendix.*

---

## Before the room (and between rehearsals)

```bash
# 1. Fresh stage — RUN THIS BETWEEN EVERY REHEARSAL, and always ON demo day.
#    Two reasons: each run-through books the contested slot, AND the whole
#    story ("tomorrow", the T1 mid-morning gap, today's live board) is planted
#    relative to the day the seed runs — a seed from Friday has no gap to show
#    on Monday. ~2 minutes:
./.venv/bin/python scripts/demo_seed.py

# 2. The server (skip if already running):
export DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:54322/progno_demo \
       OE_JWT_SECRET=demo-secret OE_PACKS=packs.healthcare.functions \
       OE_CONSOLE_TITLE="Clinix Theatre Operations Hub"
./.venv/bin/python -m uvicorn ontology_engine.runtime.app:app --port 8077
```

**Stage:** two browser windows, side by side, both at
`http://127.0.0.1:8077/console`.
**Window A** = **clerk.sithole** · **Window B** = **matron** (password
`demo-password` everywhere; **dr.mbeki** is used once, in Act IV).
Pre-position both: Window A on **Theatre board**, today; Window B on
**Approvals**. Notifications off, dock hidden, font size up one notch.

**Failure drills, decided now:** a click errors → read the message aloud
("every refusal here is a safety feature"), move on. Projector dies →
Window A on the laptop carries it. Anything worse → "let me show you the
numbers instead" → sidebar → Theatre analytics.

---

## Opening — 90 seconds, no clicking yet

> **WORKFLOW** · Window A visible · already on **Theatre board · today** ·
> hands off the mouse.

> "Thank you for the time. When we spoke, we asked for your greatest pain
> point, and theatre booking came back. So instead of slides, we built it —
> and everything you're about to see is running live, on synthetic patients.
> No real data touches this system until we've signed the paperwork that
> protects it — and you'll see that discipline is a feature, not a delay.
>
> One sentence before I start: this is a coordination system. It sits on top
> of the systems you already run — it replaces nothing, and it is not a
> patient record. Its job is to make sure a theatre, a patient, a slot and an
> authorisation can never disagree with each other."

---

## Act I — The morning view (4 min)

> **WORKFLOW** · Window A (clerk) · you are already on **Theatre board,
> today** → then date picker → **tomorrow** → sidebar → **At-risk cases** →
> click the **first amber case** → Close the panel when done.

[You're on the Theatre board. Don't click yet — let them look.]

> "This is what a booking clerk sees when they sit down: today, across every
> theatre. Each row is a room. Each card is a case. Green is ready. Amber
> means the medical-aid authorisation hasn't come back yet. Purple is an
> emergency."

[Sweep the cursor along one lane, then point at the KPI strip.]

> "The numbers at the top aren't a separate report — they're counted from the
> cards you're looking at, so they can never disagree with the board.
> Utilisation, right there, live."

[Click the date picker → tomorrow.]

> "Tomorrow's list. Notice Theatre 1 has a gap mid-morning — hold that
> thought, we'll come back to it."

[Sidebar → At-risk cases.]

> "And this is the screen I'd argue pays for the system on its own: every
> scheduled case whose authorisation is still pending, soonest first. Today,
> finding these is a phone-around. Here, it's a list — before it becomes a
> cancelled slot and an empty theatre."

[Click the first amber case → the case panel opens.]

> "Everything about the case: the readiness ticks — consent, bloods, pre-op —
> and one thing I want you to notice. See 'protected for this role'? This
> clerk runs the whole day's board without ever seeing a procedure, a surgeon
> or a patient's identity. That's not the page hiding fields. The database
> refused to hand them over. We'll prove that in a minute."

[Close the panel. Sidebar → Theatre board.]

---

## Act II — Book a case, and the part that matters (6 min)

> **WORKFLOW** · Window A · **Theatre board → tomorrow** · click **any card
> in Theatre 1** → **Book** (this prefills the patient — NEVER open the blank
> Book and type a patient number) · change **Case number → OT-DEMO-1** ·
> change **BOTH time fields**: start → **10:00**, end → **12:00** (they arrive
> prefilled with the clicked card's OWN times — leave the start untouched and
> you collide with the case you cloned) · theatre stays **T1** · Confirm. Then
> click another card → **Book** → **OT-DEMO-2, 10:30–12:30, T1** → the
> conflict panel appears → click a **green slot** → Confirm.

[Click a Theatre 1 card → Book. The form opens, patient prefilled.]

> "Let's book a case. Watch how little training this takes."

[Point at the patient field before you touch anything else.]

> "One thing about the patient on this form, because it goes to the heart of
> what this system is. It never registers patients — your admissions system
> stays the master of who the patient is. Patient records sync across from
> your PAS, and a booking simply points at that record — in production, the
> clerk types the hospital file number they already use every day, and the
> system finds the patient. Nobody re-captures details. And notice: as the
> clerk, I still can't see who this is — the booking holds a reference, not
> an identity. Today I'm carrying the patient over from an existing case so
> you can watch the mechanics."

[As you fill: case number OT-DEMO-1, tomorrow 10:00–12:00.]

> "Pick the theatre, pick the time, done. The form tells you before you press
> the button what will happen — this one says it books immediately and is
> recorded. Confirm."

[The card appears in the 10:00 gap. Pause one beat.]

> "Now — the reason this system exists. In every hospital, two people
> eventually book the same theatre at the same time. On paper, in
> spreadsheets, even in most software, both bookings go through and the
> theatre finds out on the morning. Watch what happens here."

[Click another card → Book → OT-DEMO-2, 10:30–12:30, Theatre 1 → Confirm.
The conflict panel appears.]

> "It said no. But look at *how* it said no: it names the exact case that
> holds the slot — and it offers the free times that day. One click and the
> booking moves there."

[Click a green slot — the times fill themselves. Confirm. The card lands.]

> "Two things happened there. First: nobody double-books, ever — and that's
> not this screen being careful. The database itself allows exactly one
> booking per slot, so even another system talking to it directly gets the
> same no. Second: a 'no' with a way out. The clerk never opens a spreadsheet
> to hunt for a gap."

[If the CIO leans in: "happy to show your team the same collision from two
sessions at once, or from a script — same answer — after the room."]

---

## Act III — The emergency, and who decides (6 min)

> **WORKFLOW** · Window A · on **OT-DEMO-1's card** → **Emergency** → change
> **Case number → OT-EMERG-1**, **times → tomorrow 10:30–12:00** (overlapping
> OT-DEMO-1) → **Send request** → show the board, unchanged. · Switch to
> **Window B (matron) → Approvals** → the request card → **Approve**. · Back
> to **Window A** → re-pick tomorrow (refreshes) → click the **purple card**
> → scroll to **Event log**.

[Window A: click OT-DEMO-1's card → Emergency. Point at the red text.]

> "Now the hard scenario. A trauma case comes in and needs Theatre 1 — but
> Theatre 1 has an elective in that slot. Someone's operation is about to be
> displaced. Who should make that call — a booking clerk, or the person your
> policy says owns that decision?
>
> Read it with me: *this requests the emergency — nothing changes until the
> theatre matron approves it.* The clerk asks. Submit."

[Send request. Show the board — unchanged.]

> "Nothing moved. Now here's the matron's screen."

[Window B: Approvals — the request is there as a card.]

> "She sees what's being asked, and who's asking. She approves —"

[Click Approve. Switch to Window A, re-select tomorrow: elective gone from
the grid, emergency purple in its place.]

> "— and in one motion, the elective is cancelled with a recorded reason —
> 'displaced by emergency' — and the trauma case is in. Open the case:"

[Click the purple card → scroll to the Event log.]

> "The history shows the whole chain — who requested, who approved, what got
> moved, all stamped as one event. If the family asks why an operation moved,
> or an auditor asks who decided — the answer is right there, and nobody can
> edit it afterwards. Not even us.
>
> And the rule underneath: the person who asks can never be the person who
> approves. The system won't allow it — it's not a policy memo, it's how the
> database works."

---

## Act IV — Same screen, different eyes (2 min)

> **WORKFLOW** · Window B · sidebar bottom → **Sign out** → sign in as
> **dr.mbeki / demo-password** → sidebar → **Theatre board** → click **any
> card**. (Leave Window B as dr.mbeki afterwards; it's not needed again.)

[Window B: sign out, sign in as dr.mbeki, open the board, click a card.]

> "One more thing about privacy, because POPIA will be on your minds. This is
> a clinician's account — same screen, and now the procedure and surgeon are
> visible. Nothing about the page changed. The database gives each person
> exactly what their role allows — and an analyst can measure everything
> you're about to see without ever seeing who any patient was."

---

## Act V — The numbers, and making your own screen (4 min)

> **WORKFLOW** · Window A · sidebar → **Theatre analytics** → talk through
> the four charts top to bottom · then toolbar → **New screen** → Title
> "My emergencies" · Layout **queue** · Type **theatre_case** · tick columns
> **case_number, theatre_code, starts_at, status** · filter **urgency** ·
> **Save** → it appears in the sidebar under Screens → click it → set the
> urgency filter to **emergency**.

[Sidebar → Theatre analytics. Walk the charts top to bottom.]

> "Three weeks of history. Cases by theatre. Cases per day. And these two:
> **cancellations by reason** — your cancellations become countable, with
> causes; the biggest reason here is authorisation declined, which is exactly
> what the at-risk queue attacks. And **overrun minutes by theatre** —
> planned versus actual. One deliberate choice: nothing here ranks surgeons.
> Theatres and specialties, yes. Individuals, no. That's a labour-relations
> decision as much as a technical one."

[Toolbar → New screen. Build it live, fast, narrating as you tick.]

> "Last thing, and then I'll stop clicking. Your theatre matron wants her own
> list — emergencies only. She builds it herself. No developer, no ticket,
> no waiting on us. Thirty seconds, and it's hers — and if she shares it,
> whoever opens it still only sees what *their* role allows."

[Save → point at it appearing in the sidebar → open it, filter = emergency.]

---

## The close — 3 minutes, two handouts

> **WORKFLOW** · no screen · hands on the two printed pages.

> "Everything you've seen runs today. What you haven't seen — predicting how
> long operations actually take, spotting the cases likely to cancel,
> optimising the day's order — isn't missing because it's hard. It's missing
> because it would be dishonest to show it before it's trained on *your*
> history. Which brings me to the ask."

[Hand over the data checklist.]

> "This is one page: the anonymised records that, in the first eight weeks,
> turn this demo into your numbers — real utilisation, real turnaround, real
> cancellation causes. No names, no ID numbers, and nothing moves until the
> data agreement is signed."

[Hand over the one-pager.]

> "And this is the way in: a short discovery against your own extracts, then
> a pilot at one branch, measured against the baseline discovery establishes.
> You can stop at any boundary. Questions — and the harder, the better."

---

## Appendix — the questions you're anticipating

*The pattern for every "where's X?" answer: it's deliberate → here's why →
here's what enables it → here's where it sits in the phases. Never "we
haven't gotten to it".*

| They ask | You say |
|---|---|
| **"Can I drag a case to another slot?"** | "Deliberately not yet. A drag hides the decision; the Move button shows you the conflict and the free slots before anything changes. Drag-and-drop is a coat of paint we can add once the checking underneath has earned trust — it's a UI phase item, not a capability gap." |
| **"What if the patient isn't in the system yet — an unknown trauma case at 2am?"** | "The same ritual your front desk already runs: an unknown patient gets a placeholder registration in your admissions system at the door — 'unknown male, temp file number' — and the emergency booking points at that. When admin reconciles the identity later, the records relink, and the audit trail keeps the whole chain. How exactly that matches your admissions desk's 2am reality is a discovery-workflow question, and it's on our list to ask." |
| **"Where's the anaesthetist? The scrub team?"** | "The honest answer: we don't have your rosters yet, and a system that *pretends* to know who's on shift is worse than one that says it doesn't. The day your roster export lands — that's on the data checklist — staff conflicts switch on, using the same collision engine you just watched refuse a double-booked theatre." |
| **"Equipment — the C-arm, the sets?"** | "Same principle and same mechanism: equipment is a bookable thing with a schedule, exactly like a theatre. It's pilot scope, enabled by your asset list and CSSD data. And your sterile kits are batches with expiry dates — the platform already runs precisely that shape for hospital pharmacy stock." |
| **"Can it predict case durations / cancellations?"** | "That's the eight-week conversation. Give us two to three years of scheduled-versus-actual times — page one of the checklist — and duration prediction becomes a measured deliverable, not a promise. We refuse to demo a model trained on fake data." |
| **"Does it integrate with our HIS / our PAS?"** | "It's an overlay: it reads exports from what you run and replaces nothing. Today: file exports and HL7 messaging. Discovery's first deliverable is a validation report on your actual extract — per field, what parses and what doesn't — before anything else happens. FHIR is on the adapter roadmap when you need it." |
| **"Is this the final look?"** | "This is the operational console — every deployment gets it on day one, and your staff can already build their own screens in it. A branded, tailored app for each role is a later phase, on the same engine. What won't change is what's underneath: the rules you watched refuse a double-booking." |
| **"Phones? The matron isn't at a desk."** | "The screens are web-based and the approval flow works on a phone browser today. A proper mobile experience — notifications included — is app-kit phase, and honestly it's where the approval workflow wants to live." |
| **"WhatsApp / SMS alerts?"** | "Notification plumbing exists — the system already e-mails instructions in our pharmacy work. Which channels, for which events, is a discovery question, not an engineering one." |
| **"Multiple branches?"** | "Each branch gets its own physically separate database — not a shared one with a filter. That's also the privacy answer: cross-branch leakage isn't a bug we prevent, it's a query that cannot exist. Group-level views come after more than one branch is live." |
| **"Where does it run? Our data residency?"** | "Your instance, single-tenant, hosted in af-south-1 — or in an environment you approve. Hosting, retention and breach terms are settled with your compliance team before any real data moves. We'd genuinely like that conversation early." |
| **"Security review?"** | "Please — send your reviewer. The claims you watched are enforced in the database, and we'd rather they were tested by someone who didn't build them. That's a standing invitation, not a concession." |
| **"What if we stop?"** | "It's PostgreSQL. Your data leaves as standard SQL, complete with the audit history. No hostage clause." |
| **"Price?"** | [The one-pager's phases — discovery first, fixed and small; the pilot number after discovery scopes it. Never quote production in the room.] |
| **"Can the AI book things automatically?"** | "It can *propose* — through exactly the same approval gate you watched the matron use, never around it. Autonomy without a human sign-off is something we've ruled out in a hospital, on purpose." |

---

## Rehearsal checklist (each of the 4–5 runs)

- [ ] `demo_seed.py` re-run first — clean stage, contested slot free again
- [ ] Both windows pre-signed-in and pre-positioned (A: board/today · B: Approvals)
- [ ] Full run against a timer: target 22 min, hard stop 25
- [ ] Once per day: kill the browser mid-Act II and recover without breaking stride
- [ ] The two handouts printed and in reach *(one-pager still needs your rand amounts)*
- [ ] Last words before the room, every time: the gate is green — `bash scripts/verify.sh`
