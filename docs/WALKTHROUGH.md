# The platform, walked through

*For Luzuko, 2026-08-22. Plain language, no code. Follow one booking through
the whole machine and you will have seen everything.*

---

## 1. What it is, in one breath

A hospital, a water utility and a pharmacy supply chain run on the **same
engine**. Nobody wrote hospital software. Someone wrote down, as data, *what a
hospital is* — patients, wards, theatres, bookings, and the rules about them —
and the engine turned that description into real database tables with
security attached, an API, and screens. That description is a **pack**. The
engine never changes; only the pack does. That is the whole thesis, and
everything below is a consequence of it.

The claim the platform has to earn is that data is **governed**: every read
is decided by the database, every write passes a gate, and everything that
happened is recorded *in the same transaction* that made it happen.

## 2. One booking, end to end

Follow a theatre case — say a hernia repair in Theatre 2 tomorrow at 10:00 —
from the moment the pack describes it to the moment a chart counts it.

**It is declared.** The healthcare pack says: there is a thing called a
`theatre_case`; it has a case number, a start and end time, a status, an
urgency; `procedure_text` and `surgeon` are personal information; it is linked
to a theatre and to a patient. That is rows in a registry, not code.

**Its table is generated.** The schema generator reads the registry and
builds a real Postgres table — with the right types, the links as foreign
keys, and the security already attached: the personal columns are
*physically unreadable* by the general role. Run the generator twice and the
second run does nothing; change the declaration and it reconciles the
difference, refusing anything destructive without an explicit flag. That is
also how every client's database is upgraded.

**It is booked through an action.** The pack declares `book_case` with a
contract (the parameters it takes) and a function (what it does). A clerk
submits it. The engine validates the parameters against the contract, then
**locks the theatre row** so that no other booking into that theatre can
proceed at the same instant, then re-checks the world *as it is now* — is the
theatre open, does anything overlap — and only then writes. Two clerks who
hit the same slot at the same second get exactly one booking and one refusal
that names the winner and offers the free gaps. The refusal is the database's
decision, not the screen's manners.

**Its audit row is written in the same transaction.** The booking and its
audit record commit together or not at all. The audit log is append-only —
the database refuses updates and deletes, even from the table owner. If a
matron later approves an emergency that displaces this case, the cancellation
and the emergency booking share one invocation id: the bump and what it
bumped are permanently tied.

**Some actions are gated.** `emergency_book` requires approval. Submitting it
creates a *proposal* — nothing moves. The matron approves; the engine
re-validates at approval time (the world may have changed), executes
exactly once even if two people click approve together, and the proposer can
never be the approver. A rejection is recorded as a decision with no audit
row, because nothing happened.

**It is read as the reader.** When the clerk opens the board, the API adopts
the clerk's database role for the query. Postgres decides what columns exist
for that role — procedure and surgeon simply are not there — and, where a
type is row-scoped, which rows exist (a ward manager sees their ward). The
API cannot over-share because it never receives the masked values. The chart
above the board is computed the same way, so it cannot count rows its viewer
may not see.

**It appears on a screen nobody coded.** The pack also declares *screens* as
rows: a board laned by theatre with start and end columns, an at-risk queue,
a schedule, four charts. The console renders any declared screen generically
— the time grid, the case panel, the conflict panel are renderers, not pages.
A clerk can save their own screen in the same way. A form for any action is
generated from its contract.

**It can be ingested instead of typed.** A booking sheet exported from a
hospital's existing system maps onto the same `theatre_case` through a
declared field map — their column names, our registry. Re-run the file and
nothing duplicates. A row that fails is kept for triage with its personal
values already redacted. Every ingested record can answer where it came from:
file, row, run, time.

**It is watched.** Every feed declares a cadence; a cron line runs what is
due in the right dependency order; a feed that falls silent is flagged before
the client notices; the whole thing exposes metrics for alerting.

That is the machine. Everything else is detail.

## 3. The six modules, three lines each

| Module | What it does | Why it matters |
|---|---|---|
| **Registry** | the ontology as data: object types, properties, links, actions, views, sources | the second client costs a pack, not a project |
| **Schema generator** | registry → real tables, declaratively, with RLS and column masking; fleet rollout halts on first failure | security is in the database, not remembered in code |
| **Object runtime** | the read API, role-scoped through RLS; ordering, filtering, aggregation as the caller | the API cannot leak what it never receives |
| **Action engine** | the write side: validate → lock → re-validate → mutate + audit in one transaction; proposals and approvals | no double-booking, no phantom audit, no self-approval |
| **Ingest** | declared field maps, idempotent sync, provenance, redacted rejects, scheduling and health | "overlay, never replace" is a mechanism, not a slogan |
| **LLM bridge** | a model proposes actions and retrieves data through the *same* gate and role as a human | AI that cannot exceed the person it works for |

