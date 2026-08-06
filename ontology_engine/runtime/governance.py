"""Read access to the governance store — the approval inbox and the audit trail.

Separate from repository.py on purpose. repository.py reads GENERATED object
tables, so it must SET LOCAL ROLE and let RLS + column privileges decide what
the caller sees. The governance tables are fixtures, not generated: they carry
no PII columns and no RLS policies, so they are read as the connection user.

What they DO carry is the evidence a regulator asks for. `list_audit` is the
query behind a POPIA subject-access request ("everything that touched this
record"), which is why it filters on (target_type, target_id) — the polymorphic
soft reference the action engine writes.
"""

from psycopg import sql
from psycopg.rows import dict_row

from .repository import DEFAULT_LIMIT, MAX_LIMIT, BadRequest, NotFound

PROPOSAL_STATUSES = ("pending", "approved", "rejected")


def _clamp(limit):
    if limit is None:
        return DEFAULT_LIMIT
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        raise BadRequest("limit must be an integer")
    if limit < 1:
        raise BadRequest("limit must be positive")
    return min(limit, MAX_LIMIT)


def _paged(cur, base, params, limit, offset):
    """Append a stable ORDER BY + LIMIT/OFFSET. Ordering is newest-first on the
    timestamp with `id` as a tiebreak, so pagination cannot drop or duplicate a
    row when two records share a timestamp."""
    cur.execute(base + sql.SQL(" LIMIT %s OFFSET %s"), (*params, _clamp(limit), int(offset or 0)))
    return cur.fetchall()


# --- proposals: the approval inbox -------------------------------------------
def list_proposals(conn, status=None, action=None, proposed_by=None, limit=None, offset=0):
    """Pending proposals are the approver's work queue; the decided ones are the
    record of who sanctioned what."""
    if status is not None and status not in PROPOSAL_STATUSES:
        raise BadRequest(f"status must be one of {', '.join(PROPOSAL_STATUSES)}")

    where, params = [], []
    if status:
        where.append(sql.SQL("status = %s"))
        params.append(status)
    if action:
        where.append(sql.SQL("action_api_name = %s"))
        params.append(action)
    if proposed_by:
        where.append(sql.SQL("proposed_by = %s"))
        params.append(proposed_by)

    base = sql.SQL("SELECT * FROM proposal")
    if where:
        base += sql.SQL(" WHERE ") + sql.SQL(" AND ").join(where)
    base += sql.SQL(" ORDER BY proposed_at DESC, id DESC")
    return _paged(conn.cursor(row_factory=dict_row), base, params, limit, offset)


def get_proposal(conn, proposal_id):
    cur = conn.cursor(row_factory=dict_row)
    try:
        cur.execute("SELECT * FROM proposal WHERE id = %s", (proposal_id,))
    except Exception as e:                          # malformed uuid
        raise BadRequest(f"invalid proposal id: {proposal_id}") from e
    row = cur.fetchone()
    if row is None:
        raise NotFound(f"no proposal {proposal_id}")
    return row


# --- audit: the mutation trail -----------------------------------------------
def list_audit(conn, invocation_id=None, target_type=None, target_id=None,
               action=None, actor=None, limit=None, offset=0):
    """Filtering on (target_type, target_id) answers 'what has ever happened to
    this object?' — the subject-access-request query."""
    if (target_id is not None) != (target_type is not None):
        raise BadRequest("target_type and target_id must be supplied together")

    where, params = [], []
    for col, val in (("invocation_id", invocation_id), ("target_type", target_type),
                     ("target_id", target_id), ("action_api_name", action), ("actor", actor)):
        if val:
            where.append(sql.SQL("{} = %s").format(sql.Identifier(col)))
            params.append(val)

    base = sql.SQL("SELECT * FROM audit_log")
    if where:
        base += sql.SQL(" WHERE ") + sql.SQL(" AND ").join(where)
    base += sql.SQL(" ORDER BY created_at DESC, id DESC")
    try:
        return _paged(conn.cursor(row_factory=dict_row), base, params, limit, offset)
    except Exception as e:
        if invocation_id:                           # malformed uuid
            raise BadRequest(f"invalid invocation id: {invocation_id}") from e
        raise


def get_invocation(conn, invocation_id):
    """All audit rows sharing one invocation_id — a multi-object action
    reassembled into the single logical event it was."""
    rows = list_audit(conn, invocation_id=invocation_id, limit=MAX_LIMIT)
    if not rows:
        raise NotFound(f"no audit rows for invocation {invocation_id}")
    return rows
