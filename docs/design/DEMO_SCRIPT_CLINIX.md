# Clinix Theatre Operations Hub — the presenter's script

*For Luzuko. Audience: CEO, CIO and team. 25 minutes plus questions.
Spoken lines are in quotes — rehearse them until they're yours, then loosen
them. Stage directions are in brackets. The motto governs every sentence:
simplicity is the ultimate sophistication — no jargon in the room; the
engineering lives in the Q&A appendix.*

---

## Before the room (and between rehearsals)

```bash
# 1. Fresh stage — RUN THIS BETWEEN EVERY REHEARSAL (each run-through books
#    the contested slot; this resets the whole theatre in ~2 minutes):
./.venv/bin/python scripts/demo_seed.py

# 2. The server (skip if already running):
export DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:54322/progno_demo \
       OE_JWT_SECRET=demo-secret OE_PACKS=packs.healthcare.functions \
       OE_CONSOLE_TITLE="Clinix Theatre Operations Hub"
./.venv/bin/python -m uvicorn ontology_engine.runtime.app:app --port 8077
```

- **Two browser windows**, side by side, both at `http://127.0.0.1:8077/console`:
  Window A signed in as **clerk.sithole**, Window B signed in as **matron**
  (password `demo-password` for all demo users; **dr.mbeki** is the third,
  used once in Act IV).
- Notifications off, dock hidden, font size up one notch.
- **Failure drills, decided now:** if a click errors — read the message aloud;
  every refusal in this system is a safety feature, say so and move on. If
  the projector dies — Window A on the laptop screen carries it. If anything
  worse — "let me show you the numbers instead" and go to Analytics.

---

## Opening — 90 seconds, no screen yet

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

[Turn to Window A — the clerk, already signed in, on the Theatre board.]

---

## Act I — The morning view (4 min)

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

[Click one at-risk case → the case panel.]

> "Everything about the case: the readiness ticks — consent, bloods, pre-op —
> and one thing I want you to notice. See 'protected for this role'? This
> clerk runs the whole day's board without ever seeing a procedure, a surgeon
> or a patient's identity. That's not the page hiding fields. The database
> refused to hand them over. We'll prove that in a minute."

---

## Act II — Book a case, and the part that matters (6 min)

> "Let's book a case. Watch how little training this takes."

[Board → tomorrow → Book. Fill it as you talk: theatre from the dropdown,
tomorrow 10:00–12:00, a patient number, tick consent and bloods.]

> "Pick the theatre, pick the time, done. The form tells you before you press
> the button what will happen — this one says it books immediately and is
> recorded. Confirm."

[The card appears on the board.]

> "Now — the reason this system exists. In every hospital, two people
> eventually book the same theatre at the same time. On paper, in
> spreadsheets, even in most software, both bookings go through and the
> theatre finds out on the morning. Watch what happens here."

[Book AGAIN — same theatre, overlapping time. The conflict panel appears.]

> "It said no. But look at *how* it said no: it names the exact case that
> holds the slot — and it offers the free times that day. One click and the
> booking moves there."

[Click a green slot — the form fills. Confirm. The card lands.]

> "Two things happened there. First: nobody double-books, ever — and that's
> not this screen being careful. The database itself allows exactly one
> booking per slot, so even another system talking to it directly gets the
> same no. Second: a 'no' with a way out. The clerk never opens a spreadsheet
> to hunt for a gap."