Woven through all of them: authentication with revocation-by-version, the
redacting governance views, row scoping, the privacy register and subject
access — each enforced by Postgres, each with a test that tries to break it.

## 4. Things that cannot happen

Each of these is a test that attempts the bad thing and fails to do it.

- A mutation commits without its audit row, or vice versa.
- Two concurrent approvals execute an action twice.
- An approver approves their own proposal, or approves without the role.
- An uncleared caller reads a personal value — through the object table, the
  audit log, the proposal store, the reject ledger, provenance, or an LLM tool.
- A caller sees a row they hold no scope for; a forgotten actor fails *closed*.
- Two schedulers double-book a theatre slot.
- A re-run ingest duplicates a record.
- A past token survives a password change.
- The verification gate reports "done" without actually running.

## 5. The packs

**Healthcare** — patients, prescriptions (NAPPI and SA ICD-10 validators,
gated on licence and clinical sign-off), wards, beds, encounters from HL7 v2
ADT feeds, the bed-occupancy model, and now the theatre suite: theatres,
cases, six actions, four screens. POPIA posture throughout: operational fields
open, identity behind the patient link.

**Supply chain** — sites, SKUs, batches with expiry, the alert queue and
instruction workflow with signed closure links and e-mail; the replay analysis
with its no-lookahead rule; the capability engine that refuses a workflow its
data cannot support.

**Water operations** — the ERWAT shape: accredited-lab results, determinands,
limits, exceedance as data.

## 6. Operating it

One database per client — physically, not a column. A control-plane tool
(`oe_admin`) provisions, migrates (fixtures first, then the plan), manages
people, roles and row scopes, runs due feeds, reports feed health. Metrics on
`/metrics`; backups with a rehearsed restore drill; TLS and rate limits at the
edge; the credential lifecycle complete. The one rule that gates every
change: `scripts/verify.sh` must be green — and it now cannot lie.

## 7. Where it stands against Foundry

Ahead on: governance enforced in the database, physical tenancy, declarative
verticals, record-level lineage, point-in-time discipline in the analyses,
time-to-first-value. At parity on: declared applications, governed agency.
Honestly behind on: a free-form analytics workbench, transform pipelines at
scale, petabyte volume. Those three are deliberate — they are where Foundry's
four thousand engineers went.

## 8. What is not there

No hosted deployment yet (the assets exist; the host does not). No POPIA
legal sign-off on deletion versus the audit log. No independent security
review. No live HL7 transport (buy Mirth). No sensor transports for the
telemetry verticals. No staff rosters, no equipment objects, no optimiser —
each refused for a stated reason until the data exists. No branded app yet:
the console is the operational face; an app kit is a later phase.

## 9. The numbers

468 tests, every invariant adversarial. 17 pull requests in four days: the
roadmap; Block A governance; operations; the whole declarative-application
phase with its exit gate passed as a test; the pipeline's self-awareness;
append mode; two review cycles with every confirmed finding fixed; the
theatre pack, its story data, its script, and its screens.

## 10. Questions to think with

- **Product or platform?** The theatre hub is the first thing a buyer can
  *see*. Is the company selling a theatre product that happens to run on a
  platform, or a platform that happens to ship a theatre pack first? The
  pricing, the pitch and the hiring differ.
- **Which vertical second?** Retail is cheapest (supply-chain shape). The
  telemetry verticals now have the ingest mode but not the transports — and
  each needs a buyer in the room before a pack is worth writing.
- **Where does the console stop and an app begin?** Today's console is the
  operator's face for every pack. A branded, per-vertical app is the roadmap's
  app kit. When a client asks "is this the final UI?", what is the answer you
  want to be able to give?
- **What is the engagement shape?** Discovery → pilot → production, branch-
  priced, never per-patient — the structure is drafted; the numbers are yours.
- **What should a reviewer try to break first?** The governance claims are
  the moat; the security review is the proof a CIO will believe. Booking it
  is on the critical path and on nobody's calendar but yours.
