"""Infrastructure-demand domain functions (action implementations).

Classification runs through the action engine, not as a batch UPDATE: each
line's classification is a locked, audited mutation with a before/after, so
"why does the register say 9,500 m of 75 mm uPVC?" has an answer that names
the run, the taxonomy version and — where a person decided — the person.

Ingest lands BOQ lines raw (core's pipeline has no domain hooks, by design);
`classify_pending_lines` is the second, audited pass, the same shape as the
water-ops pack's `evaluate_pending_results`.
"""

from functools import lru_cache

from psycopg.types.json import Json

from ontology_engine.errors import RevalidationError, ValidationError
from ontology_engine.functions import Mutation, register_function

from .mechanism.classify import classify, extract_attributes, needs_review
from .mechanism.models import LineItem
from .mechanism.taxonomy import load_taxonomy
from .pack import STAGES

HUMAN_STATUSES = ("confirmed", "overridden")


@lru_cache(maxsize=1)
def taxonomy():
    return load_taxonomy()


def _line_item(row) -> LineItem:
    return LineItem(
        project_id="", source_file=row["file_sha256"], sheet=row["sheet"],
        row=row["row_number"], item_no=row["item_no"], section=row["section"],
        description=row["description"], raw_description=row["raw_description"] or "",
        unit_raw=row["unit_raw"],
        quantity=float(row["quantity"]) if row["quantity"] is not None else None,
        rate=float(row["rate"]) if row["rate"] is not None else None,
        amount=float(row["amount"]) if row["amount"] is not None else None,
        flags=list(row["flags"] or []),
    )


@register_function("classify_boq_line")
class ClassifyBoqLine:
    """Classify one BOQ line under the current taxonomy version.

    The rule that shapes this function: A HUMAN DECISION OUTRANKS A RE-RUN.
    A line someone confirmed or overrode is left alone, whatever the rules now
    say — otherwise every taxonomy release would silently undo the quantity
    surveyor's work, and the review queue would never empty."""

    def lock_targets(self, params):
        return [("idm_boq_line", "id", params["line_id"])]

    def apply(self, cur, locked, params, invocation_id=None, actor=None):
        line = locked[("idm_boq_line", params["line_id"])]
        if line is None:
            raise RevalidationError("BOQ line not found")
        tax = taxonomy()

        cur.execute(
            "SELECT * FROM idm_line_classification WHERE line_id=%s AND taxonomy_version=%s",
            (line["id"], tax.version))
        existing = cur.fetchone()
        if existing is not None and existing["status"] in HUMAN_STATUSES:
            return []

        ci = classify(_line_item(line), tax)
        values = {
            "category_code": ci.category,
            "category_name": ci.category_name,
            "unit": ci.unit,
            "quantity": ci.quantity,
            "attributes": Json(ci.attributes),
            "confidence": ci.confidence,
            "method": ci.method,
            "status": "auto",
            "taxonomy_version": tax.version,
            "flags": Json(list(line["flags"] or []) + ci.flags),
            "needs_review": needs_review(ci),
        }
        if existing is None:
            cols = ", ".join(["line_id", *values])
            marks = ", ".join(["%s"] * (len(values) + 1))
            cur.execute(f"INSERT INTO idm_line_classification ({cols}) VALUES ({marks}) "
                        "RETURNING *", (line["id"], *values.values()))
            after = cur.fetchone()
            return [Mutation("line_classification", after["id"], None, dict(after))]

        sets = ", ".join(f"{k}=%s" for k in values)
        cur.execute(f"UPDATE idm_line_classification SET {sets} WHERE id=%s RETURNING *",
                    (*values.values(), existing["id"]))
        after = cur.fetchone()
        return [Mutation("line_classification", after["id"], dict(existing), dict(after))]


