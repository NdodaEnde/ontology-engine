"""FastAPI surface for the ontology runtime — the read side and the write side.

    GET  /objects/{type}                        list + filter
    GET  /objects/{type}/{obj_id}               single instance
    GET  /objects/{type}/{obj_id}/links/{lt}    traverse a link

    GET  /actions                               what this deployment can do
    POST /actions/{api_name}                    invoke -> proposal or execution
    GET  /proposals                             the approval inbox
    GET  /proposals/{id}
    POST /proposals/{id}/approve                approve AND execute, atomically
    POST /proposals/{id}/reject
    GET  /audit                                 the mutation trail
    GET  /audit/{invocation_id}                 one action, all objects it touched

IDENTITY — two different things, deliberately not conflated:

  X-Role   the DATABASE role reads run as. Drives RLS and PII column masking;
           the database is the enforcer.
  X-Actor  the USERNAME writes are attributed to. Drives proposer/approver
           authorization and lands in audit_log.actor; the governance store is
           the enforcer.

Both are stand-ins until real auth lands, and both are read from headers, which
means THIS FILE IS NOT SAFE TO EXPOSE PUBLICLY YET — a caller can currently
claim any identity. Replacing the two helpers below with claims extracted from a
verified JWT is the whole of that change; nothing downstream moves.

WHY WRITES DO NOT `SET LOCAL ROLE`: the action engine must insert into audit_log
and mutate object tables, which app_read/app_pii deliberately cannot do. Write
authorization is enforced in core instead — proposer_role on the way in,
approver_role plus separation-of-duties on the way through — so there is no path
that skips it. Reads keep using the database as the enforcer; writes use the
governance store. Neither trusts the HTTP layer.
"""

import importlib
import os
import pathlib

import psycopg
from fastapi import Body, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, RedirectResponse
from psycopg.rows import dict_row

from .. import engine, proposals
from ..functions import _REGISTRY
from ..errors import (
    AlreadyDecided,
    LockTimeout,
    NotAuthorized,
    RevalidationError,
    SeparationOfDuties,
    UnknownAction,
    UnknownFunction,
    ValidationError,
)
from . import governance as gov
from . import repository as repo

app = FastAPI(title="Ontology Runtime")

DB_URL = os.environ.get(
    "DATABASE_URL", "postgresql://postgres:postgres@127.0.0.1:54322/postgres"
)


def load_packs(spec: str = None) -> list:
    """Import the packs this deployment serves, registering their domain functions.

    A pack's action_type rows live in the DATABASE, but the implementations are
    registered by an import side-effect in THIS process. Without this the server
    happily accepts and stores a proposal, then fails with UnknownFunction at
    approval time — the mutation half of every gated action is dead, and no test
    that imports packs directly will notice.

    Failure is at BOOT, not at request time: a deployment configured for a pack
    it cannot import is broken, and should refuse to start rather than serve a
    surface that 500s on the one call that matters.
    """
    spec = os.environ.get("OE_PACKS", "") if spec is None else spec
    modules = [m.strip() for m in spec.split(",") if m.strip()]
    for module in modules:
        importlib.import_module(module)
    return modules


LOADED_PACKS = load_packs()

# Error -> HTTP status. Each entry is a failure mode a caller must be able to
# tell apart from the others:
#   409  the world moved (someone else decided, or state changed under you)
#        -> re-read and decide again; retrying the same call verbatim is wrong.
#   503  a lock was busy -> the SAME call is safe to retry shortly.
# Collapsing those two into one status would leave clients unable to know
# whether a retry is correct.
_ERROR_STATUS = (
    (repo.NotFound, 404),
    (UnknownAction, 404),
    (repo.BadRequest, 400),
    (ValidationError, 400),
    (repo.Forbidden, 403),
    (NotAuthorized, 403),
    (SeparationOfDuties, 403),
    (AlreadyDecided, 409),
    (RevalidationError, 409),
    (LockTimeout, 503),
    (UnknownFunction, 500),
)


def _conn():
    return psycopg.connect(DB_URL, autocommit=True, row_factory=dict_row)


def _role(x_role):
    role = x_role or "app_read"
    if role not in repo.ALLOWED_ROLES:
        raise HTTPException(status_code=403, detail=f"unknown role: {role}")
    return role


def _actor(x_actor):
    """Writes must be attributable — an audit row with no actor is worthless."""
    if not x_actor:
        raise HTTPException(status_code=401, detail="X-Actor header is required for writes")
    return x_actor


def _run(fn):
    """Single error boundary: every engine/repository error maps to a status
    here, so no endpoint leaks a raw traceback or invents its own mapping."""
    try:
        return {"data": fn()}
    except HTTPException:
        raise
    except Exception as e:
        for exc_type, status in _ERROR_STATUS:
            if isinstance(e, exc_type):
                raise HTTPException(status_code=status, detail=str(e)) from e
        raise


def _with_conn(fn):
    conn = _conn()
    try:
        return _run(lambda: fn(conn))
    finally:
        conn.close()


# ── the console ──────────────────────────────────────────────────────────────
CONSOLE = pathlib.Path(__file__).parent / "console.html"


@app.get("/", include_in_schema=False)
def root():
    return RedirectResponse("/console")


