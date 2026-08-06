"""FastAPI surface for the ontology runtime — the read side and the write side.

    POST /auth/token                            log in, receive a bearer token
    GET  /auth/me                               who the bearer token says you are

    GET  /types                                 the ontology's shape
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

IDENTITY. Every endpoint except the login, the console and liveness requires a
verified bearer token. Two facts come out of it, and neither is influenced by the
request:

  claims.username   who writes are attributed to; lands in audit_log.actor and
                    drives proposer/approver authorization.
  claims.db_role    the DATABASE role reads run as; drives RLS and PII masking.
                    Derived from the user's granted roles, read live from
                    user_role on EVERY request — a caller cannot ask for
                    clearance, only hold it, and losing it takes effect on the
                    next call rather than at token expiry.

This replaced `X-Role` / `X-Actor` request headers, under which any caller could
claim any identity and any PII clearance. Every control behind them was sound and
completely bypassable.

WHY WRITES DO NOT `SET LOCAL ROLE`: the action engine must insert into audit_log
and mutate object tables, which app_read/app_pii deliberately cannot do. Write
authorization is enforced in core instead — proposer_role on the way in,
approver_role plus separation-of-duties on the way through. Reads use the
database as the enforcer; writes use the governance store. Neither trusts HTTP.
"""

import importlib
import os
import pathlib

import psycopg
from fastapi import Body, Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, RedirectResponse
from psycopg.rows import dict_row

from .. import auth, engine, proposals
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
from ..functions import _REGISTRY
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


def current_claims(authorization: str = Header(default=None)) -> auth.Claims:
    """Verify the bearer token, then resolve current authority from the database.

    Two steps on purpose. The token proves WHO is calling; `user_role` decides
    what they may do, read fresh every request. A revoked role or a disabled
    account therefore takes effect on the next call, not at token expiry."""
    # Parse before trusting the shape. `Bearer ` with nothing after it passes a
    # naive startswith check and then blows up on the split — a malformed header
    # must be a clean 401, never a 500.
    parts = (authorization or "").split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        raise HTTPException(status_code=401, detail="a bearer token is required",
                            headers={"WWW-Authenticate": "Bearer"})
    try:
        username = auth.verify_token(parts[1].strip())
    except auth.AuthError as e:
        raise HTTPException(status_code=401, detail=str(e),
                            headers={"WWW-Authenticate": "Bearer"})

    conn = _conn()
    try:
        return auth.resolve_claims(conn, username)
    except auth.AuthError as e:
        raise HTTPException(status_code=401, detail=str(e),
                            headers={"WWW-Authenticate": "Bearer"})
    finally:
        conn.close()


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


# ── auth ─────────────────────────────────────────────────────────────────────
@app.post("/auth/token")
def issue_token(body: dict = Body(...)):
    """Exchange a username and password for a bearer token.

    NOT rate limited here — that belongs at the edge, and it is listed in
    OUTSTANDING.md as ops work. The login path is deliberately uniform in cost
    and message so it cannot be used to enumerate accounts."""
    username, password = body.get("username"), body.get("password")
    if not username or not password:
        raise HTTPException(status_code=400, detail="username and password are required")

    conn = _conn()
    try:
        claims = auth.authenticate(conn, username, password)
    except auth.AuthError as e:
        raise HTTPException(status_code=401, detail=str(e))
    finally:
        conn.close()

    return {"data": {
        "access_token": auth.issue_token(claims.username),
        "token_type": "bearer",
        "expires_in": auth.TOKEN_TTL_SECONDS,
        "username": claims.username,
        "roles": claims.roles,
        "db_role": claims.db_role,
    }}


@app.get("/auth/me")
def whoami(claims: auth.Claims = Depends(current_claims)):
    return {"data": {"username": claims.username, "roles": claims.roles,
                     "db_role": claims.db_role}}


# ── the console ──────────────────────────────────────────────────────────────
CONSOLE = pathlib.Path(__file__).parent / "console.html"


@app.get("/", include_in_schema=False)
def root():
    return RedirectResponse("/console")


@app.get("/console", include_in_schema=False)
def console():
    """Unauthenticated by design — the page has to load in order to present a
    login form. It holds no data; every byte it displays comes from an
    authenticated call it makes afterwards."""
    return FileResponse(CONSOLE, media_type="text/html")


# ── reads: the ontology's shape ──────────────────────────────────────────────
@app.get("/types")
def list_types(claims: auth.Claims = Depends(current_claims)):
    return _with_conn(repo.list_types)


# ── reads: objects ───────────────────────────────────────────────────────────
@app.get("/objects/{type}")
def list_objects(type: str, request: Request,
                 claims: auth.Claims = Depends(current_claims),
                 limit: int = Query(default=None), offset: int = Query(default=0)):
    filters = {k: v for k, v in request.query_params.items() if k not in ("limit", "offset")}
    return _with_conn(
        lambda c: repo.list_objects(c, claims.db_role, type, filters, limit, offset))


