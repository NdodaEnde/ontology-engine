"""Integration: the infrastructure-demand pack plugs into the core engine unchanged.

Each test pins one design decision of the pack, through the real ingest
pipeline, action engine and generated tables:

  * a project register and BOQ workbooks land through core's pipeline via the
    pack's own adapter, and a re-sent intake converges instead of duplicating;
  * a BOQ for a project the register does not know is rejected with a reason,
    never landed as demand with no stage or place;
  * classification is an audited action per line, keyed by taxonomy version;
  * a human decision outranks a re-run — confirmed and overridden lines are
    never re-classified by the rules;
  * changing what a line IS takes a quantity surveyor who is not the proposer;
  * stages only move forward, and the infrastructure director signs the move;
  * supplier contact details are masked from the general role.
"""

import pytest

import packs.infrastructure_demand.functions  # noqa: F401 — registers the actions
from ontology_engine import engine, proposals
from ontology_engine.errors import (
    NotAuthorized,
    RevalidationError,
    SeparationOfDuties,
    ValidationError,
)
from ontology_engine.generator import apply_plan, build_plan
from ontology_engine.ingest import sync
from ontology_engine.runtime import repository
from packs.infrastructure_demand import pack
from packs.infrastructure_demand.functions import classify_pending_lines, taxonomy
from tests import infrastructure_demand_boqs as intake

FEEDS = ("projects", "documents", "lines")


@pytest.fixture
def district(gen, tmp_path):
    pack.load(gen)
    apply_plan(gen, build_plan(gen))
    intake.configure_access(gen)
    pack.install_boq_source(gen, "district_boqs", intake.write_intake(tmp_path))
    return gen


def _sync_all(conn, source="district_boqs"):
    return {feed: sync(conn, source, feed)["counts"] for feed in FEEDS}


def _classification(conn, description_like):
    return conn.execute(
        "SELECT c.* FROM idm_line_classification c JOIN idm_boq_line l ON l.id = c.line_id "
        "WHERE l.description ILIKE %s", (description_like,)).fetchone()


# --- registry + generated tables ---------------------------------------------

def test_tables_are_generated_with_the_pack_prefix_and_links(district):
    tables = {r["backing_table"] for r in district.execute(
        "SELECT backing_table FROM generated_table").fetchall()}
    assert {"idm_project", "idm_boq_document", "idm_boq_line",
            "idm_line_classification", "idm_supplier"} <= tables
    fks = {r["column_name"] for r in district.execute(
        "SELECT kcu.column_name FROM information_schema.table_constraints tc "
        "JOIN information_schema.key_column_usage kcu USING (constraint_name, table_name) "
        "WHERE tc.table_name='idm_boq_line' AND tc.constraint_type='FOREIGN KEY'").fetchall()}
    assert "document_id" in fks


def test_load_is_idempotent(district):
    pack.load(district)
    pack.load(district)
    n = district.execute("SELECT count(*) AS n FROM object_type WHERE pack_id=%s",
                         (pack.PACK_ID,)).fetchone()["n"]
    assert n == len(pack.OBJECT_TYPES)


# --- ingest -------------------------------------------------------------------

def test_intake_lands_and_a_resent_intake_converges(district):
    first = _sync_all(district)
    assert first["projects"]["inserted"] == 2
    assert first["documents"]["inserted"] == 2
    # water BOQ: 4 priced items + grave relocation; road BOQ: 2. Headings and the
    # parent clause are not lines.
    assert first["lines"]["inserted"] == 7
    assert sum(c["rejected"] for c in first.values()) == 0

    again = _sync_all(district)
    assert all(c["inserted"] == 0 for c in again.values())
    assert district.execute("SELECT count(*) AS n FROM idm_boq_line").fetchone()["n"] == 7

    pipe = district.execute(
        "SELECT l.*, d.project_ref FROM idm_boq_line l "
        "JOIN idm_boq_document d ON d.id = l.document_id "
        "WHERE l.item_no = '1.1(a)'").fetchone()
    # The sub-item carries its parent clause, and the line resolves to its project.
    assert pipe["description"].startswith("Supply, lay and joint uPVC Class 12 pipes")
    assert pipe["project_ref"] == "SYN-W-001"
    assert pipe["sheet"] == "Bill 1" and pipe["row_number"] == 7

    # A parser flag is a jsonb list, and lands as one (not as a Postgres array).
    trench = district.execute(
        "SELECT flags FROM idm_boq_line WHERE item_no = '1.2'").fetchone()
    assert trench["flags"] == ["amount_mismatch"]

    project = district.execute(
        "SELECT * FROM idm_project WHERE project_ref='SYN-W-001'").fetchone()
    assert project["municipality_id"] is not None and project["ward_code"] == "21507001"