@app.get("/console", include_in_schema=False)
def console():
    """A single self-contained page, no build step and no dependencies. It calls
    the same JSON endpoints any client would, which keeps the API honest: if the
    console can do it, an integrator can."""
    return FileResponse(CONSOLE, media_type="text/html")


# ── reads: the ontology's shape ──────────────────────────────────────────────
@app.get("/types")
def list_types():
    return _with_conn(repo.list_types)


# ── reads: objects ───────────────────────────────────────────────────────────
@app.get("/objects/{type}")
def list_objects(type: str, request: Request,
                 x_role: str = Header(default=None),
                 limit: int = Query(default=None), offset: int = Query(default=0)):
    role = _role(x_role)
    filters = {k: v for k, v in request.query_params.items() if k not in ("limit", "offset")}
    return _with_conn(lambda c: repo.list_objects(c, role, type, filters, limit, offset))


@app.get("/objects/{type}/{obj_id}")
def get_object(type: str, obj_id: str, x_role: str = Header(default=None)):
    role = _role(x_role)
    return _with_conn(lambda c: repo.get_object(c, role, type, obj_id))


@app.get("/objects/{type}/{obj_id}/links/{lt}")
def traverse(type: str, obj_id: str, lt: str,
             x_role: str = Header(default=None),
             limit: int = Query(default=None), offset: int = Query(default=0)):
    role = _role(x_role)
    return _with_conn(lambda c: repo.traverse_link(c, role, type, obj_id, lt, limit, offset))


# ── writes: actions ──────────────────────────────────────────────────────────
@app.get("/actions")
def list_actions():
    """The action catalogue, including each action's governance posture — so a
    client can render 'this needs approval' before the user commits."""
    def _q(conn):
        return conn.execute(
            "SELECT api_name, side_effect, params_schema, requires_approval, "
            "       approver_role, proposer_role "
            "FROM action_type ORDER BY api_name"
        ).fetchall()
    return _with_conn(_q)


@app.post("/actions/{api_name}", status_code=202)
def invoke_action(api_name: str, params: dict = Body(default_factory=dict),
                  x_actor: str = Header(default=None)):
    """Invoke an action. The response names which of the two things happened:

        {"proposal_id": ...}    gated — NOTHING has been mutated yet
        {"invocation_id": ...}  executed — the mutation and its audit row committed

    202 rather than 200 because the gated case is the common one and it means
    'accepted, awaiting a human'. Callers must branch on the key, not the status.
    """
    actor = _actor(x_actor)
    return _with_conn(lambda c: engine.invoke(c, api_name, params, actor))


# ── writes: the approval gate ────────────────────────────────────────────────
@app.get("/proposals")
def list_proposals(status: str = Query(default=None), action: str = Query(default=None),
                   proposed_by: str = Query(default=None),
                   limit: int = Query(default=None), offset: int = Query(default=0)):
    return _with_conn(
        lambda c: gov.list_proposals(c, status, action, proposed_by, limit, offset))


@app.get("/proposals/{proposal_id}")
def get_proposal(proposal_id: str):
    return _with_conn(lambda c: gov.get_proposal(c, proposal_id))


@app.post("/proposals/{proposal_id}/approve")
def approve_proposal(proposal_id: str, x_actor: str = Header(default=None)):
    """Approve AND execute in one transaction. A failed execution rolls the
    approval back, so the proposal stays pending and is retryable."""
    actor = _actor(x_actor)
    return _with_conn(
        lambda c: {"invocation_id": proposals.approve(c, proposal_id, actor)})


@app.post("/proposals/{proposal_id}/reject")
def reject_proposal(proposal_id: str, body: dict = Body(default_factory=dict),
                    x_actor: str = Header(default=None)):
    """A rejection is a real auditable decision. It lives in the proposal store
    with NO audit_log row, because nothing was mutated."""
    actor = _actor(x_actor)
    note = body.get("note")
    if not note:
        raise HTTPException(status_code=400, detail="a rejection requires a note")
    return _with_conn(
        lambda c: {"proposal_id": proposals.reject(c, proposal_id, actor, note)})


# ── reads: the audit trail ───────────────────────────────────────────────────
@app.get("/audit")
def list_audit(invocation_id: str = Query(default=None),
               target_type: str = Query(default=None), target_id: str = Query(default=None),
               action: str = Query(default=None), actor: str = Query(default=None),
               limit: int = Query(default=None), offset: int = Query(default=0)):
    return _with_conn(lambda c: gov.list_audit(
        c, invocation_id, target_type, target_id, action, actor, limit, offset))


@app.get("/audit/{invocation_id}")
def get_invocation(invocation_id: str):
    return _with_conn(lambda c: gov.get_invocation(c, invocation_id))


@app.get("/health")
def health():
    """Liveness + database reachability + which packs this process serves.

    Packs are reported because "the server is up" and "the server can execute
    this tenant's actions" are different facts, and only the second one matters
    to whoever is on call."""
    try:
        conn = _conn()
        try:
            conn.execute("SELECT 1")
        finally:
            conn.close()
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"database unreachable: {e}")
    return {"status": "ok", "packs": LOADED_PACKS,
            "functions": sorted(_REGISTRY)}
