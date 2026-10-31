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

import contextlib
import secrets
import importlib
import os
import pathlib
import time

from psycopg.rows import dict_row
from fastapi import Body, Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool

from .. import auth, notify, engine, object_functions, privacy, proposals, runtime_role, sso, views as view_registry
from ..errors import (
    AlreadyDecided,
    LockTimeout,
    NotAuthorized,
    RevalidationError,
    SeparationOfDuties,
    UnknownAction,
    UnknownAdapter,
    UnknownFunction,
    UnknownSource,
    ValidationError,
)
from ..functions import _REGISTRY
from ..ingest import push as ingest_push
from ..ingest import schedule as ingest_schedule
from . import db, metrics, ops, pack_api
from . import governance as gov
from . import repository as repo


@contextlib.asynccontextmanager
async def lifespan(_app):
    """Validate configuration, then open the pool — and close it on the way out
    so a redeploy does not leave backends stranded on the database."""
    startup_problems = ops.enforce_config()
    db.open_pool()
    # The login is checked against the database itself, not the URL: a
    # superuser behind an innocent-looking username is still a superuser.
    try:
        with db.connection() as conn:
            startup_problems += ops.enforce(runtime_role.problems(conn))
    except Exception:
        db.close_pool()
        raise
    ops.emit("info", "runtime started", packs=LOADED_PACKS, env=ops.ENV,
             pool_max=db.POOL_MAX, config_warnings=len(startup_problems))
    try:
        yield
    finally:
        db.close_pool()
        ops.emit("info", "runtime stopped")


app = FastAPI(title="Ontology Runtime", lifespan=lifespan)

DB_URL = db.DB_URL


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
# Packs are imported above, so any router they registered exists by now.
# Core mounts them without knowing what is in them — see pack_api.
MOUNTED_PACK_ROUTES = pack_api.include_pack_routers(app)

