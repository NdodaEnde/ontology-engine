"""The proposal lifecycle — the approval gate.

Exactly-once execution is enforced by an ATOMIC status transition: the
UPDATE ... WHERE status='pending' both locks the proposal row and acts as the
guard. Two concurrent approvals: one wins the UPDATE; the other blocks on the
row lock, then re-evaluates the WHERE against the committed row, matches zero
rows, and raises AlreadyDecided. A double-click cannot run the action twice.

approve() runs the approval flip AND the execution in ONE transaction, so a
failed execution (e.g. re-validation failure) rolls back the flip too — the
proposal stays 'pending' and is retryable.
"""

import psycopg
from psycopg.rows import dict_row

from . import engine
from .errors import (AlreadyDecided, LockTimeout, NotAuthorized, SeparationOfDuties,
                     UnknownFunction)
from .functions import get_function
from .registry import authorize_proposer, load_action_type, user_has_role


def propose(conn, action_api_name, params, proposed_by, target_type=None, target_id=None):
    """Persist a pending proposal and STOP. Nothing is mutated.

    Any slow/external work (an LLM step, a supplier-API enrichment) belongs
    HERE — at propose time, outside any execution transaction — never under the
    row locks held during execution."""
    at = load_action_type(conn, action_api_name)
    engine.validate_params(params, at.params_schema)   # validated at propose time
    with conn.transaction():
        cur = conn.cursor(row_factory=dict_row)
        authorize_proposer(cur, at, proposed_by)       # may this actor even ask?
        # ...and about these rows? The approver is checked again at execution;
        # this stops a W1 user filling a W2 approver's inbox. A function this
        # process has not loaded cannot name its targets — and cannot execute
        # either, so approval fails anyway.
        try:
            fn = get_function(at.function_ref)
        except UnknownFunction:
            fn = None
        if fn is not None:
            engine.require_in_scope(cur, proposed_by, fn.lock_targets(params))
        cur.execute(
            """INSERT INTO proposal
                   (action_api_name, target_type, target_id, proposed_params, proposed_by)
               VALUES (%s, %s, %s, %s, %s)
               RETURNING id""",
            (action_api_name, target_type, target_id, engine._json(params), proposed_by),
        )
        return cur.fetchone()["id"]


def approve(conn, proposal_id, approver, lock_timeout_ms=engine.DEFAULT_LOCK_TIMEOUT_MS):
    """Approve AND execute, atomically. Returns the resulting invocation_id."""
    with conn.transaction():
        cur = conn.cursor(row_factory=dict_row)
        engine.set_lock_timeout(cur, lock_timeout_ms)

        # Atomic guard + row lock. Zero rows => not pending => someone else
        # decided it (or it never existed in pending state).
        try:
            cur.execute(
                """UPDATE proposal
                      SET status = 'approved', decided_by = %s, decided_at = now()
                    WHERE id = %s AND status = 'pending'
                RETURNING *""",
                (approver, proposal_id),
            )
        except psycopg.errors.LockNotAvailable as e:
            raise LockTimeout(str(e)) from e
        row = cur.fetchone()
        if row is None:
            raise AlreadyDecided(f"proposal {proposal_id} is not pending")

        # Separation of duties (enforced in core) — proposer may not approve.
        if approver == row["proposed_by"]:
            raise SeparationOfDuties("approver must differ from proposer")

        # Role check — approver must hold the role the action_type declares.
        at = load_action_type(conn, row["action_api_name"])
        if at.approver_role and not user_has_role(cur, approver, at.approver_role):
            raise NotAuthorized(f"{approver} lacks role {at.approver_role!r}")

        # Execute in the SAME transaction (re-validates vs current state, locks
        # targets, mutates, writes audit). Any failure rolls back the flip too.
        invocation_id = engine._run(conn, at, row["proposed_params"], approver, lock_timeout_ms)
        cur.execute(
            "UPDATE proposal SET resulting_invocation_id = %s WHERE id = %s",
            (invocation_id, proposal_id),
        )
    return invocation_id


def reject(conn, proposal_id, approver, note):
    """Reject a proposal. A real, auditable decision — recorded in the proposal
    store with NO audit_log row, because no mutation occurred."""
    with conn.transaction():
        cur = conn.cursor(row_factory=dict_row)
        cur.execute(
            """UPDATE proposal
                  SET status = 'rejected', decided_by = %s, decided_at = now(), decision_note = %s
                WHERE id = %s AND status = 'pending'
            RETURNING *""",
            (approver, note, proposal_id),
        )
        row = cur.fetchone()
        if row is None:
            raise AlreadyDecided(f"proposal {proposal_id} is not pending")
        if approver == row["proposed_by"]:
            raise SeparationOfDuties("approver must differ from proposer")
    return proposal_id
