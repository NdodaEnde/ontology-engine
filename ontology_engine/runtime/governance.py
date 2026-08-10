"""Read access to the governance store — the approval inbox and the audit trail.

Separate from repository.py on purpose. repository.py reads GENERATED object
tables and lets RLS plus column privileges decide what the caller sees. The
governance tables are fixtures with no RLS, so they are read as the connection
user — which means the masking the database would have applied has to be applied
HERE instead.

That is not theoretical. `audit_log.before_state` / `after_state` are JSON
snapshots of the rows that changed, and `proposal.proposed_params` holds action
inputs. Both carry the very values column masking removes from the object
tables, so before this every caller could read a masked `drug_text` straight out
of the audit trail. Masking that holds on one path and not another is not
masking. Every read here therefore takes the caller's db_role and redacts.

`list_audit` is also the query behind a subject-access request ("everything that
touched this record"), which is why it filters on (target_type, target_id) — the
polymorphic soft reference the action engine writes.
"""

import uuid

from psycopg import sql
from psycopg.rows import dict_row

from .. import privacy
from ..auth import PII_DB_ROLE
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
def _redact_proposals(conn, rows, db_role):
    # Empty-first: a polling inbox with nothing pending must not pay a registry
    # query per poll just to discover there is nothing to redact.
    if not rows or db_role == PII_DB_ROLE:
        return rows
    personal = privacy.personal_params(conn)
    for row in rows:
        row["proposed_params"] = privacy.redact(
            row["proposed_params"], personal.get(row["action_api_name"], set()))
    return rows


def _redact_audit(conn, rows, db_role):
    if not rows or db_role == PII_DB_ROLE:
        return rows
    personal = privacy.personal_properties(conn)
    for row in rows:
        fields = personal.get(row["target_type"], set())
        row["before_state"] = privacy.redact(row["before_state"], fields)
        row["after_state"] = privacy.redact(row["after_state"], fields)
    return rows


def _validate_uuid(value, what):
    """Reject malformed ids up front, instead of catching the database error —
    a wide try around the whole read path once converted a genuine redaction
    bug into a 400 'invalid id' on a perfectly valid identifier."""
    try:
        uuid.UUID(str(value))
    except (ValueError, AttributeError, TypeError) as e:
        raise BadRequest(f"invalid {what}: {value}") from e


def list_proposals(conn, db_role, status=None, action=None, proposed_by=None,
                   limit=None, offset=0):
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
    rows = _paged(conn.cursor(row_factory=dict_row), base, params, limit, offset)
    return _redact_proposals(conn, rows, db_role)


def get_proposal(conn, db_role, proposal_id):
    _validate_uuid(proposal_id, "proposal id")
    cur = conn.cursor(row_factory=dict_row)
    cur.execute("SELECT * FROM proposal WHERE id = %s", (proposal_id,))
    row = cur.fetchone()
    if row is None:
        raise NotFound(f"no proposal {proposal_id}")
    return _redact_proposals(conn, [row], db_role)[0]


# --- audit: the mutation trail -----------------------------------------------
def list_audit(conn, db_role, invocation_id=None, target_type=None, target_id=None,
               action=None, actor=None, limit=None, offset=0):
    """Filtering on (target_type, target_id) answers 'what has ever happened to
    this object?' — the subject-access-request query."""
    if (target_id is not None) != (target_type is not None):
        raise BadRequest("target_type and target_id must be supplied together")
    if invocation_id:
        _validate_uuid(invocation_id, "invocation id")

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
    rows = _paged(conn.cursor(row_factory=dict_row), base, params, limit, offset)
    return _redact_audit(conn, rows, db_role)


def get_invocation(conn, db_role, invocation_id):
    """All audit rows sharing one invocation_id — a multi-object action
    reassembled into the single logical event it was."""
    rows = list_audit(conn, db_role, invocation_id=invocation_id, limit=MAX_LIMIT)
    if not rows:
        raise NotFound(f"no audit rows for invocation {invocation_id}")
    return rows