@register_function("confirm_classification")
class ConfirmClassification:
    """An analyst agrees with the automatic classification. It leaves the
    review queue and becomes a human decision that re-runs will not touch."""

    def lock_targets(self, params):
        return [("idm_line_classification", "id", params["classification_id"])]

    def apply(self, cur, locked, params, invocation_id=None, actor=None):
        row = locked[("idm_line_classification", params["classification_id"])]
        if row is None:
            raise RevalidationError("classification not found")
        if row["category_code"] is None:
            raise ValidationError("an unclassified line cannot be confirmed; reclassify it")
        if row["status"] == "overridden":
            # Confirming would relabel a quantity surveyor's override as an
            # analyst's agreement with the rules — a different claim.
            raise RevalidationError("classification was overridden by a quantity surveyor")
        cur.execute(
            "UPDATE idm_line_classification SET status='confirmed', needs_review=false, "
            "decided_by=%s, decided_at=now() WHERE id=%s RETURNING *", (actor, row["id"]))
        after = cur.fetchone()
        return [Mutation("line_classification", after["id"], dict(row), dict(after))]


@register_function("reclassify_line")
class ReclassifyLine:
    """Override what a BOQ line is. Gated: the quantity surveyor approves, and
    the approver is the actor recorded on the row and in the audit trail."""

    def lock_targets(self, params):
        return [("idm_line_classification", "id", params["classification_id"])]

    def apply(self, cur, locked, params, invocation_id=None, actor=None):
        row = locked[("idm_line_classification", params["classification_id"])]
        if row is None:
            raise RevalidationError("classification not found")
        cat = taxonomy().by_code(params["category_code"])
        cur.execute("SELECT description FROM idm_boq_line WHERE id=%s", (row["line_id"],))
        description = cur.fetchone()["description"]
        cur.execute(
            "UPDATE idm_line_classification SET category_code=%s, category_name=%s, "
            "attributes=%s, confidence=1.0, method='human', status='overridden', "
            "needs_review=false, decided_by=%s, decided_at=now(), reason=%s "
            "WHERE id=%s RETURNING *",
            (cat.code, cat.name, Json(extract_attributes(description, cat.attributes)),
             actor, params["reason"], row["id"]))
        after = cur.fetchone()
        return [Mutation("line_classification", after["id"], dict(row), dict(after))]


@register_function("advance_project_stage")
class AdvanceProjectStage:
    """Move a project forward through the pipeline. Forward only: walking a
    project back (an award cancelled) is a correction with its own evidence
    trail, not this action run in reverse."""

    def lock_targets(self, params):
        return [("idm_project", "project_ref", params["project_ref"])]

    def apply(self, cur, locked, params, invocation_id=None, actor=None):
        row = locked[("idm_project", params["project_ref"])]
        if row is None:
            raise RevalidationError("project not found")
        current, target = row["stage"], params["to_stage"]
        if current not in STAGES:
            raise RevalidationError(f"project has unknown stage {current!r}")
        # Checked at APPROVAL time too (the engine re-runs apply under the
        # lock), so two proposals racing for the same project cannot both land.
        if STAGES.index(target) <= STAGES.index(current):
            raise RevalidationError(f"project is already {current!r}; stages only move forward")
        cur.execute("UPDATE idm_project SET stage=%s WHERE id=%s RETURNING *",
                    (target, row["id"]))
        after = cur.fetchone()
        return [Mutation("project", after["id"], dict(row), dict(after))]


def classify_pending_lines(conn, actor):
    """Classify every line that has no classification under the current
    taxonomy version — one audited invocation per line. Returns counts.

    Run after each `lines` sync, and again after a taxonomy release (which
    re-classifies `auto` rows and leaves human decisions alone)."""
    from ontology_engine import engine

    version = taxonomy().version
    pending = [r["id"] for r in conn.execute(
        "SELECT l.id FROM idm_boq_line l "
        "LEFT JOIN idm_line_classification c "
        "  ON c.line_id = l.id AND c.taxonomy_version = %s "
        "WHERE c.id IS NULL ORDER BY l.id", (version,)).fetchall()]
    for line_id in pending:
        engine.execute(conn, "classify_boq_line", {"line_id": str(line_id)}, actor)
    return {"pending": len(pending), "classified": len(pending), "taxonomy_version": version}


# The pack's console page (/demand) registers with the functions, so a
# deployment that loads the pack's actions also serves its screen.
from . import console  # noqa: E402, F401