# Error -> HTTP status. Each entry is a failure mode a caller must be able to
# tell apart from the others:
#   409  the world moved (someone else decided, or state changed under you)
#        -> re-read and decide again; retrying the same call verbatim is wrong.
#   503  a lock was busy -> the SAME call is safe to retry shortly.
# Collapsing those two into one status would leave clients unable to know
# whether a retry is correct.
_ERROR_STATUS = (
    (view_registry.InvalidView, 400),
    (view_registry.NotYours, 403),
    (view_registry.NoSuchView, 404),
    (repo.NotFound, 404),
    (UnknownAction, 404),
    (UnknownSource, 404),
    (UnknownAdapter, 400),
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


@app.middleware("http")
async def access_log(request: Request, call_next):
    """One structured line per request, plus an X-Request-Id the caller can quote.

    Deliberately logs query parameter NAMES and never values: a filter such as
    ?sa_id=7503145012087 would otherwise copy protected data into the log
    aggregator, outside every control the engine enforces. Bodies are never
    logged for the same reason — that is where passwords live.
    """
    request.state.request_id = ops.new_request_id()
    request.state.actor = None
    started = time.perf_counter()

    try:
        response = await call_next(request)
    except Exception:
        # Log before FastAPI turns this into a bare 500, or the traceback is the
        # only record and it is not correlated to anything.
        ops.emit("error", "unhandled exception", request_id=request.state.request_id,
                 method=request.method, path=request.url.path,
                 actor=request.state.actor, exc_info=True)
        raise

    response.headers["X-Request-Id"] = request.state.request_id
    # Security headers travel WITH the app, not only on the Caddy edge — a
    # tenant fronted by different ingress (or bare docker run, or dev) must not
    # serve the console with no CSP at all. The policy matches the Caddyfile's;
    # when both walls set it, browsers enforce the intersection, which is the
    # same policy. The console renders user-authored strings (shared view
    # titles) from OTHER users, which is exactly what this backstops.
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self' 'unsafe-inline'; "
        "style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
        "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    # Metrics are labelled by the ROUTE TEMPLATE, never the raw path — a
    # crawler probing random URLs must not be able to mint a series per probe.
    route = getattr(request.scope.get("route"), "path", None) or "unmatched"
    metrics.record_request(request.method, route, response.status_code,
                           time.perf_counter() - started)
    # Liveness is polled continuously; logging it at INFO buries everything else.
    level = "debug" if request.url.path == "/health" else "info"
    ops.emit(level, "request",
             request_id=request.state.request_id,
             method=request.method, path=request.url.path,
             status=response.status_code,
             duration_ms=round((time.perf_counter() - started) * 1000, 1),
             actor=request.state.actor,
             query=ops.safe_query_keys(request))
    return response


def _conn():
    """A pooled connection, as a context manager."""
    return db.connection()


def current_claims(request: Request,
                   authorization: str = Header(default=None)) -> auth.Claims:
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
    token = parts[1].strip()
    subject = None
    try:
        if sso.is_surgiscan_token(token):
            # Signed in to SurgiScan: identity from its token, authority from
            # ours. No token version: SurgiScan tokens are short-lived, and
            # `disabled` is still checked below on every request.
            subject, token_version = sso.verify(token), None
        else:
            username, token_version = auth.verify_token(token)
    except auth.AuthError as e:
        raise HTTPException(status_code=401, detail=str(e),
                            headers={"WWW-Authenticate": "Bearer"})

    try:
        with _conn() as conn:
            if subject is not None:
                username = sso.username_for(conn, subject)
            claims = auth.resolve_claims(conn, username, token_version)
    except auth.AuthError as e:
        raise HTTPException(status_code=401, detail=str(e),
                            headers={"WWW-Authenticate": "Bearer"})
    request.state.actor = claims.username
    return claims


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
    with _conn() as conn:
        return _run(lambda: fn(conn))


# ── auth ─────────────────────────────────────────────────────────────────────
@app.post("/auth/token")
def issue_token(request: Request, body: dict = Body(...)):
    """Exchange a username and password for a bearer token.

    NOT rate limited here — that belongs at the edge, and it is listed in
    OUTSTANDING.md as ops work. The login path is deliberately uniform in cost
    and message so it cannot be used to enumerate accounts."""
    username, password = body.get("username"), body.get("password")
    if not username or not password:
        raise HTTPException(status_code=400, detail="username and password are required")

    # Throttle on the pair, and only on failures — see ops.LoginThrottle.
    keys = (f"user:{username}", f"addr:{request.client.host if request.client else '?'}")
    if ops.throttle.blocked(*keys):
        metrics.inc("oe_logins_total", {"outcome": "throttled"})
        ops.emit("warning", "login throttled", username=username,
                 request_id=getattr(request.state, "request_id", None))
        raise HTTPException(status_code=429, detail="too many failed attempts; try again later",
                            headers={"Retry-After": str(ops.throttle.window)})
    try:
        with _conn() as conn:
            claims = auth.authenticate(conn, username, password)
            version = conn.execute(
                "SELECT token_version FROM app_user WHERE username = %s",
                (claims.username,)).fetchone()["token_version"]
    except auth.PasswordExpired as e:
        # Reachable only with CORRECT credentials — the distinct status is
        # feedback to the account's owner, not an oracle for a guesser.
        raise HTTPException(status_code=403, detail=str(e))
    except auth.AuthError as e:
        ops.throttle.record_failure(*keys)
        metrics.inc("oe_logins_total", {"outcome": "failure"})
        ops.emit("info", "login failed", username=username,
                 request_id=getattr(request.state, "request_id", None))
        raise HTTPException(status_code=401, detail=str(e))
    ops.throttle.clear(*keys)
    metrics.inc("oe_logins_total", {"outcome": "success"})
    ops.emit("info", "login succeeded", username=claims.username, roles=claims.roles,
             request_id=getattr(request.state, "request_id", None))

    return {"data": {
        "access_token": auth.issue_token(claims.username, version=version),
        "refresh_token": auth.issue_refresh_token(claims.username, version=version),
        "token_type": "bearer",
        "expires_in": auth.TOKEN_TTL_SECONDS,
        "refresh_expires_in": auth.REFRESH_TTL_SECONDS,
        "username": claims.username,
        "roles": claims.roles,
        "db_role": claims.db_role,
    }}


@app.post("/auth/refresh")
def refresh_token(body: dict = Body(...)):
    """Exchange a refresh token for a fresh access token.

    Authority is NOT copied forward: resolve_claims re-reads the account and
    the roles, so a refresh after a revocation fails, and a refresh after a
    role change carries the new authority, not a 30-day-old snapshot."""
    token = body.get("refresh_token")
    if not token:
        raise HTTPException(status_code=400, detail="refresh_token is required")
    try:
        username, version = auth.verify_refresh_token(token)
        with _conn() as conn:
            claims = auth.resolve_claims(conn, username, version)
    except auth.AuthError as e:
        raise HTTPException(status_code=401, detail=str(e))
    return {"data": {
        "access_token": auth.issue_token(claims.username, version=version),
        "token_type": "bearer",
        "expires_in": auth.TOKEN_TTL_SECONDS,
        "username": claims.username,
        "roles": claims.roles,
        "db_role": claims.db_role,
    }}


@app.post("/auth/password-reset/request", status_code=202)
def password_reset_request(request: Request, body: dict = Body(...)):
    """Always 202, always the same body, whatever happened. Whether the
    account exists, is disabled, or has no e-mail on file is exactly what this
    endpoint must not disclose. The mail is sent AFTER the nonce commit, per
    notify.py's after-commit rule, and a send failure is not a 500 — the caller
    can simply request again."""
    username = body.get("username")
    if not username:
        raise HTTPException(status_code=400, detail="username is required")

    # Keyed on address AND username: behind the bundled proxy the address is
    # only meaningful once uvicorn honors X-Forwarded-For (--proxy-headers in
    # the Dockerfile); the username key keeps one noisy source from consuming
    # the whole tenant's budget either way.
    addr = request.client.host if request.client else "?"
    keys = (f"reset:{addr}", f"reset-user:{username}")
    if ops.throttle.blocked(*keys):
        raise HTTPException(status_code=429, detail="too many requests; try again later",
                            headers={"Retry-After": str(ops.throttle.window)})
    ops.throttle.record_failure(*keys)   # every request spends budget

    with _conn() as conn:
        message = auth.request_password_reset(conn, username)
    if message is not None:
        # notify.send swallows transport failures BY DESIGN here: a mail
        # outage answering 500 only when the account exists would turn this
        # endpoint into the account oracle its always-202 shape forbids.
        notify.send(message)
    ops.emit("info", "password reset requested", username=username,
             request_id=getattr(request.state, "request_id", None))
    return {"data": {"status": "accepted"}}


@app.post("/auth/password-reset/confirm", status_code=204)
def password_reset_confirm(body: dict = Body(...)):
    username, token = body.get("username"), body.get("token")
    new_password = body.get("new_password")
    if not username or not token or not new_password:
        raise HTTPException(status_code=400,
                            detail="username, token and new_password are required")
    try:
        with _conn() as conn:
            auth.redeem_password_reset(conn, username, token, new_password)
    except auth.WeakPassword as e:
        raise HTTPException(status_code=400, detail=str(e))
    except auth.AuthError:
        # One message for every failure shape — token, expiry, user, spent.
        raise HTTPException(status_code=403, detail="invalid or expired reset token")
    ops.emit("info", "password reset completed", username=username)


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


@app.get("/console/pages", include_in_schema=False)
def console_pages(claims: auth.Claims = Depends(current_claims)):
    """The pages loaded packs offer (pack_api.register_page), for the
    console's Tools list. Behind sign-in: what a deployment can do describes it."""
    return {"data": list(pack_api.registered_pages())}


# ── reads: the ontology's shape ──────────────────────────────────────────────
@app.get("/types")
def list_types(claims: auth.Claims = Depends(current_claims)):
    return _with_conn(repo.list_types)


# ── reads: objects ───────────────────────────────────────────────────────────
@app.get("/objects/{type}")
def list_objects(type: str, request: Request,
                 claims: auth.Claims = Depends(current_claims),
                 limit: int = Query(default=None), offset: int = Query(default=0),
                 order_by: str = Query(default=None),
                 order_desc: bool = Query(default=False),
                 day_column: str = Query(default=None), day: str = Query(default=None)):
    reserved = ("limit", "offset", "order_by", "order_desc", "day_column", "day")
    filters = {k: v for k, v in request.query_params.items() if k not in reserved}
    return _with_conn(
        lambda c: repo.list_objects(c, claims.db_role, type, filters, limit, offset,
                                    actor=claims.username,
                                    order_by=order_by, order_desc=order_desc,
                                    day_column=day_column, day=day))


@app.get("/config")
def console_config():
    """What the console needs before anyone signs in: the deployment's
    display name. Nothing sensitive — a tenant's title is on its login page."""
    return {"data": {"title": os.environ.get("OE_CONSOLE_TITLE", "Ontology Console")}}


@app.get("/objects/{type}/aggregate")
def aggregate_objects(type: str, request: Request, group_by: str = Query(...),
                      agg: str = Query("count"), value: str = Query(None),
                      bucket: str = Query(None), limit: int = Query(None),
                      claims: auth.Claims = Depends(current_claims)):
    """Grouped counts/sums for declared charts, computed AS the caller — a
    chart never counts rows its viewer may not see, and grouping by a masked
    column is refused (per-value counts of a masked column are a disclosure).
    Remaining query params are equality filters, like the list endpoint."""
    reserved = {"group_by", "agg", "value", "bucket", "limit"}
    filters = {k: v for k, v in request.query_params.items() if k not in reserved}
    return _with_conn(lambda c: repo.aggregate(
        c, claims.db_role, type, group_by, agg=agg, value=value,
        filters=filters, bucket=bucket, actor=claims.username, limit=limit))


def _parse_as_of(value: str):
    """ISO 8601; a time with no zone is UTC, so the same link means the same
    moment wherever it is opened."""
    import datetime as _dt
    import re as _re
    # An unencoded "+02:00" in a query string arrives as " 02:00".
    value = _re.sub(r" (\d{2}:?\d{2})$", r"+\1", value.strip())
    try:
        moment = _dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(status_code=400,
                            detail="as_of must be an ISO 8601 date or time, e.g. 2026-10-01T08:00Z")
    return moment if moment.tzinfo else moment.replace(tzinfo=_dt.timezone.utc)


@app.get("/objects/{type}/{obj_id}")
def get_object(type: str, obj_id: str, claims: auth.Claims = Depends(current_claims),
               as_of: str = Query(default=None)):
    """The object now, or with ?as_of= as the engine knew it at that moment."""
    if as_of:
        moment = _parse_as_of(as_of)
        return _with_conn(lambda c: repo.get_object_as_of(
            c, claims.db_role, type, obj_id, moment, actor=claims.username))
    return _with_conn(lambda c: repo.get_object(c, claims.db_role, type, obj_id, actor=claims.username))


@app.get("/objects/{type}/{obj_id}/history")
def get_object_history(type: str, obj_id: str, claims: auth.Claims = Depends(current_claims),
                       limit: int = Query(default=None), offset: int = Query(default=0)):
    """Every version of one object, newest first, each with when it held."""
    return _with_conn(lambda c: repo.object_history(
        c, claims.db_role, type, obj_id, actor=claims.username, limit=limit, offset=offset))


@app.get("/objects/{type}/{obj_id}/links/{lt}")
def traverse(type: str, obj_id: str, lt: str,
             claims: auth.Claims = Depends(current_claims),
             limit: int = Query(default=None), offset: int = Query(default=0)):
    return _with_conn(
        lambda c: repo.traverse_link(c, claims.db_role, type, obj_id, lt, limit, offset,
                                     actor=claims.username))


# ── writes: actions ──────────────────────────────────────────────────────────
@app.get("/views")
def list_views(claims: auth.Claims = Depends(current_claims)):
    """Declared screens visible to THIS caller: every pack and shared view,
    plus their own private ones. Metadata only — the data behind each panel
    comes through /objects, which is where RLS, masking and row scope live."""
    return _with_conn(lambda c: view_registry.list_views(c, claims.username))


@app.get("/views/{api_name}")
def get_view(api_name: str, claims: auth.Claims = Depends(current_claims)):
    def fetch(conn):
        view = view_registry.get_view(conn, api_name, claims.username)
        if view is None:
            raise repo.NotFound(f"no view {api_name!r}")
        return view
    return _with_conn(fetch)


@app.post("/views", status_code=201)
def save_view(body: dict = Body(...), claims: auth.Claims = Depends(current_claims)):
    """Save one of YOUR views — the same declaration shape a pack ships, owned
    by you, private by default. Saving shares no privilege: whatever the view
    declares, its data still flows through the caller's own role-scoped reads."""
    for field in ("api_name", "title", "layout", "panels"):
        if not body.get(field):
            raise HTTPException(status_code=400, detail=f"{field} is required")
    visibility = body.get("visibility", "private")
    if visibility not in ("private", "shared"):
        raise HTTPException(status_code=400,
                            detail="visibility must be 'private' or 'shared'")

    def save(conn):
        view_registry.declare_view(
            conn, body["api_name"], body["title"], body["layout"], body["panels"],
            description=body.get("description"),
            owner=claims.username, visibility=visibility)
        return view_registry.get_view(conn, body["api_name"], claims.username)
    return _with_conn(save)


@app.delete("/views/{api_name}", status_code=204)
def delete_view(api_name: str, claims: auth.Claims = Depends(current_claims)):
    def drop(conn):
        view_registry.delete_view(conn, api_name, claims.username)
    _with_conn(drop)


# ── reads: functions on objects (object_functions.py) ──────────────────────────
@app.get("/functions")
def list_functions(claims: auth.Claims = Depends(current_claims)):
    """Declared read-only functions, with their parameter schemas."""
    return _with_conn(object_functions.list_functions)


@app.post("/functions/{api_name}")
def call_function(api_name: str, body: dict = Body(default_factory=dict),
                  claims: auth.Claims = Depends(current_claims)):
    """Run one: read-only, as the caller, on an object they can see.
    body: {"object_id": ..., "params": {...}}"""
    return _with_conn(lambda c: object_functions.call(
        c, claims.db_role, claims.username, api_name,
        body.get("object_id"), body.get("params") or {}))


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
        lambda c: gov.list_proposals(c, claims.db_role, status, action, proposed_by,
                                     limit, offset, as_actor=claims.username))