def test_boq_for_an_unknown_project_is_rejected_not_landed(gen, tmp_path):
    pack.load(gen)
    apply_plan(gen, build_plan(gen))
    intake.configure_access(gen)
    pack.install_boq_source(gen, "district_boqs",
                            intake.write_intake(tmp_path, water_project="NO-SUCH-REF"))
    counts = _sync_all(gen)
    assert counts["documents"]["rejected"] == 1
    # ...and its lines have no document to hang from, so they are rejected too.
    assert counts["lines"]["rejected"] == 5
    reason = gen.execute(
        "SELECT reason FROM ingest_reject WHERE feed='documents'").fetchone()["reason"]
    assert "NO-SUCH-REF" in reason or "project" in reason.lower()


# --- classification -------------------------------------------------------------

def test_classification_is_an_audited_action_per_line(district):
    _sync_all(district)
    out = classify_pending_lines(district, "classifier.bot")
    assert out == {"pending": 7, "classified": 7, "taxonomy_version": taxonomy().version}

    pipe = _classification(district, "%110 mm%")
    assert pipe["category_code"] == "PL.PIPE" and pipe["status"] == "auto"
    assert pipe["attributes"]["diameter_mm"] == 110
    assert pipe["taxonomy_version"] == taxonomy().version

    unknown = _classification(district, "Exhumation%")
    assert unknown["category_code"] is None and unknown["needs_review"] is True

    audits = district.execute(
        "SELECT count(*) AS n FROM audit_log WHERE action_api_name='classify_boq_line' "
        "AND actor='classifier.bot'").fetchone()["n"]
    assert audits == 7

    # Nothing left pending: a second pass is a no-op, not a second set of rows.
    assert classify_pending_lines(district, "classifier.bot")["pending"] == 0
    assert district.execute(
        "SELECT count(*) AS n FROM idm_line_classification").fetchone()["n"] == 7


def test_a_rerun_leaves_human_decisions_alone(district):
    _sync_all(district)
    classify_pending_lines(district, "classifier.bot")
    pipe = _classification(district, "%110 mm%")
    engine.execute(district, "confirm_classification",
                   {"classification_id": str(pipe["id"])}, "alice")

    # Re-run the rules directly on the confirmed line: nothing changes, nothing audited.
    before = district.execute("SELECT count(*) AS n FROM audit_log").fetchone()["n"]
    engine.execute(district, "classify_boq_line", {"line_id": str(pipe["line_id"])},
                   "classifier.bot")
    after_row = _classification(district, "%110 mm%")
    assert after_row["status"] == "confirmed" and after_row["decided_by"] == "alice"
    assert district.execute("SELECT count(*) AS n FROM audit_log").fetchone()["n"] == before


def test_an_unclassified_line_cannot_be_confirmed(district):
    _sync_all(district)
    classify_pending_lines(district, "classifier.bot")
    unknown = _classification(district, "Exhumation%")
    with pytest.raises(ValidationError):
        engine.execute(district, "confirm_classification",
                       {"classification_id": str(unknown["id"])}, "alice")


