"""Healthcare domain functions (action implementations).

These run inside the action engine's write path, so when they call the moat
validators (NAPPI resolve, ICD-10 MIT edits) the checks are enforced
transactionally and audited — a bad prescription never persists.
"""

from ontology_engine.errors import RevalidationError, ValidationError
from ontology_engine.functions import Mutation, register_function

from .validators import resolve_nappi, validate_diagnosis, validate_sa_id
from . import theatre  # noqa: F401 — registers the theatre domain functions
from .rules import flags  # noqa: F401 — registers record_case_findings
from . import object_functions  # noqa: F401 — registers the functions on objects


@register_function("prescribe")
class Prescribe:
    """Write a prescription for a patient, resolving the drug to a NAPPI code and
    validating the diagnosis against the SA ICD-10 MIT rules for that patient's
    age and sex."""

    def lock_targets(self, params):
        return [("patient", "id", params["patient_id"])]

    def apply(self, cur, locked, params, invocation_id=None, actor=None):
        patient = locked[("patient", params["patient_id"])]
        if patient is None:
            raise RevalidationError("patient not found")

        # 1. resolve the drug to a NAPPI code (corpus-then-fuzzy)
        nappi_code = params.get("nappi_code")
        drug_text = params.get("drug_text")
        if not nappi_code:
            if not drug_text:
                raise ValidationError("provide either nappi_code or drug_text")
            matches = resolve_nappi(drug_text)
            if not matches:
                raise ValidationError(f"no NAPPI match for {drug_text!r}")
            nappi_code = matches[0].nappi_code

        # 2. validate the diagnosis against the MIT, using the patient's age/sex
        age = None
        sa = validate_sa_id(patient.get("sa_id"))
        if sa.date_of_birth is not None:
            from datetime import date
            today = date.today()
            age = today.year - sa.date_of_birth.year - (
                (today.month, today.day) < (sa.date_of_birth.month, sa.date_of_birth.day))
        verdict = validate_diagnosis(
            params["icd10_code"], is_primary=True, age=age, sex=patient.get("sex"))
        if not verdict.ok:
            raise ValidationError("invalid diagnosis: " + "; ".join(verdict.errors))

        # 3. write the prescription
        cur.execute(
            "INSERT INTO prescription (patient_id, nappi_code, drug_text, icd10_code, quantity) "
            "VALUES (%s, %s, %s, %s, %s) RETURNING *",
            (params["patient_id"], nappi_code, drug_text, params["icd10_code"],
             params.get("quantity", 1)),
        )
        row = cur.fetchone()
        return [Mutation("prescription", row["id"], before=None, after=dict(row))]
