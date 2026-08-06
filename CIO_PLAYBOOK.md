# CIO meeting playbook

For the Clinix Health Group technical meeting. The CEO bought the vision; **the
CIO is not buying a vision.** He is deciding whether letting you near his data
will cost him his weekend.

Different meeting, different language.

---

## The single biggest mistake to avoid

**Do not lead with the Canon.** No "ontology", no "digital twin", no "systems of
understanding" in the first ten minutes. That vocabulary is for a board; to a CIO
it sounds like a vendor who has not thought about integration.

Lead with plumbing. Earn the concepts later, if at all.

| Say this | Not this |
|---|---|
| "We read a nightly file from your PAS" | "We ingest into an enterprise ontology" |
| "Your data stays in Postgres, in South Africa" | "A unified semantic framework" |
| "Nobody can see patient names unless you grant it" | "Governed intelligence layer" |
| "Eight weeks, one number, then you decide" | "A transformation programme" |

---

## The three explanations

Rehearse all three. You will need whichever one he asks for.

### Ten seconds
> We take a copy of data you already have, connect it into one model, and answer
> a question you currently answer with a spreadsheet. We don't touch your
> systems.

### Sixty seconds
> Your data is spread across systems that each do their job well, but none of
> them can answer a question that crosses two of them. So people export to Excel
> and model it by hand.
>
> We take a read-only extract, load it into a model of how the hospital actually
> works — patients, admissions, wards, beds — and put a governed layer on top:
> every read is permission-controlled by the database itself, and every change
> is recorded with who did it and why.
>
> Nothing you run gets replaced. Nothing writes back to your systems. For the
> first project we don't even need patient names.

### Five minutes — the whiteboard

Draw exactly this, left to right:

```
  YOUR SYSTEMS          US                        YOUR PEOPLE

  [ PAS / EHR ] --\
                   \
  [ Theatre    ] ----> [ nightly read-only ] --> [ one model ] --> [ answers ]
                   /      no write-back            + security       + audit
  [ Finance    ] --/
```

Say four things while drawing, in this order:

1. **"Arrows only go one way."** Read-only. We never write back. If we vanish,
   nothing of yours changes.
2. **"One model."** This is where the value is — the questions your teams can't
   answer today are the ones that cross two systems.
3. **"Security is in the database, not in our app."** Postgres withholds
   protected columns from roles that lack clearance, so our API cannot leak them:
   it never receives them.
4. **"Everything is recorded."** Every change, who made it, what it was before,
   in the same transaction as the change. The record cannot be edited afterwards
   — even by us.

Then stop talking and ask: **"Which of those worries you most?"** His answer
tells you what the rest of the meeting is about.

---

## What we do / what the platform does / how we work

He asked for these three separately. Keep them separate.

**What we do.** We are a small, forward-deployed team. We come in, take one
painful question, and answer it with your own data in eight weeks. We do not
sell a licence and leave you to implement it.

**What the platform does.** It makes data from separate systems answer questions
together, under controls a hospital can defend to a regulator: permissions
enforced by the database, personal information masked by default, every change
audited, every decision requiring approval recorded with who approved it.

**How we work.** One pain point. One number, measured before we start. Eight
weeks. You keep your systems, and you keep your data — it is in standard
Postgres and you can take a copy any day.

---

## The twelve questions, and your answers

### 1. "What do you need from us?"
A read-only extract, a named decision, and about four hours of your analyst's
time across eight weeks. For the bed work: admissions, discharges, transfers,
ward, bed, specialty, elective-or-emergency. **We do not need names.**

### 2. "Do we have to change anything?"
No. Read-only. No agents installed, no schema changes, no write-back.

### 3. "How do you get the data?"
Whichever is easiest for you: a nightly file drop to a secure location, or an
HL7 v2 ADT feed if you already have an interface engine. File is faster to start
and we can switch later. A read-replica works too if your DBA prefers it.

### 4. "Where does it live?"
South Africa. One PostgreSQL database per client — physically separate, not a
shared database with a customer column. Encrypted in transit.