def test_reclassify_needs_a_quantity_surveyor_who_did_not_propose_it(district):
    _sync_all(district)
    classify_pending_lines(district, "classifier.bot")
    unknown = _classification(district, "Exhumation%")
    params = {"classification_id": str(unknown["id"]), "category_code": "PROV.SUM",
              "reason": "Specialist heritage work under permit; treat as a provisional item"}

    proposed = engine.invoke(district, "reclassify_line", params, "alice")
    assert "proposal_id" in proposed
    assert _classification(district, "Exhumation%")["category_code"] is None  # nothing mutated

    pid = proposed["proposal_id"]
    with pytest.raises(NotAuthorized):
        proposals.approve(district, pid, "bob")          # director, not a quantity surveyor
    with pytest.raises(SeparationOfDuties):
        proposals.approve(district, pid, "alice")        # the proposer
    proposals.approve(district, pid, "carol")

    row = _classification(district, "Exhumation%")
    assert (row["category_code"], row["status"], row["method"]) == ("PROV.SUM", "overridden", "human")
    assert row["decided_by"] == "carol" and row["needs_review"] is False

    # The override survives the next classification pass.
    engine.execute(district, "classify_boq_line", {"line_id": str(row["line_id"])},
                   "classifier.bot")
    assert _classification(district, "Exhumation%")["category_code"] == "PROV.SUM"


def test_reclassify_only_accepts_categories_that_exist(district):
    _sync_all(district)
    classify_pending_lines(district, "classifier.bot")
    pipe = _classification(district, "%110 mm%")
    with pytest.raises(ValidationError):
        engine.invoke(district, "reclassify_line",
                      {"classification_id": str(pipe["id"]), "category_code": "MADE.UP",
                       "reason": "not a real category"}, "alice")


# --- stages ----------------------------------------------------------------------

def test_stage_advance_is_gated_and_forward_only(district):
    _sync_all(district)
    params = {"project_ref": "SYN-W-001", "to_stage": "tendered",
              "evidence": "Tender advert DM-2027-014"}
    pid = engine.invoke(district, "advance_project_stage", params, "alice")["proposal_id"]
    with pytest.raises(NotAuthorized):
        proposals.approve(district, pid, "carol")
    proposals.approve(district, pid, "bob")
    assert district.execute("SELECT stage FROM idm_project WHERE project_ref='SYN-W-001'"
                            ).fetchone()["stage"] == "tendered"

    back = engine.invoke(district, "advance_project_stage",
                         {**params, "to_stage": "approved"}, "alice")["proposal_id"]
    with pytest.raises(RevalidationError):
        proposals.approve(district, back, "bob")
    assert district.execute("SELECT stage FROM idm_project WHERE project_ref='SYN-W-001'"
                            ).fetchone()["stage"] == "tendered"


# --- personal data ------------------------------------------------------------------

def test_supplier_contact_is_masked_from_general_role(district):
    district.execute(
        "INSERT INTO idm_supplier (supplier_code, registry, name, contact_name, contact_phone) "
        "VALUES ('MAAA0000001', 'csd', 'Synthetic Civils (Pty) Ltd', 'T. Synthetic', '000 000 0000')")
    as_read = repository.list_objects(district, "app_read", "supplier")
    assert as_read and "contact_name" not in as_read[0] and "contact_phone" not in as_read[0]
    assert as_read[0]["supplier_code"] == "MAAA0000001"
    as_pii = repository.list_objects(district, "app_pii", "supplier")
    assert as_pii[0]["contact_name"] == "T. Synthetic"


# --- publishing the register --------------------------------------------------------

def _digest(conn):
    from packs.infrastructure_demand.functions import current_inputs_digest
    from packs.infrastructure_demand.inputs import read_inputs
    return current_inputs_digest(*read_inputs(conn.cursor(), taxonomy().version))


def _clear_review_queue(conn):
    """Confirm what the rules got right; a QS settles what they could not."""
    for row in conn.execute("SELECT * FROM idm_line_classification WHERE needs_review").fetchall():
        if row["category_code"]:
            engine.execute(conn, "confirm_classification", {"classification_id": str(row["id"])}, "alice")
        else:
            pid = engine.invoke(conn, "reclassify_line", {
                "classification_id": str(row["id"]), "category_code": "PROV.SUM",
                "reason": "Specialist heritage work under permit"}, "alice")["proposal_id"]
            proposals.approve(conn, pid, "carol")


def _propose_publish(conn, note="Quarterly register for the supplier briefing"):
    return engine.invoke(conn, "publish_register",
                         {"inputs_sha256": _digest(conn), "note": note}, "alice")["proposal_id"]


@pytest.fixture
def ready(district):
    _sync_all(district)
    classify_pending_lines(district, "classifier.bot")
    _clear_review_queue(district)
    return district