[If the CIO leans in: "happy to show your team the same collision from two
sessions at once, or from a script — same answer, after the room."]

---

## Act III — The emergency, and who decides (6 min)

> "Now the hard scenario. A trauma case comes in and needs Theatre 1 — but
> Theatre 1 has an elective in that slot. Someone's operation is about to be
> displaced. Who should make that call — a booking clerk, or the person your
> policy says owns that decision?"

[Window A: Emergency on the overlapping slot. Point at the red text.]

> "Read it with me: *this requests the emergency — nothing changes until the
> theatre matron approves it.* The clerk asks. Submit."

[Show the board — unchanged.]

> "Nothing moved. Now here's the matron's screen."

[Window B: Approvals. The request is there as a card.]

> "She sees what's being asked, and who's asking. She approves —"

[Approve. Back to Window A's board: elective cancelled, emergency purple.]

> "— and in one motion, the elective is cancelled with a recorded reason —
> 'displaced by emergency' — and the trauma case is in. Open either case:
> the history shows the whole chain — who requested, who approved, what got
> moved, all stamped as one event. If the family asks why an operation moved,
> or an auditor asks who decided — the answer is right there, and nobody can
> edit it afterwards. Not even us."

> "And the rule underneath: the person who asks can never be the person who
> approves. The system won't allow it — it's not a policy memo, it's how the
> database works."

---

## Act IV — Same screen, different eyes (2 min)

[Window B: sign out, sign in as dr.mbeki, open the board, click a card.]

> "One more thing about privacy, because POPIA will be on your minds. This is
> a clinician's account — same screen, and now the procedure and surgeon are
> visible. Nothing about the page changed. The database gives each person
> exactly what their role allows, and an analyst can measure everything
> you're about to see — without ever seeing who any patient was."

---

## Act V — The numbers, and making your own screen (4 min)

[Window A → Theatre analytics.]

> "Three weeks of history. Cases by theatre. Cases per day. And these two:
> **cancellations by reason** — your cancellations become countable, with
> causes; the biggest reason here is authorisation declined, which is exactly
> what the at-risk queue attacks. And **overrun minutes by theatre** —
> planned versus actual. One deliberate choice: nothing here ranks surgeons.
> Theatres and specialties, yes. Individuals, no. That's a labour-relations
> decision as much as a technical one."

[Sidebar → New screen. Build it live, fast: title "My emergencies", queue,
theatre_case, tick a few columns, filter urgency, Save.]

> "Last thing, and then I'll stop clicking. Your theatre matron wants her own
> list — emergencies only. She builds it herself. No developer, no ticket,
> no waiting on us. Thirty seconds, and it's hers — and if she shares it,
> whoever opens it still only sees what *their* role allows."

---

## The close — 3 minutes, two handouts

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
| **"Where's the anaesthetist? The scrub team?"** | "The honest answer: we don't have your rosters yet, and a system that *pretends* to know who's on shift is worse than one that says it doesn't. The day your roster export lands — that's on the data checklist — staff conflicts switch on, using the same collision engine you just watched refuse a double-booked theatre." |
| **"Equipment — the C-arm, the sets?"** | "Same principle and same mechanism: equipment is a bookable thing with a schedule, exactly like a theatre. It's pilot scope, enabled by your asset list and CSSD data. And your sterile kits are batches with expiry dates — the platform already runs precisely that shape for hospital pharmacy stock." |
| **"Can it predict case durations / cancellations?"** | "That's the eight-week conversation. Give us two to three years of scheduled-versus-actual times — page one of the checklist — and duration prediction becomes a measured deliverable, not a promise. We refuse to demo a model trained on fake data." |
| **"Does it integrate with our HIS / Epic / our PAS?"** | "It's an overlay: it reads exports from what you run and replaces nothing. Today: file exports and HL7 messaging. Discovery's first deliverable is a validation report on your actual extract — per field, what parses and what doesn't — before anything else happens. FHIR is on the adapter roadmap when you need it." |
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
- [ ] Full run against a timer: target 22 min, hard stop 25
- [ ] Both windows pre-signed-in; date picker touched once before starting
- [ ] Once per day: kill the browser mid-Act II and recover without breaking stride
- [ ] The two handouts printed and in reach *(one-pager still needs your rand amounts)*
- [ ] Last words before the room, every time: the gate is green — `bash scripts/verify.sh`
