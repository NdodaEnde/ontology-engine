"""The district demand page: the pack's screen in the engine console.

  GET /demand/             the page (holds no data, like the console itself)
  GET /demand/register     the register, built now from current classifications
  GET /demand/review       the review queue: lines a person must check
  GET /demand/categories   the taxonomy's categories, for the reclassify picker

Every read runs as the CALLER (their database role and row scope), so a user
scoped to some projects gets a register of those projects only. The page's
buttons do not write through these routes: Confirm and Reclassify call
/actions, the governed path, so the approval gate and the audit trail are the
engine's, not a second copy here.

The register is computed on request from the classifications that exist now.
It is a working view, not a published register: publishing a frozen,
reproducible version (register_version) is still to be built.
"""

import pathlib

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse
from psycopg.rows import dict_row

from ontology_engine.runtime import db
from ontology_engine.runtime.pack_api import (
    current_claims,
    register_page,
    register_router,
)
from ontology_engine.runtime.repository import _require_role, _set_role

from .mechanism.register import build_register

router = APIRouter(prefix="/demand", tags=["district demand"])
register_router(router)
register_page("/demand/", "District demand",
              "What the capital pipeline will need, by quarter and stage; review queue; budget check")

PAGE = pathlib.Path(__file__).parent / "demand_page.html"

_LINES = """
SELECT d.project_ref, d.file_name, l.file_sha256, l.sheet, l.row_number, l.item_no,
       l.section, l.description, l.raw_description, l.unit_raw,
       l.quantity AS line_quantity, l.rate, l.amount, l.flags AS line_flags,
       c.id AS classification_id, c.category_code, c.category_name, c.unit, c.quantity,
       c.attributes, c.confidence, c.method, c.status, c.needs_review, c.flags
  FROM idm_boq_line l
  JOIN idm_boq_document d ON d.id = l.document_id
  LEFT JOIN idm_line_classification c
         ON c.line_id = l.id AND c.taxonomy_version = %s
 WHERE d.doc_status = 'current'
"""


def _taxonomy():
    from .functions import taxonomy  # cached; imported late to keep import order free
    return taxonomy()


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
def register(claims=Depends(current_claims)):
    tax = _taxonomy()

    def q(cur):
        projects = cur.execute(
            "SELECT p.project_ref, p.name, p.stage, p.start_date, p.end_date, p.ward_code, "
            "       p.project_type, m.name AS municipality_name "
            "  FROM idm_project p LEFT JOIN idm_local_municipality m ON m.id = p.municipality_id "
            " ORDER BY p.project_ref").fetchall()
        lines = cur.execute(_LINES, (tax.version,)).fetchall()
        allocations = cur.execute(
            "SELECT project_ref, financial_year, amount FROM idm_funding_allocation").fetchall()
        return projects, lines, allocations

    projects, lines, allocations = _read(claims, q)
    return {"data": build_register(projects, lines, allocations, tax)}


@router.get("/review")
def review(claims=Depends(current_claims), limit: int = Query(default=200, ge=1, le=1000)):
    """Lines waiting for a person, least certain first. A line the rules have
    not reached yet is not here: it is pending, not doubtful."""
    tax = _taxonomy()

    def q(cur):
        return cur.execute(
            _LINES + " AND c.needs_review "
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