@app.get("/proposals/{proposal_id}")
def get_proposal(proposal_id: str, claims: auth.Claims = Depends(current_claims)):
    return _with_conn(lambda c: gov.get_proposal(c, claims.db_role, proposal_id,
                                                 as_actor=claims.username))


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
        c, claims.db_role, invocation_id, target_type, target_id, action, actor,
        limit, offset, as_actor=claims.username))


@app.get("/audit/{invocation_id}")
def get_invocation(invocation_id: str, claims: auth.Claims = Depends(current_claims)):
    return _with_conn(lambda c: gov.get_invocation(c, claims.db_role, invocation_id,
                                                   as_actor=claims.username))


# ── privacy: the POPIA surface ───────────────────────────────────────────────
@app.get("/privacy/register")
def personal_data_register(claims: auth.Claims = Depends(current_claims)):
    """What personal information this deployment holds, generated from the same
    flags the schema generator used to decide what to mask — so the register
    cannot drift from what the database actually enforces."""
    return _with_conn(privacy.personal_data_register)


@app.get("/privacy/subject/{type}/{obj_id}")
def subject_access(type: str, obj_id: str,
                   claims: auth.Claims = Depends(current_claims)):
    """Everything held about one data subject: the record, what links to it,
    every change ever made, and where it came from.

    Requires PII clearance. A subject-access request returns unredacted personal
    information by definition, so answering one is itself a privileged act — and
    it is logged like any other."""
    if not claims.has(auth.PII_ROLE):
        raise HTTPException(
            status_code=403,
            detail=f"answering a subject access request requires the "
                   f"{auth.PII_ROLE!r} role")
    return _with_conn(lambda c: privacy.subject_access_report(c, type, obj_id,
                                                              actor=claims.username))


