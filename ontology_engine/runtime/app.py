"""FastAPI surface for the object runtime.

    GET /objects/{type}                  list + filter
    GET /objects/{type}/{obj_id}         single instance
    GET /objects/{type}/{obj_id}/links/{lt}   traverse a link

The caller's role arrives in the `X-Role` header (a stand-in for real JWT auth);
it is validated against the allowed app roles and used to scope every read. All
reads pass through RLS — a caller only sees the rows and columns its role permits.
"""

import os

import psycopg
from fastapi import FastAPI, Header, HTTPException, Query, Request
from psycopg.rows import dict_row

from . import repository as repo

app = FastAPI(title="Ontology Object Runtime")

DB_URL = os.environ.get(
    "DATABASE_URL", "postgresql://postgres:postgres@127.0.0.1:54322/postgres"
)


def _conn():
    return psycopg.connect(DB_URL, row_factory=dict_row)


def _role(x_role):
    role = x_role or "app_read"
    if role not in repo.ALLOWED_ROLES:
        raise HTTPException(status_code=403, detail=f"unknown role: {role}")
    return role


def _run(fn):
    try:
        return {"data": fn()}
    except repo.NotFound as e:
        raise HTTPException(status_code=404, detail=str(e))
    except repo.BadRequest as e:
        raise HTTPException(status_code=400, detail=str(e))
    except repo.Forbidden as e:
        raise HTTPException(status_code=403, detail=str(e))


@app.get("/objects/{type}")
def list_objects(type: str, request: Request,
                 x_role: str = Header(default=None),
                 limit: int = Query(default=None), offset: int = Query(default=0)):
    role = _role(x_role)
    filters = {k: v for k, v in request.query_params.items() if k not in ("limit", "offset")}
    conn = _conn()
    try:
        return _run(lambda: repo.list_objects(conn, role, type, filters, limit, offset))
    finally:
        conn.close()


@app.get("/objects/{type}/{obj_id}")
def get_object(type: str, obj_id: str, x_role: str = Header(default=None)):
    role = _role(x_role)
    conn = _conn()
    try:
        return _run(lambda: repo.get_object(conn, role, type, obj_id))
    finally:
        conn.close()


@app.get("/objects/{type}/{obj_id}/links/{lt}")
def traverse(type: str, obj_id: str, lt: str,
             x_role: str = Header(default=None),
             limit: int = Query(default=None), offset: int = Query(default=0)):
    role = _role(x_role)
    conn = _conn()
    try:
        return _run(lambda: repo.traverse_link(conn, role, type, obj_id, lt, limit, offset))
    finally:
        conn.close()
