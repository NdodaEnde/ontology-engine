"""Water-ops domain functions (action implementations).

These run inside the action engine's write path, so when they call the moat
validators (determinand resolver, discharge limits) the checks are enforced
transactionally and audited — a garbage result never persists, and a genuine
exceedance is never silently dropped.
"""

from ontology_engine.errors import RevalidationError, ValidationError
from ontology_engine.functions import Mutation, register_function

from .validators import resolve_determinand, validate_result


@register_function("record_lab_result")
class RecordLabResult:
    """Record a lab result against a sample, resolving the determinand to a
    canonical code and evaluating it against the discharge limits.

    The domain rule that shapes this function: an EXCEEDANCE IS DATA. Water that
    failed its limit really left the works; refusing to record it would make the
    compliance picture look better by knowing less. So limit violations persist
    with `exceedance = true` (the dashboard's red flag), and the write is only
    refused when the result cannot be trusted at all — unknown determinand, or
    a unit that doesn't match the limit it would be judged against."""

    def lock_targets(self, params):
        return [("lab_sample", "id", params["sample_id"])]

    def apply(self, cur, locked, params, invocation_id=None, actor=None):
        sample = locked[("lab_sample", params["sample_id"])]
        if sample is None:
            raise RevalidationError("lab sample not found")

        # 1. resolve the determinand to a canonical code (corpus-then-fuzzy)
        code = params.get("determinand_code")
        text = params.get("determinand_text")
        if not code:
            if not text:
                raise ValidationError("provide either determinand_code or determinand_text")
            matches = resolve_determinand(text)
            if not matches:
                raise ValidationError(f"no determinand match for {text!r}")
            code = matches[0].code

        # 2. judge the value against the limit for this regime
        verdict = validate_result(
            code, params["value"],
            regime=params.get("regime", "general_limit"),
            unit=params.get("unit"))
        if verdict.errors:
            raise ValidationError("cannot evaluate result: " + "; ".join(verdict.errors))

        # 3. write the result — exceedances included, flagged
        cur.execute(
            "INSERT INTO lab_result (sample_id, determinand_text, determinand_code, "
            "value, unit, exceedance) VALUES (%s, %s, %s, %s, %s, %s) RETURNING *",
            (params["sample_id"], text, verdict.entry.determinand_code, params["value"],
             params.get("unit") or verdict.entry.unit, verdict.exceedance),
        )
        row = cur.fetchone()
        return [Mutation("lab_result", row["id"], before=None, after=dict(row))]


@register_function("evaluate_lab_result")
class EvaluateLabResult:
    """Evaluate one ingested lab result: resolve the determinand the lab's
    spelling refers to, judge the value against the regime's limit, and stamp
    the row with the canonical code and the exceedance flag.

    Ingest lands results RAW (core's pipeline has no domain hooks, by design),
    so evaluation is a second, audited pass — each row a locked mutation with a
    before/after, re-runnable when the regime changes (e.g. once the works'
    actual licence limits are loaded)."""

    def lock_targets(self, params):
        return [("lab_result", "id", params["result_id"])]

    def apply(self, cur, locked, params, invocation_id=None, actor=None):
        row = locked[("lab_result", params["result_id"])]
        if row is None:
            raise RevalidationError("lab result not found")

        code = row["determinand_code"]
        if not code:
            text = row["determinand_text"]
            if not text:
                raise ValidationError("result has neither determinand_code nor determinand_text")
            matches = resolve_determinand(text)
            if not matches:
                raise ValidationError(f"no determinand match for {text!r}")
            code = matches[0].code

        verdict = validate_result(
            code, row["value"],
            regime=params.get("regime", "general_limit"),
            unit=row["unit"])
        if verdict.errors:
            raise ValidationError("cannot evaluate result: " + "; ".join(verdict.errors))

        cur.execute(
            "UPDATE lab_result SET determinand_code=%s, exceedance=%s, "
            "unit=COALESCE(unit, %s) WHERE id=%s RETURNING *",
            (verdict.entry.determinand_code, verdict.exceedance,
             verdict.entry.unit, params["result_id"]))
        after = cur.fetchone()
        return [Mutation("lab_result", after["id"], before=dict(row), after=dict(after))]


def evaluate_pending_results(conn, actor, *, regime="general_limit"):
    """Evaluate every un-judged result through the action engine — one audited
    invocation per row, so the compliance picture is accountable per result.

    A result that cannot be evaluated (a spelling the resolver does not know
    yet) is REPORTED, not fatal: the rest of the batch must still land, and the
    failures list is exactly the work-queue for growing the resolver corpus."""
    from ontology_engine import engine

    pending = [r["id"] for r in conn.execute(
        "SELECT id FROM lab_result WHERE exceedance IS NULL ORDER BY id").fetchall()]
    evaluated, failures = 0, []
    for rid in pending:
        try:
            engine.execute(conn, "evaluate_lab_result",
                           {"result_id": str(rid), "regime": regime}, actor)
            evaluated += 1
        except ValidationError as e:
            failures.append({"result_id": str(rid), "reason": str(e)})
    return {"pending": len(pending), "evaluated": evaluated, "failures": failures}