### 5. "Who can see it?"
Access is by role, and the *database* enforces it, not our application.
Protected columns are simply not returned to a role without clearance — so even
a bug in our code cannot leak them. Revoking someone's access takes effect on
their next request, not when their session expires.

### 6. "What about POPIA?"
Hand him `POPIA.md`. Then say the part that matters:
> You remain the responsible party. We are an operator under section 21 — we
> process only on your instruction, never for our own purposes, and never across
> clients. And for this first project the extract can be pseudonymised, so the
> question is much smaller than it looks.

Mention the generated register: our data inventory is produced from the same
configuration that enforces the masking, so it cannot drift from reality.

### 7. "What happens if you disappear?"
> Standard PostgreSQL, no proprietary formats. Take a dump any day. If we vanish
> tomorrow you keep everything, readable, with the audit trail intact.

Offer source escrow if he pushes. Do not oversell your longevity — he will not
believe it, and the data answer is stronger anyway.

### 8. "Who else uses this?"
Nobody yet — Clinix would be first. **Own it, then reframe:**
> That's why the first project is small, fixed, and measured. You're not betting
> on us; you're spending eight weeks to see one number move.

Never invent a reference customer. He will check.

### 9. "How big is your team?"
Small. Say so. Mitigation: standard technology any Postgres or Python engineer
can pick up, a written operations runbook, no proprietary formats, escrow if
required.

### 10. "What does it cost?"
Have one number ready for the pilot and a shape for what comes after. Never
improvise pricing in the room.

### 11. "How long?"
Eight weeks from data access — not from signature. Say that distinction out
loud; data access is usually the slow part and it is on his side.

### 12. "What if it doesn't work?"
> Then you have a model of your own admissions data, a documented answer to the
> bed question, and you stop. That's the deal — one project, then you decide.

---

## Questions to ask him

A CIO trusts someone who interrogates the problem rather than pitching past it.

1. Which system is the source of truth for admissions and discharges — and does
   it record **ward transfers**, or only admit and discharge?
2. Can you produce a flat-file extract, or do we go through your interface
   engine?
3. Who signs off on data leaving your estate, and how long does that usually
   take?
4. What does the CFO's bed model assume today? Is it average length of stay?
5. Is there a bed decision already scheduled that we could aim at?

**Question 4 is the one to land.** If the answer is "average length of stay",
say this:

> That's the part we'd expect to improve on. Occupancy isn't driven by the
> average — it's driven by the variance, the long stays. A model built on the
> mean systematically under-predicts your peaks, which is why wards feel full
> more often than the spreadsheet says they should.

That single sentence is the most credible thing you can say in the meeting,
because it explains something he has already observed and cannot currently
account for.

---

## What good looks like at the end

In rough order of value:

1. A named pain point **with a current number attached**
2. Agreement on the extract, and who produces it
3. A date for data access
4. The name of the person who approves data leaving
5. Agreement to review the operator agreement

If you leave with 1 and 3, the meeting succeeded. If you leave with only
enthusiasm, you have another meeting, not a pilot.

---

## Things that will go wrong, and what to do

**"Send us your infosec questionnaire response."** Expected. `POPIA.md` and
`ARCHITECTURE.md` answer most of it. Where the answer is "we don't have that
yet" — no HA, no metrics, small team — write exactly that. **A questionnaire
caught inflating an answer ends the deal; an honest gap almost never does.**

**"Our data is a mess."** Good — say so out loud. Our ingest rejects bad records
with a reason instead of silently dropping them, and the dry run reports what
would break before anything is written. Offer to run it on a sample in week one.
Turning his objection into your week-1 deliverable is the strongest move
available.

**"Can we start with something smaller?"** Yes, if it still has a number. Say
no if it doesn't — a pilot without a baseline can't be judged, and an unjudgeable
pilot never expands.

**He goes quiet and technical.** That's engagement, not resistance. Answer
precisely, and when you don't know, say "I don't know, I'll confirm by Friday"
— then do.
