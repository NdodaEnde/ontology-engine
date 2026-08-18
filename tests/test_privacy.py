"""Personal-information handling: redaction, the register, and subject access.

The headline test is `test_the_audit_trail_no_longer_leaks_masked_values`. It
pins shut a real hole this work found: `audit_log.before_state` and
`after_state` are JSON snapshots of the rows that changed, and the governance
tables have no RLS — so a caller with no PII clearance could read a masked
`drug_text` straight out of the audit trail. Column masking that holds on the
object path and not the audit path is not masking.
"""

import pytest
from fastapi.testclient import TestClient

from ontology_engine import auth, engine, privacy
from ontology_engine.generator import apply_plan, build_plan
from ontology_engine.runtime.app import app

client = TestClient(app)


@pytest.fixture
def clinic(gen):
    """A patient with a prescription — masked properties on both."""
    ot = gen.execute(
        "INSERT INTO object_type (api_name, backing_table, description) "
        "VALUES ('patient','patient','Patients under our care') RETURNING id").fetchone()["id"]
    for name, dtype, pii in (("file_number", "text", False), ("full_name", "text", True),
                             ("sa_id", "text", True)):
        gen.execute("INSERT INTO property (object_type_id, api_name, data_type, pii_flag) "
                    "VALUES (%s,%s,%s,%s)", (ot, name, dtype, pii))
    pr = gen.execute(
        "INSERT INTO object_type (api_name, backing_table) "
        "VALUES ('prescription','prescription') RETURNING id").fetchone()["id"]
    for name, dtype, pii in (("nappi_code", "text", False), ("drug_text", "text", True),
                             ("quantity", "integer", False)):
        gen.execute("INSERT INTO property (object_type_id, api_name, data_type, pii_flag) "
                    "VALUES (%s,%s,%s,%s)", (pr, name, dtype, pii))
    gen.execute(
        "INSERT INTO link_type (api_name, from_type, to_type, cardinality, join_mechanism, "
        "fk_property) VALUES ('patient_prescriptions',%s,%s,'one_to_many','fk_column','patient_id')",
        (ot, pr))
    apply_plan(gen, build_plan(gen))

    patient = gen.execute(
        "INSERT INTO patient (file_number, full_name, sa_id) "
        "VALUES ('F1','Jane Dlamini','7503145012087') RETURNING id").fetchone()["id"]
    return patient


def _audited_change(conn, patient):
    """Make a real audited mutation carrying personal values."""
    # Idempotent: action_type rows outlive the per-test cleanup, which only
    # resets governance posture on the pack-declared ones.
    conn.execute(
        "INSERT INTO action_type (api_name, params_schema, function_ref, requires_approval, "
        "pii_params, side_effect) VALUES ('add_script', %s, 'add_script', false, %s, 'test') "
        "ON CONFLICT (api_name) DO UPDATE SET pii_params = EXCLUDED.pii_params, "
        "requires_approval = EXCLUDED.requires_approval",
        ('{"type":"object","properties":{"drug_text":{"type":"string"},'
         '"patient_id":{"type":"string"}},"additionalProperties":false}',
         '["drug_text"]'))

    from ontology_engine.functions import Mutation, register_function

    @register_function("add_script")
    class AddScript:
        def lock_targets(self, params):
            return []

        def apply(self, cur, locked, params, invocation_id=None, actor=None):
            cur.execute(
                "INSERT INTO prescription (nappi_code, drug_text, quantity, patient_id) "
                "VALUES ('3001570', %s, 30, %s) RETURNING *",
                (params["drug_text"], params["patient_id"]))
            row = cur.fetchone()
            return [Mutation("prescription", row["id"], before=None, after=dict(row))]

    return engine.execute(conn, "add_script",
                          {"drug_text": "Panado 500mg", "patient_id": str(patient)}, "dr.a")


# ── the leak, and its closure ────────────────────────────────────────────────
def test_the_audit_trail_no_longer_leaks_masked_values(clinic, gen, bearer):
    _audited_change(gen, clinic)

    # the object path masks drug_text …
    rows = client.get("/objects/prescription", headers=bearer("clerk")).json()["data"]
    assert "drug_text" not in rows[0]

    # … and so, now, does the audit path
    trail = client.get("/audit", headers=bearer("clerk")).json()["data"]
    after = trail[0]["after_state"]
    assert after["drug_text"] == privacy.REDACTED
    assert after["nappi_code"] == "3001570", "non-personal fields must stay readable"
    assert "drug_text" in after, "the KEY must remain — a missing key reads as 'never changed'"

    # a cleared caller still sees everything; this is redaction, not deletion
    cleared = client.get("/audit", headers=bearer("dr.x", auth.PII_ROLE)).json()["data"]
    assert cleared[0]["after_state"]["drug_text"] == "Panado 500mg"


def test_the_proposal_store_redacts_declared_personal_parameters(clinic, gen, bearer):
    """Proposals hold action inputs verbatim, so the approval inbox is the other
    path that would otherwise bypass masking."""
    gen.execute("UPDATE action_type SET requires_approval = true, approver_role = 'approver' "
                "WHERE api_name = 'add_script'")
    _audited_change(gen, clinic)   # registers the action
    from ontology_engine import proposals
    proposals.propose(gen, "add_script",
                      {"drug_text": "Panado 500mg", "patient_id": str(clinic)}, "dr.a")

    plain = client.get("/proposals", headers=bearer("clerk")).json()["data"][0]
    assert plain["proposed_params"]["drug_text"] == privacy.REDACTED
    assert plain["proposed_params"]["patient_id"] != privacy.REDACTED  # not declared personal

    cleared = client.get("/proposals", headers=bearer("dr.x", auth.PII_ROLE)).json()["data"][0]
    assert cleared["proposed_params"]["drug_text"] == "Panado 500mg"


