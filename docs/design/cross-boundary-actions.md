# Cross-boundary actions: outbox, reconciliation, compensation

**Status:** design note. Nothing here is built.
**Date:** 2026-08-18
**Scope:** core engine (`ontology_engine/`), all packs.
**Prompted by:** the Supply Chain pack spec, whose actions all write into systems
we do not own. The defect is not the pack's — every vertical has it latently.

---

## 0. The short version

The engine already has two rules about where work may happen. **No external or slow
I/O may occur while row locks are held** ([engine.py:100-102](../../ontology_engine/engine.py#L100-L102)).
**Slow and external work belongs at propose time, before the execution transaction**
([proposals.py:24-27](../../ontology_engine/proposals.py#L24-L27)).

Delivery into a system we do not own is neither. It cannot happen at propose time,
because the decision has not been made yet. It cannot happen under the locks,
because that means holding row locks across a network call to a system whose
latency we do not control. And it must not happen at all if the transaction rolls
back.

Those two rules therefore entail a third place, and only one: **after the commit,
from a durable record written inside it.** That is the outbox. It is not a gap
being patched — it is the rule the first two rules already imply, written down.

Everything below is the consequence.

## 1. The defect

The action engine's guarantee is stated at the top of
[engine.py](../../ontology_engine/engine.py):

> the audit row is written in the SAME transaction as the mutation, so they
> commit or roll back together.

That guarantee is real, and it holds — for mutations inside our Postgres. It
says nothing about a mutation in somebody else's system, because there is no
shared transaction with SAP, a WMS, a TMS, or a clinical pharmacy stock system.

Every action in the Supply Chain spec crosses that boundary: *reallocate stock*
writes a transfer order into the client's ERP; *raise purchase order* calls a
procurement API; *quarantine batch* flips a status in a WMS. The same is true of
actions already contemplated elsewhere — a City Power dispatch, a fleet
instruction. Today the engine has no answer to the question a client's CIO asks
in minute twenty of a technical review:

> *Your system says the stock moved and ours didn't. Then what?*

The honest current answer is: nothing. There is no record that delivery was
attempted, no state distinguishing "not sent" from "sent, outcome unknown", and
no path from an ambiguous outcome back to certainty. An `audit_log` row asserting
a mutation that the target system never accepted is worse than no row, because it
is *confidently* wrong, and the entire commercial claim rests on the audit log
being trustworthy.

## 2. The engine already implies the answer

This is not a new principle. It is the existing principle followed one step
further.

[engine.py:100-102](../../ontology_engine/engine.py#L100-L102) states the rule:

> `apply()` re-validates against current state and performs the mutation.
> **No external/slow I/O happens here — locks are held.**

and [proposals.py:24-27](../../ontology_engine/proposals.py#L24-L27) names where
slow work belongs instead:

> Any slow/external work (an LLM step, a supplier-API enrichment) belongs
> HERE — at propose time, outside any execution transaction — never under the
> row locks held during execution.

So the engine already has two places for work: *before the decision* (propose
time, slow I/O allowed) and *at the decision* (locked, fast, local only).
Delivery into a foreign system is neither. It is work that must happen **after
the commit**, because it must not happen at all if the commit rolls back, and it
cannot happen inside the commit without holding row locks across a network call
to a system whose latency we do not control.

That third place is the outbox. The design below is what the existing rules force,
not a new architecture bolted alongside them.

## 3. Two declarations, one gate

An action's cross-boundary behaviour cannot be chosen at dispatch time. It is
determined by two facts that must be declared up front and checked before the
action is ever registered as available.

### Axis 1 — compensability (a fact about the *action*)

Can the effect be undone by a subsequent action of our own?

| Value | Meaning | Example |
|---|---|---|
| `compensatable` | A reversing action exists and is always available. | Reallocate stock — issue the reverse transfer. |
| `semi_compensatable` | Reversible only within a window or under conditions. | Raise PO — cancellable while uncollected, not after. |
| `not_compensatable` | Once accepted, it cannot be undone by us. | Quarantine/release batch; anything with a regulatory or clinical consequence. |

### Axis 2 — verifiability (a fact about the *binding*, not the action)

Can we ask the target system whether our action landed?

| Value | Meaning |
|---|---|
| `verifiable` | The connector exposes a read path, filterable by a reference we control, that answers "do you hold a record carrying `invocation_id` X?" |
| `not_verifiable` | No such read path — either none exists, or our reference never lands in a field the target will return. |

Verifiability is a property of the **connector binding**, not the action type.
The same *raise purchase order* action is verifiable against one client's SAP and
not against another's Syspro instance with a locked-down integration surface. It
is therefore discovered at binding time — the same pre-flight moment as
`source_tier` and `latency_class` (see the v0.2 pack respec). Two declarations,
one gate.

### The resolution matrix

The dispatch strategy is not chosen; it is *derived* from the pair.

| | `verifiable` | `not_verifiable` |
|---|---|---|
| **`compensatable`** | Fire-and-reconcile. Safe: UNKNOWN resolves by query, duplicates reverse. | **Synchronous only.** UNKNOWN can never be resolved, so every retry is a coin flip. |
| **`semi_compensatable`** | Fire-and-reconcile; compensate on a confirmed duplicate, within the window. | **Synchronous only.** |
| **`not_compensatable`** | Synchronous confirm-or-fail. Reconciliation is available as a safety net but must never gate a retry. | **Synchronous confirm-or-fail with a mandated human fallback path.** No automated retry, ever. |

Two consequences worth stating plainly, because they are the reason this is a
matrix and not a flag:

- **`not_verifiable` collapses the whole row to synchronous**, regardless of how
  benign the action looks. If we cannot ask whether it happened, an UNKNOWN state
  is permanent, and a permanent UNKNOWN with an automated retry behind it is a
  duplicate-generator. Non-verifiability is the binding constraint, not
  irreversibility.
- **`not_compensatable` + `not_verifiable`** is the regulatory case
  (*quarantine batch* against a WMS with no queryable status history). The
  correct design is a synchronous call that either confirms or fails loudly, plus
  a **declared human fallback** — a named role, a defined out-of-band procedure,
  and a Task that cannot be closed without an explicit outcome. Getting this wrong
  on a recalled pharmaceutical lot is a regulatory event, not a bug.

The engine must **refuse to register** an action whose declared strategy is
inconsistent with its binding — a fire-and-reconcile action against a
`not_verifiable` binding is a startup error, exactly as a real-time workflow
against a monthly-extract feed is a startup error.

## 4. The dispatch state machine

The outbox row is written **in the same transaction as the mutation and the audit
row**, which is the point: the existing atomicity guarantee is extended to cover
the *intent to deliver*, not the delivery itself. If the transaction rolls back,
the intent to deliver rolls back with it. There is no window in which we have
delivered something we did not record, or recorded something we will never
attempt.

```
                    (same txn as mutation + audit)
                                 │
                                 ▼
                             PENDING
                                 │  dispatcher claims
                                 ▼
                           DISPATCHED ───── ack ─────▶ CONFIRMED   (terminal)
                                 │
                                 ├── explicit rejection ──▶ FAILED (terminal)
                                 │
                                 └── timeout / ambiguous ─▶ UNKNOWN
                                                              │
                                                    reconciliation query
                                                              │
                                              ┌───────────────┼──────────────┐
                                              ▼               ▼              ▼
                                          CONFIRMED       PENDING        UNRESOLVED
                                        (it landed)   (it did not,      (cannot tell —
                                                       safe to retry)    human only)
```

Rules that make the machine worth having:

- **A timeout lands in `UNKNOWN`, never in `FAILED`.** A timeout is an absence of
  information, not evidence of non-delivery. Collapsing the two is the single
  most common way distributed write paths create duplicates.
- **`UNKNOWN` never retries directly.** The only legal transition out of
  `UNKNOWN` is via a reconciliation query. Retry is permitted only from the
  `PENDING` that reconciliation *proves* is safe.
- **Idempotency key is `invocation_id`.** No new identity concept is needed. It
  already exists, is already a UUID minted inside the mutation transaction at
  [engine.py:104](../../ontology_engine/engine.py#L104), and is already the value
  every audit row for one action shares. It is carried into the target system as
  a client reference and is the key the reconciliation query filters on. Where a
  target system has no field that will hold and return it, that binding is
  `not_verifiable` — which is precisely the discovery the binding-time check is
  for.
- **`UNRESOLVED` is terminal for the machine and open for a human.** It is the
  state where the target cannot tell us, and it must never be silently retried
  or silently abandoned.

### 4.1 The proposal store does not track delivery

**Decision: the proposal's state machine is not extended to cover delivery.**

The tempting question — "when is a proposal *executed*, at commit or at
`CONFIRMED`?" — is malformed, because it assumes the proposal owns the delivery
lifecycle. It must not. Two state machines tracking one delivery is how they
drift, and a proposal claiming `executed` while its outbox row sits in `UNKNOWN`
is precisely the *confidently wrong* record §1 exists to prevent.

The split:

- **The proposal's terminal state is the moment the organisation's decision
  becomes irrevocable** — the approval flip and the outbox row committing
  together, which is already what
  [proposals.py:45-80](../../ontology_engine/proposals.py#L45-L80) does in one
  transaction.
- **Delivery status lives solely on the outbox record**, reached by join through
  `invocation_id`.

A proposal is therefore never "executed". It is *approved, delivery CONFIRMED* or
*approved, delivery UNKNOWN* — one fact per store, composed at read time, never
copied. Nobody ever reconciles a proposal that claims delivery against an outbox
that disagrees, because the proposal never claims it.

This costs nothing to adopt, because the schema already has the right shape:
`proposal.status` is `CHECK (status IN ('pending','approved','rejected'))`
([db/fixtures.sql:145](../../db/fixtures.sql#L145)) — there is no `executed`
state anywhere in the codebase — and `resulting_invocation_id`
([proposals.py:77-79](../../ontology_engine/proposals.py#L77-L79)) is already the
join key. So this section is a **prohibition, not a migration**: never add an
`executed` status, and retire the word from our vocabulary, because its ambiguity
is the whole problem. `approved` already makes no claim about delivery, which is
exactly the property we want.

It also keeps the §5 rule single-homed: the Alert hangs off the outbox record,
because that is the only store that knows delivery failed.

## 5. `UNKNOWN` is not a queue, it is an Alert

An `UNKNOWN` with no owner and no deadline is a silent backlog, and silent
backlogs are how this class of system fails in production without anyone noticing
until reconciliation season.

Therefore: **an outbox row in `UNKNOWN` (or `UNRESOLVED`) beyond its declared SLA
raises an Alert**, with an owner and a due time, into the same alert queue humans
already watch.

This is deliberately self-referential and it is the cheapest good decision in the
note. The engine's own failure states become first-class objects in the ontology,
which means:

- No second operations surface to build, monitor, or forget about.
- Delivery failure is triaged by the same people, in the same interface, with the
  same closure discipline as a stock-out or a cold-chain breach.
- The reliability of our own write path becomes *measurable* on the same footing
  as everything else we ask a client to measure.

## 6. What the pilot does instead — and why it is the test harness

The first pilot is scoped **recommend-and-instruct**: the platform recommends and
instructs, the client's team executes in their own system, and every instruction
is tracked to closure. No automated write-back exists, so none of the machinery in
§4 is on the pilot's critical path. That is a deliberate maturity sequence, not a
concession — and it should be stated plainly to the buyer rather than hidden.

The non-obvious consequence: **the pilot exercises the reconciliation half of this
design at zero additional integration cost.**

Verification needs only a *read* path into the client's system, and read access is
far easier to negotiate than write access — it clears security review faster, it
touches no change-control process, and it puts nothing at risk. So during the
pilot, every human-executed instruction can be reconciled exactly as an automated
one would be: *the human says they executed it; does the target system agree?*

That gives us, before any automation is priced:

- **Empirical verifiability per connector.** Which actions we can actually confirm,
  measured rather than assumed.
- **Observed reconciliation latency and failure modes**, on the client's real
  systems rather than a vendor's datasheet.
- **A phase-2 quote priced off facts** — "we reconciled N instructed movements
  against your WMS; three action classes came back non-verifiable; here is what
  those cost to automate" — instead of a guess that gets sent back for revision.

Closure must therefore be three-state, not binary:

| Outcome | Captured |
|---|---|
| `executed_as_instructed` | — |
| `executed_with_variance` | reason code (controlled vocabulary) + what changed (free text) |
| `not_executed` | reason code (controlled vocabulary) + why (free text) |

Controlled vocabulary **plus** free text, never free text alone. Free text alone
yields anecdotes; the phase-2 argument ("83% executed as instructed, and here are
the three systematic variance reasons") has to be computable. The free text is what
we mine at the end of the pilot to find the reason code we failed to anticipate.

Note the symmetry, because it is the phase-2 sales argument in miniature: in
recommend-and-instruct mode the "outbox record" *is* the issued instruction, and
`CONFIRMED` *is* the human's three-state closure. The proposal/delivery split in
§4.1 is therefore not phase-2 machinery arriving early — it is the shape the pilot
already has, with a human standing where the dispatcher will later stand.
Automation swaps the executor, not the bookkeeping.

Two things depend on this being built for the pilot, and neither can be
backfilled: the **measured delta** (a fixed-fee measured pilot in which humans
quietly improvised is measuring the wrong intervention) and the **training set**
for phase-2 automation.

## 7. Registry changes required

New structured columns.

**Standing answer to "why not just reuse `side_effect`?"** — because that one
free-text field is already consumed by two unrelated downstream systems for two
different purposes: the tool description handed to a model in
[llm_bridge.py:49](../../ontology_engine/llm_bridge.py#L49), and the POPIA purpose
string in [privacy.py:96-99](../../ontology_engine/privacy.py#L96-L99). It is
overloaded at N=2, with two implicit schemas, no declared owner, and no way for
either consumer to detect that the other changed the convention. Adding delivery
semantics makes it three. A field that means whatever its most recent writer
intended is not a field, it is a comment — and this is the general answer whenever
the question comes up again, which it will.

On `action_type` (a property of the action):

- `compensability` — enum, not null.
- `compensating_action` — nullable ref to another `action_type.api_name`; required
  when `compensability <> 'not_compensatable'`.
- `fallback_role` — nullable; required when the derived strategy is
  synchronous-with-mandated-fallback.
- `delivery_sla_seconds` — feeds the `UNKNOWN`-raises-an-Alert rule in §5.

On the connector binding (a property of the client instance, not the pack):

- `verifiability` — enum, not null.
- `verification_query_ref` — required when `verifiable`.
- `reference_field` — where `invocation_id` is written in the target system.

New table `action_outbox` — `invocation_id` (FK-ish soft ref, per the governance
store's polymorphic convention), `action_api_name`, `binding_id`, `state`,
`attempts`, `first_dispatched_at`, `last_checked_at`, `resolved_at`,
`payload`, `target_reference`. Appended, never deleted; state transitions are the
only mutations.

`ActionType` in [registry.py:11-20](../../ontology_engine/registry.py#L11-L20)
gains the corresponding fields, and the pre-flight check that derives the strategy
from the matrix in §3 runs at pack-enable time.

## 8. Costs, stated plainly

- **The dispatcher is the first background daemon in the system.** Today the
  runtime is FastAPI plus pytest — nothing long-running. A worker brings
  at-least-once delivery semantics, poison-message handling, dead-lettering,
  liveness monitoring, and a deployment surface that does not currently exist.
  This is the largest hidden cost in the note and the main reason not to build it
  before a client is paying for automation.
- **Database-per-client multiplies it.** Per the tenancy decision, there is no
  `client_id` column; a dispatcher is therefore per-tenant, or one process with a
  fleet of connections and the same deterministic-order, halt-on-first-failure
  discipline the migration fleet already applies.
- **Every connector must now answer a question it did not before** ("can you be
  asked whether this landed?"), which lengthens binding work and will occasionally
  produce an unwelcome answer. That is the point: the unwelcome answer is much
  cheaper in week one than in month six.

## 9. What this note does not authorize

**Write the note; do not build the outbox.** The pilot is recommend-and-instruct,
which takes every part of §4 off the critical path. Building it now would be
building ahead of a customer — the failure mode this whole design conversation
started by rejecting.

What *is* in scope for the pilot, because it is cheap and cannot be backfilled:

1. Three-state closure with controlled vocabulary (§6).
2. Reconciliation as a **read-only** check against human-executed instructions (§6)
   — the empirical verifiability survey.
3. `verifiability` recorded per connector at binding time, even though nothing
   automated consumes it yet (§7).

Everything else waits for the phase-2 sale that this pilot's data is designed to
make.

## 10. Open questions

- **Reconciliation query cost.** A per-`UNKNOWN` query is fine at pilot volume.
  At scale, does it batch? Some targets will only answer per-record.
- **Partial multi-row actions.** `_run` can produce several mutations under one
  `invocation_id` ([engine.py:104-107](../../ontology_engine/engine.py#L104-L107)).
  Is that one outbox row or several? One row is simpler and matches the audit
  model's "one invocation, many targets"; several allows partial confirmation.
  Leaning one row with per-target confirmation state.
- **Compensation authorization.** Does firing a compensating action re-run the
  proposer/approver gate? Almost certainly yes — a reversal is a mutation with its
  own audit row — but it must not deadlock against the original.