# ── operations ───────────────────────────────────────────────────────────────
@app.get("/lineage/{type}/{obj_id}")
def lineage(type: str, obj_id: str, claims: auth.Claims = Depends(current_claims)):
    """Where one record came from: the source rows that fed it, per feed, with
    first/last seen — provenance the ingest ledger already writes, exposed.
    Foundry's lineage is dataset-level; this answers PER RECORD.

    Gated on the caller being able to SEE the object (their role, their row
    scope): a record's provenance describes the record, and a caller who may
    not read the row is not owed the fact that it exists."""
    def fetch(conn):
        repo.get_object(conn, claims.db_role, type, obj_id, actor=claims.username)
        cur = conn.cursor(row_factory=dict_row)
        table = cur.execute("SELECT backing_table FROM object_type WHERE api_name=%s",
                            (type,)).fetchone()
        # The ledger stores the natural key VERBATIM (idempotency needs the
        # exact string), and a natural key can be personal — the sa_id-keyed
        # feed is why the reject store redacts it. So the READ path redacts:
        # an uncleared caller gets the marker whenever any property in the
        # feed's natural_key is pii-flagged. Same registry flags, same rule.
        rows = cur.execute(
            """SELECT ir.source_system, ir.feed,
                      CASE WHEN %s = 'app_pii' THEN ir.natural_key
                           WHEN EXISTS (
                               SELECT 1 FROM source_mapping sm
                                 JOIN source_system ss ON ss.id = sm.source_system_id
                                 JOIN property p ON p.object_type_id = sm.object_type_id
                                WHERE ss.api_name = ir.source_system
                                  AND sm.feed = ir.feed
                                  AND p.pii_flag
                                  AND sm.natural_key ? p.api_name)
                           THEN %s
                           ELSE ir.natural_key END AS natural_key,
                      ir.first_seen, ir.last_seen,
                      run.started_at AS last_run_at, run.status AS last_run_status
                 FROM ingest_record ir
                 LEFT JOIN LATERAL (
                     SELECT started_at, status FROM ingest_run r
                      WHERE r.source_system = ir.source_system AND r.feed = ir.feed
                      ORDER BY started_at DESC LIMIT 1) run ON true
                WHERE ir.target_table = %s AND ir.target_id = %s
                ORDER BY ir.first_seen""",
            (claims.db_role, privacy.REDACTED,
             table["backing_table"], str(obj_id))).fetchall()
        return {"type": type, "id": str(obj_id), "fed_by": rows,
                "note": None if rows else
                "no ingest provenance — created through an action or seeded"}
    return _with_conn(fetch)