@app.get("/objects/{type}/{obj_id}")
def get_object(type: str, obj_id: str, claims: auth.Claims = Depends(current_claims)):
    return _with_conn(lambda c: repo.get_object(c, claims.db_role, type, obj_id))


@app.get("/objects/{type}/{obj_id}/links/{lt}")
def traverse(type: str, obj_id: str, lt: str,
             claims: auth.Claims = Depends(current_claims),
             limit: int = Query(default=None), offset: int = Query(default=0)):
    return _with_conn(
        lambda c: repo.traverse_link(c, claims.db_role, type, obj_id, lt, limit, offset))


# ── writes: actions ──────────────────────────────────────────────────────────
@app.get("/actions")
def list_actions(claims: auth.Claims = Depends(current_claims)):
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
                  claims: auth.Claims = Depends(current_claims)):
    """Invoke an action. The response names which of the two things happened:

        {"proposal_id": ...}    gated — NOTHING has been mutated yet
        {"invocation_id": ...}  executed — the mutation and its audit row committed

    202 rather than 200 because the gated case is the common one and it means
    'accepted, awaiting a human'. Callers must branch on the key, not the status.
    """
    return _with_conn(lambda c: engine.invoke(c, api_name, params, claims.username))


# ── writes: the approval gate ────────────────────────────────────────────────
@app.get("/proposals")
def list_proposals(claims: auth.Claims = Depends(current_claims),
                   status: str = Query(default=None), action: str = Query(default=None),
                   proposed_by: str = Query(default=None),
                   limit: int = Query(default=None), offset: int = Query(default=0)):
    return _with_conn(
        lambda c: gov.list_proposals(c, status, action, proposed_by, limit, offset))


@app.get("/proposals/{proposal_id}")
def get_proposal(proposal_id: str, claims: auth.Claims = Depends(current_claims)):
    return _with_conn(lambda c: gov.get_proposal(c, proposal_id))


@app.post("/proposals/{proposal_id}/approve")
def approve_proposal(proposal_id: str, claims: auth.Claims = Depends(current_claims)):
    """Approve AND execute in one transaction. A failed execution rolls the
    approval back, so the proposal stays pending and is retryable."""
    return _with_conn(
        lambda c: {"invocation_id": proposals.approve(c, proposal_id, claims.username)})


@app.post("/proposals/{proposal_id}/reject")
def reject_proposal(proposal_id: str, body: dict = Body(default_factory=dict),
                    claims: auth.Claims = Depends(current_claims)):
    """A rejection is a real auditable decision. It lives in the proposal store
    with NO audit_log row, because nothing was mutated."""
    note = body.get("note")
    if not note:
        raise HTTPException(status_code=400, detail="a rejection requires a note")
    return _with_conn(
        lambda c: {"proposal_id": proposals.reject(c, proposal_id, claims.username, note)})


# ── reads: the audit trail ───────────────────────────────────────────────────
@app.get("/audit")
def list_audit(claims: auth.Claims = Depends(current_claims),
               invocation_id: str = Query(default=None),
               target_type: str = Query(default=None), target_id: str = Query(default=None),
               action: str = Query(default=None), actor: str = Query(default=None),
               limit: int = Query(default=None), offset: int = Query(default=0)):
    return _with_conn(lambda c: gov.list_audit(
        c, invocation_id, target_type, target_id, action, actor, limit, offset))


@app.get("/audit/{invocation_id}")
def get_invocation(invocation_id: str, claims: auth.Claims = Depends(current_claims)):
    return _with_conn(lambda c: gov.get_invocation(c, invocation_id))


# ── operations ───────────────────────────────────────────────────────────────
@app.get("/health")
def health():
    """Liveness + database reachability, for the load balancer. Public, and
    deliberately says nothing about what this deployment contains."""
    try:
        conn = _conn()
        try:
            conn.execute("SELECT 1")
        finally:
            conn.close()
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"database unreachable: {e}")
    return {"status": "ok"}


@app.get("/health/detail")
def health_detail(claims: auth.Claims = Depends(current_claims)):
    """What this process can actually do. Behind auth because the pack and
    function inventory describes the deployment, and "the server is up" and
    "the server can execute this tenant's actions" are different facts."""
    warnings = []
    if auth.SECRET_IS_EPHEMERAL:
        warnings.append(
            "OE_JWT_SECRET is unset: tokens are signed with a per-process random "
            "secret and will not survive a restart or work across replicas")
    return {"data": {"status": "ok", "packs": LOADED_PACKS,
                     "functions": sorted(_REGISTRY), "warnings": warnings}}
