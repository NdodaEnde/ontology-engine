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

    def apply(self, cur, locked, params):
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
            "INSERT INTO lab_result (sample_id, determinand_code, value, unit, exceedance) "
            "VALUES (%s, %s, %s, %s, %s) RETURNING *",
            (params["sample_id"], verdict.entry.determinand_code, params["value"],
             params.get("unit") or verdict.entry.unit, verdict.exceedance),
        )
        row = cur.fetchone()
        return [Mutation("lab_result", row["id"], before=None, after=dict(row))]