def test_the_director_publishes_a_frozen_traceable_version(ready):
    pid = _propose_publish(ready)
    assert ready.execute("SELECT count(*) AS n FROM idm_register_version").fetchone()["n"] == 0
    with pytest.raises(NotAuthorized):
        proposals.approve(ready, pid, "carol")           # a QS does not sign the register
    proposals.approve(ready, pid, "bob")

    v = ready.execute("SELECT * FROM idm_register_version").fetchone()
    assert (v["version_number"], v["version_status"], v["published_by"]) == ("1", "published", "bob")
    assert v["taxonomy_version"] == taxonomy().version
    assert len(v["input_hashes"]["boq_files"]) == 2
    # Every figure traces to a BOQ line: the 500 m of 110 mm pipe, quarter by quarter.
    rows = ready.execute(
        "SELECT p.quantity, l.item_no FROM idm_demand_projection p "
        "JOIN idm_boq_line l ON l.id = p.line_id WHERE p.register_version_id = %s "
        "AND p.resource_name ILIKE %s", (v["id"], "%110%")).fetchall()
    assert {r["item_no"] for r in rows} == {"1.1(a)"}
    assert sum(float(r["quantity"]) for r in rows) == pytest.approx(500, rel=1e-6)
    assert ready.execute("SELECT count(*) AS n FROM idm_demand_projection").fetchone()["n"] \
        == v["projection_count"] > 0
    audit = ready.execute("SELECT * FROM audit_log WHERE action_api_name='publish_register'").fetchall()
    assert [(a["actor"], a["target_type"]) for a in audit] == [("bob", "register_version")]


def test_nothing_is_published_while_lines_wait_for_review(district):
    _sync_all(district)
    classify_pending_lines(district, "classifier.bot")          # the graves line is unclassified
    pid = _propose_publish(district)
    with pytest.raises(RevalidationError, match="wait for review"):
        proposals.approve(district, pid, "bob")
    assert district.execute("SELECT count(*) AS n FROM idm_register_version").fetchone()["n"] == 0
    assert district.execute("SELECT status FROM proposal WHERE id=%s", (pid,)).fetchone()["status"] == "pending"


def test_the_director_signs_only_what_was_proposed(ready):
    pid = _propose_publish(ready)
    # Between proposal and signature, someone loads an allocation.
    ready.execute(
        "INSERT INTO idm_funding_allocation (project_id, project_ref, financial_year, funding_source, amount) "
        "SELECT id, project_ref, '2027/28', 'MIG', 1000000 FROM idm_project WHERE project_ref='SYN-W-001'")
    with pytest.raises(RevalidationError, match="changed after this was proposed"):
        proposals.approve(ready, pid, "bob")
    proposals.approve(ready, _propose_publish(ready), "bob")      # proposed again, it signs
    assert ready.execute("SELECT count(*) AS n FROM idm_register_version").fetchone()["n"] == 1


def test_a_published_version_never_moves_and_an_unchanged_register_is_not_republished(ready):
    proposals.approve(ready, _propose_publish(ready), "bob")
    first = ready.execute("SELECT register, register_sha256 FROM idm_register_version").fetchone()

    with pytest.raises(RevalidationError, match="nothing changed since version 1"):
        proposals.approve(ready, _propose_publish(ready), "bob")

    ready.execute(
        "INSERT INTO idm_funding_allocation (project_id, project_ref, financial_year, funding_source, amount) "
        "SELECT id, project_ref, '2027/28', 'MIG', 1000000 FROM idm_project WHERE project_ref='SYN-W-001'")
    proposals.approve(ready, _propose_publish(ready, "Allocation loaded"), "bob")
    versions = ready.execute(
        "SELECT version_number, register, register_sha256 FROM idm_register_version "
        "ORDER BY version_number").fetchall()
    assert [v["version_number"] for v in versions] == ["1", "2"]
    assert versions[0]["register"] == first["register"]          # version 1 is untouched

    def water_2027(reg):
        return next(b for b in reg["budget"]
                    if (b["project_ref"], b["financial_year"]) == ("SYN-W-001", "2027/28"))
    assert water_2027(first["register"])["status"] == "no_allocation"
    assert water_2027(versions[1]["register"])["allocation"] == 1000000