def test_redaction_keeps_shape_and_handles_nothing_to_redact():
    assert privacy.redact(None, {"a"}) is None
    assert privacy.redact({"a": 1}, set()) == {"a": 1}
    assert privacy.redact({"a": 1, "b": 2}, {"b"}) == {"a": 1, "b": privacy.REDACTED}


# ── the register ─────────────────────────────────────────────────────────────
def test_register_is_generated_from_what_the_database_enforces(clinic, gen, bearer):
    register = client.get("/privacy/register", headers=bearer("clerk")).json()["data"]
    by_type = {e["object_type"]: e for e in register["object_types"]}

    assert set(by_type) == {"patient", "prescription"}
    assert {p["property"] for p in by_type["patient"]["personal_properties"]} == {
        "full_name", "sa_id"}
    assert by_type["patient"]["purpose"] == "Patients under our care"
    assert by_type["patient"]["backing_table"] == "patient"


def test_register_names_what_has_not_been_declared(clinic, gen, bearer):
    """A register that invents a purpose is worse than one admitting it is
    incomplete — the gap is the actionable part."""
    register = client.get("/privacy/register", headers=bearer("clerk")).json()["data"]
    assert "prescription" in register["undeclared"]["object_types_without_purpose"]
    assert "patient" not in register["undeclared"]["object_types_without_purpose"]


def test_register_warns_about_the_stores_that_hold_copies(clinic, gen, bearer):
    register = client.get("/privacy/register", headers=bearer("clerk")).json()["data"]
    stores = {s["store"]: s for s in register["governance_stores"]}
    assert set(stores) == {"audit_log", "proposal", "ingest_reject"}
    # the reject queue redacts at write — the register must say so, not warn
    # about a leak that no longer exists
    assert "redacted at write" in stores["ingest_reject"]["control"]


# ── subject access (POPIA s23) ───────────────────────────────────────────────
def test_subject_access_returns_the_record_its_links_and_its_history(clinic, gen, bearer):
    _audited_change(gen, clinic)
    r = client.get(f"/privacy/subject/patient/{clinic}",
                   headers=bearer("dr.x", auth.PII_ROLE))
    assert r.status_code == 200
    report = r.json()["data"]

    assert report["subject"]["record"]["full_name"] == "Jane Dlamini"
    assert report["related"]["patient_prescriptions"]["records"][0]["drug_text"] == "Panado 500mg"
    assert len(report["history"]) == 1
    assert report["history"][0]["action_api_name"] == "add_script"


def test_answering_a_subject_access_request_is_itself_privileged(clinic, gen, bearer):
    """It returns unredacted personal information by definition."""
    assert client.get(f"/privacy/subject/patient/{clinic}",
                      headers=bearer("clerk")).status_code == 403
    assert client.get(f"/privacy/subject/patient/{clinic}").status_code == 401


def test_subject_access_on_an_unknown_record_is_404(clinic, gen, bearer):
    headers = bearer("dr.x", auth.PII_ROLE)
    assert client.get("/privacy/subject/patient/00000000-0000-0000-0000-000000000000",
                      headers=headers).status_code == 404
    assert client.get("/privacy/subject/nope/1", headers=headers).status_code == 404


def test_subject_access_covers_every_link_shape(clinic, gen, bearer):
    """The review found the report only followed one_to_many links — a pack
    adding a one_to_one or many_to_many link would have its records silently
    omitted from a LEGAL disclosure. All three shapes, both directions, must
    appear, and their audit history with them."""
    # one_to_one: a next-of-kin record pointing AT the patient
    nok = gen.execute(
        "INSERT INTO object_type (api_name, backing_table) VALUES ('nok','nok') RETURNING id"
    ).fetchone()["id"]
    gen.execute("INSERT INTO property (object_type_id, api_name, data_type, pii_flag) "
                "VALUES (%s,'nok_name','text',true)", (nok,))
    pat = gen.execute("SELECT id FROM object_type WHERE api_name='patient'").fetchone()["id"]
    gen.execute(
        "INSERT INTO link_type (api_name, from_type, to_type, cardinality, join_mechanism, fk_property) "
        "VALUES ('patient_nok',%s,%s,'one_to_one','fk_column','patient_ref')", (nok, pat))
    # many_to_many: a care team
    team = gen.execute(
        "INSERT INTO object_type (api_name, backing_table) VALUES ('care_team','care_team') RETURNING id"
    ).fetchone()["id"]
    gen.execute("INSERT INTO property (object_type_id, api_name, data_type) "
                "VALUES (%s,'team_name','text')", (team,))
    gen.execute(
        "INSERT INTO link_type (api_name, from_type, to_type, cardinality, join_mechanism) "
        "VALUES ('patient_care_teams',%s,%s,'many_to_many','join_table')", (pat, team))
    from ontology_engine.generator import apply_plan, build_plan
    apply_plan(gen, build_plan(gen))

    gen.execute("INSERT INTO nok (nok_name, patient_ref) VALUES ('Thabo D.', %s)", (clinic,))
    tid = gen.execute(
        "INSERT INTO care_team (team_name) VALUES ('Renal Unit') RETURNING id").fetchone()["id"]
    gen.execute("INSERT INTO patient_care_teams (from_id, to_id) VALUES (%s,%s)", (clinic, tid))

    report = client.get(f"/privacy/subject/patient/{clinic}",
                        headers=bearer("dr.x", auth.PII_ROLE)).json()["data"]

    assert report["related"]["patient_nok"]["records"][0]["nok_name"] == "Thabo D."
    assert report["related"]["patient_care_teams"]["records"][0]["team_name"] == "Renal Unit"
