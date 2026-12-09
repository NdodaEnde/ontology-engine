"""The district demand page: the pack's screen in the engine console.

  GET /demand/             the page (holds no data, like the console itself)
  GET /demand/register     the working view, built now from current classifications,
                           with the digest a publish proposal must carry
  GET /demand/register?version=N   published version N, exactly as frozen
  GET /demand/versions     the published versions, newest first
  GET /demand/review       the review queue: lines a person must check
  GET /demand/categories   the taxonomy's categories, for the reclassify picker

Every read runs as the CALLER (their database role and row scope), so a user
scoped to some projects gets a register of those projects only. The page's
buttons do not write through these routes: Confirm and Reclassify call
/actions, the governed path, so the approval gate and the audit trail are the
engine's, not a second copy here.

The working view is computed on request from the classifications that exist
now. A published version is read back from what publish_register froze, never
recomputed, so a later taxonomy or reclassification cannot move it.
"""

import pathlib

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from psycopg.rows import dict_row

from ontology_engine.runtime import db
from ontology_engine.runtime.pack_api import (
    current_claims,
    register_page,
    register_router,
)
from ontology_engine.runtime.repository import _require_role, _set_role

from .inputs import LINES, read_inputs
from .mechanism.register import build_register, digest

router = APIRouter(prefix="/demand", tags=["district demand"])
register_router(router)
register_page("/demand/", "District demand",
              "What the capital pipeline will need, by quarter and stage; review queue; budget check")

PAGE = pathlib.Path(__file__).parent / "demand_page.html"

_VERSION_COLS = ("version_number, published_at, published_by, note, taxonomy_version, "
                 "register_sha256, projection_count")


def _taxonomy():
    from .functions import taxonomy  # cached; imported late to keep import order free
    return taxonomy()


def _version_meta(r):
    return {"version": r["version_number"], "published_at": r["published_at"],
            "published_by": r["published_by"], "note": r["note"],
            "taxonomy_version": r["taxonomy_version"], "register_sha256": r["register_sha256"],
            "projections": r["projection_count"]}


def _read(claims, fn):
    _require_role(claims.db_role)
    with db.connection() as conn, conn.transaction():
        cur = conn.cursor(row_factory=dict_row)
        _set_role(cur, claims.db_role, claims.username)
        return fn(cur)


@router.get("/", include_in_schema=False)
def page():
    """Unauthenticated like the console: the page holds no data and uses the
    console's session for every call it makes."""
    return FileResponse(PAGE, media_type="text/html")


@router.get("/register")
def register(claims=Depends(current_claims), version: str = Query(default=None)):
    if version is not None:
        row = _read(claims, lambda cur: cur.execute(
            f"SELECT register, {_VERSION_COLS} FROM idm_register_version "
            "WHERE version_status = 'published' AND version_number = %s", (version,)).fetchone())
        if row is None:
            raise HTTPException(404, f"no published version {version}")
        return {"data": {**row["register"], "published": _version_meta(row)}}

    from .functions import current_inputs_digest
    tax = _taxonomy()

    def q(cur):
        inputs = read_inputs(cur, tax.version)
        last = cur.execute(
            f"SELECT {_VERSION_COLS} FROM idm_register_version "
            "WHERE version_status = 'published' ORDER BY published_at DESC LIMIT 1").fetchone()
        return inputs, last

    (projects, lines, allocations), last = _read(claims, q)
    reg = build_register(projects, lines, allocations, tax)
    reg["publish"] = {
        # A publish proposal carries this; approval recomputes it.
        "inputs_sha256": current_inputs_digest(projects, lines, allocations),
        "waiting": reg["summary"]["review"],
        "last": _version_meta(last) if last else None,
        "changed_since_last": last is None or last["register_sha256"] != digest(reg_without_publish(reg)),
    }
    return {"data": reg}


def reg_without_publish(reg):
    return {k: v for k, v in reg.items() if k != "publish"}


@router.get("/versions")
def versions(claims=Depends(current_claims)):
    rows = _read(claims, lambda cur: cur.execute(
        f"SELECT {_VERSION_COLS} FROM idm_register_version "
        "WHERE version_status = 'published' ORDER BY published_at DESC").fetchall())
    return {"data": [_version_meta(r) for r in rows]}


@router.get("/review")
def review(claims=Depends(current_claims), limit: int = Query(default=200, ge=1, le=1000)):
    """Lines waiting for a person, least certain first. A line the rules have
    not reached yet is not here: it is pending, not doubtful."""
    tax = _taxonomy()

    def q(cur):
        return cur.execute(
            LINES + " AND c.needs_review "
            "ORDER BY c.confidence, d.project_ref, l.sheet, l.row_number LIMIT %s",
            (tax.version, limit)).fetchall()

    rows = _read(claims, q)
    names = {p["project_ref"]: p["name"] for p in _read(
        claims, lambda cur: cur.execute("SELECT project_ref, name FROM idm_project").fetchall())}
    out = [{
        "classification_id": str(r["classification_id"]),
        "project_ref": r["project_ref"], "project_name": names.get(r["project_ref"]),
        "source": {"file": r["file_name"], "sheet": r["sheet"], "row": r["row_number"],
                   "item_no": r["item_no"]},
        "section": r["section"], "description": r["description"],
        "unit": r["unit_raw"],
        "quantity": float(r["line_quantity"]) if r["line_quantity"] is not None else None,
        "rate": float(r["rate"]) if r["rate"] is not None else None,
        "amount": float(r["amount"]) if r["amount"] is not None else None,
        "category_code": r["category_code"], "category_name": r["category_name"],
        "method": r["method"], "confidence": float(r["confidence"]),
        "flags": list(r["flags"] or []),
    } for r in rows]
    return {"data": out}


@router.get("/categories")
def categories(claims=Depends(current_claims)):
    tax = _taxonomy()
    return {"data": {"taxonomy_version": tax.version, "categories": [
        {"code": c.code, "name": c.name, "group": c.group} for c in tax.categories]}}