@app.get("/health/feeds")
def feed_health(claims: auth.Claims = Depends(current_claims)):
    """Every declared feed against its declared cadence — the page an operator
    reads when 'is the data current?' is the question."""
    return _with_conn(lambda c: ingest_schedule.feed_health(c))


@app.post("/ingest/{source}")
async def push_records(source: str, request: Request,
                       authorization: str = Header(default=None)):
    """A source pushes its changed records (for FHIR: a Bundle or NDJSON), and
    every feed it declares runs over them through the ordinary pipeline.

    A machine on its own schedule, so a STATIC token (OE_INGEST_TOKEN), as for
    /metrics. Unset, the route does not exist: a deployment that has not
    chosen to accept pushes answers 404, not "wrong token"."""
    expected = os.environ.get("OE_INGEST_TOKEN")
    if not expected:
        raise HTTPException(status_code=404, detail="Not Found")
    parts = (authorization or "").split(None, 1)
    supplied = parts[1].strip() if len(parts) == 2 and parts[0].lower() == "bearer" else ""
    if not secrets.compare_digest(supplied.encode(), expected.encode()):
        raise HTTPException(status_code=401, detail="ingest token required",
                            headers={"WWW-Authenticate": "Bearer"})
    # Refuse on the declared length before reading, then check what arrived:
    # a missing or lying Content-Length must not buy an unbounded read.
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > ingest_push.MAX_PUSH_BYTES:
        raise HTTPException(status_code=413, detail="push larger than 10 MB; split it")
    body = await request.body()
    if len(body) > ingest_push.MAX_PUSH_BYTES:
        raise HTTPException(status_code=413, detail="push larger than 10 MB; split it")
    request.state.actor = f"ingest:{source}"
    return await run_in_threadpool(
        _with_conn, lambda c: ingest_push.push(c, source, body.decode("utf-8")))


