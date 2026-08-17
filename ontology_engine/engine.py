"""The action engine — the write side, and the module that carries the weight.

The one rule everything depends on: the audit row is written in the SAME
transaction as the mutation, so they commit or roll back together. The
execution core (`_run`) is therefore deliberately small and runs entirely
inside one transaction:

    lock_timeout -> SELECT ... FOR UPDATE (in deterministic order, = before-image)
                 -> re-validate vs current state -> mutate -> write audit -> commit

`FOR UPDATE` is chosen over optimistic versioning because it closes the
time-of-check-to-time-of-use window for free: the row re-read under the lock IS
the row mutated, and nothing can change it between check and write.
"""

import datetime
import decimal
import json
import os
import uuid

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Json

from .errors import LockTimeout
from .functions import Mutation, get_function
from .registry import authorize_proposer, load_action_type
from .validate import validate_params

DEFAULT_LOCK_TIMEOUT_MS = int(os.environ.get("OE_LOCK_TIMEOUT_MS", "3000"))


# --- jsonb serialization for before/after images (UUID, Decimal, datetime) ---
def _default(o):
    if isinstance(o, uuid.UUID):
        return str(o)
    if isinstance(o, decimal.Decimal):
        return str(o)
    if isinstance(o, (datetime.datetime, datetime.date)):
        return o.isoformat()
    raise TypeError(f"not JSON-serializable: {type(o)}")


def _json(value):
    if value is None:
        return None
    return Json(value, dumps=lambda v: json.dumps(v, default=_default))


def set_lock_timeout(cur, ms: int) -> None:
    """SET LOCAL applies for the duration of the current transaction only."""
    cur.execute(sql.SQL("SET LOCAL lock_timeout = {}").format(sql.Literal(f"{int(ms)}ms")))


def _lock_row(cur, table: str, pk_col: str, pk_val) -> dict:
    """Acquire a row lock AND capture the before-image in one operation."""
    q = sql.SQL("SELECT * FROM {} WHERE {}::text = %s FOR UPDATE").format(
        sql.Identifier(table), sql.Identifier(pk_col)
    )
    cur.execute(q, (str(pk_val),))
    return cur.fetchone()


def _write_audit(cur, invocation_id, action_api_name, actor, m: Mutation, params) -> None:
    cur.execute(
        """INSERT INTO audit_log
               (invocation_id, action_api_name, actor,
                target_type, target_id, before_state, after_state, params)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
        (invocation_id, action_api_name, actor,
         m.target_type, str(m.pk_value), _json(m.before), _json(m.after), _json(params)),
    )


def _run(conn, at, params, actor, lock_timeout_ms=DEFAULT_LOCK_TIMEOUT_MS):
    """The locked execution core. ASSUMES it is already inside a transaction.

    Used directly by the approve path (so the approval flip and the mutation
    share one transaction) and by execute() (which opens the transaction)."""
    validate_params(params, at.params_schema)       # re-validate statics at execute time
    fn = get_function(at.function_ref)

    # Deterministic lock order (by table, then stringified pk) — two concurrent
    # multi-row actions touching the same rows in different param order cannot
    # deadlock, because the engine always locks in the same order.
    targets = sorted(fn.lock_targets(params), key=lambda t: (t[0], str(t[2])))

    cur = conn.cursor(row_factory=dict_row)
    set_lock_timeout(cur, lock_timeout_ms)

    locked: dict = {}
    try:
        for table, pk_col, pk_val in targets:
            locked[(table, pk_val)] = _lock_row(cur, table, pk_col, pk_val)
    except psycopg.errors.LockNotAvailable as e:
        raise LockTimeout(str(e)) from e

    # Minted BEFORE apply, not after: a function that creates a record standing
    # for work which will leave our systems must be able to stamp it with the id
    # this invocation is audited under, rather than mint a second identity that
    # then has to be reconciled. Nothing is written yet, so a failing apply()
    # simply discards it with the rolled-back transaction.
    invocation_id = uuid.uuid4()

    # apply() re-validates against current state and performs the mutation.
    # No external/slow I/O happens here — locks are held.
    mutations = fn.apply(cur, locked, params, invocation_id, actor)

    for m in mutations:
        _write_audit(cur, invocation_id, at.api_name, actor, m, params)
    return invocation_id


def execute(conn, action_api_name, params, actor, lock_timeout_ms=DEFAULT_LOCK_TIMEOUT_MS):
    """Direct execution (the requires_approval=False path). Owns its transaction."""
    at = load_action_type(conn, action_api_name)
    validate_params(params, at.params_schema)
    with conn.transaction():
        # Direct execution IS initiation — same authorization gate as propose().
        authorize_proposer(conn.cursor(), at, actor)
        return _run(conn, at, params, actor, lock_timeout_ms)


def invoke(conn, action_api_name, params, actor):
    """The Section 5.4 flow: validate -> if requires_approval, persist a proposal
    and STOP (nothing mutated); else execute. Returns a dict naming the outcome."""
    from .proposals import propose

    at = load_action_type(conn, action_api_name)
    validate_params(params, at.params_schema)
    if at.requires_approval:
        return {"proposal_id": propose(conn, action_api_name, params, actor)}
    return {"invocation_id": execute(conn, action_api_name, params, actor)}
