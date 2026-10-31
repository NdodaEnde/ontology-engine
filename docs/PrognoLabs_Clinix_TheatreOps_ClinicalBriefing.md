# The theatre list, coordinated — a briefing for theatre teams

**Progno Labs** · prepared for the clinical and theatre teams of Clinix Health
Group · 2026-08-24
*Four pages. No pricing, no jargon — this is about your morning, and what your
input would shape.*

## The morning this is about

It is 06:45. The list for today is printed, but the phone is already going.
One theatre has two cases booked into the same slot — nobody knows how, and it
will be discovered properly only when the second patient arrives. A case on
this afternoon's list still has no medical-aid authorisation; the first anyone
will hear of the decline is when the scheme's letter surfaces, after the
patient has been starved and prepped. Overnight, an emergency went into
Theatre 1 and an elective quietly fell off the list — the surgeon wants to
know who made that call, the family wants to know why, and the answer lives in
somebody's memory of a corridor conversation.

None of this is anyone's failure. It is what happens when the list lives in a
spreadsheet, a diary, a whiteboard and several phones at once — no single
place that everyone reads, and no place at all where decisions leave a record.

That coordination gap is the whole problem we set out to work on. Not clinical
care, not your notes, not your systems — just the list, made trustworthy.

## What we built — five moments

A working system was shown live to Clinix leadership on 24 August 2026,
running end to end on **synthetic (invented) patients** — no real data is
involved at this stage, deliberately. What it does is easiest to tell as the
five moments from that demonstration.

**1 · One board everyone reads the same way.** Every theatre, every case,
today, on one screen: each row a room, each card a case. Green means ready;
amber means the authorisation hasn't come back; purple means emergency. The
numbers at the top — booked, ready, awaiting authorisation, utilisation — are
counted live from the same cards, so the summary can never disagree with the
board. Alongside it sits the screen we suspect matters most: **every scheduled
case whose authorisation is still pending, soonest first** — the phone-around,
replaced by a list you can act on before it becomes an empty theatre.

**2 · A booking that cannot collide.** Book a case into a free slot and it
simply books. Book into a taken slot and the system refuses — naming the exact
case that holds the slot and offering the free times that day, one click to
take one. The refusal doesn't come from the screen being careful; the database
underneath allows exactly one booking per slot, so the same "no" applies to
anyone and anything that tries. Two people can no longer book the same theatre
at the same time. Not "shouldn't" — cannot.

**3 · The emergency, and who decides.** When a trauma case needs a theatre
that holds an elective, someone's operation is about to be displaced — and
that call should not belong to whoever happens to be at the keyboard. So the
clerk's screen can only *request* the emergency; nothing on the list moves
until the theatre matron approves it on her own screen. On approval, the
displacement happens in one motion: the elective is cancelled with a recorded
reason, the emergency is in, and the whole chain — who asked, who approved,
what moved — is written as one permanent record that nobody can edit
afterwards, including us. The person who asks can never be the person who
approves; the system will not allow it.

**4 · The same screen, different eyes.** A booking clerk runs the entire
day's board without ever seeing a procedure, a surgeon's name or a patient's
identity — the database itself declines to hand those fields to that role. A
clinician signing in sees the clinical fields; an analyst can measure
utilisation and cancellations without ever seeing who any patient was. This is
how the system approaches POPIA: not a policy document, but a database that
gives each role exactly what it is permitted and nothing more.

**5 · Cancellations become countable — and nobody is ranked.** Every
cancellation carries a coded reason; every completed case carries its planned
and actual times. So the questions that matter — what is actually cancelling
our lists, where does the day run over — get answers with causes attached.
And one boundary we have set deliberately: **the system does not rank
surgeons, and will not.** Theatres and specialties are measured; individuals
are not. We think trust in a tool like this dies the day it becomes a
performance league table, so we have ruled that use out.

## What it is not

- **Not an EMR, and not a patient record.** It holds bookings, readiness and
  decisions — never clinical notes.
- **It replaces nothing.** It is an overlay: it reads exports from the systems
  the hospital already runs. Patients are registered where they are registered
  today; the booking simply points at that record.
- **Not a surveillance tool.** No surgeon rankings, no individual league
  tables — see above.
- **Not live on real data.** Everything so far runs on synthetic patients, and
  will until a signed agreement (with Clinix named as responsible party) says
  otherwise. We regard that restraint as part of the product.

## What we would ask you

This is the part that matters. The system you have just read about was built
from the outside; the people who run theatre lists know things we cannot. If
a conversation happens, these are the questions we would bring — and your
answers would directly shape what gets built:

- What does your morning actually look like — where does the list live today,
  and where does it go wrong first?
- When a case is delayed or cancelled, what reasons do you actually record —
  and what reasons *should* exist that currently have nowhere to be written?
- How does an emergency really get inserted at 02:00 — who is called, who
  decides, and what happens to the case that loses its slot?
- What would the theatre matron need to see on a phone, standing in a
  corridor, for the approval step to be genuinely usable?
- What readiness checks — consent, bloods, pre-op — would you want a booking
  to carry, and who ticks them?
- What would make you distrust a system like this — and what would it have to
  prove first?

Nothing about your workflow is assumed; that is what a discovery conversation
is for.

*Progno Labs (Pty) Ltd · Luzuko Bhungane*