@app.get("/health")
def health():
    """Liveness + database reachability, for the load balancer. Public, and
    deliberately says nothing about what this deployment contains."""
    try:
        with _conn() as conn:
            conn.execute("SELECT 1")
    except Exception as e:
        # The driver's message names the host, port and login, and this route
        # is public: the detail goes to the log, never to the caller.
        ops.emit("error", "health check: database unreachable", error=str(e))
        raise HTTPException(status_code=503, detail="database unreachable")
    return {"status": "ok"}


@app.get("/health/detail")
def health_detail(claims: auth.Claims = Depends(current_claims)):
    """What this process can actually do. Behind auth because the pack and
    function inventory describes the deployment, and "the server is up" and
    "the server can execute this tenant's actions" are different facts."""
    return {"data": {"status": "ok", "env": ops.ENV, "packs": LOADED_PACKS,
                     "functions": sorted(_REGISTRY), "pool": db.stats(),
                     "warnings": ops.config_problems()}}


@app.get("/metrics", include_in_schema=False)
def prometheus_metrics(authorization: str = Header(default=None)):
    """Prometheus exposition. Guarded by a STATIC token (OE_METRICS_TOKEN)
    rather than a user bearer, because a scraper is a machine on a schedule,
    not a person with a password — and additionally blocked at the edge by the
    Caddyfile, so the token is the inner of two walls. When no token is
    configured the endpoint is open, which is a dev posture; production boot
    warns about it via ops.config_problems.

    Pool gauges are read at scrape time; requests/latency/login counters are
    recorded where they happen."""
    expected = os.environ.get("OE_METRICS_TOKEN")
    if expected:
        parts = (authorization or "").split(None, 1)
        supplied = parts[1].strip() if len(parts) == 2 and parts[0].lower() == "bearer" else ""
        if not secrets.compare_digest(supplied, expected):
            raise HTTPException(status_code=401, detail="metrics token required")
    try:
        pool = db.stats()
    except Exception:
        pool = {}
    try:
        with _conn() as conn:
            feeds = ingest_schedule.feed_health(conn)
    except Exception:
        feeds = []               # a dead DB must not take the scrape down with it
    from fastapi.responses import PlainTextResponse
    return PlainTextResponse(metrics.render(pool, feeds),
                             media_type="text/plain; version=0.0.4")
