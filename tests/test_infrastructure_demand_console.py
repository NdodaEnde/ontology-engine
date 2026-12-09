"""The district demand page: served like the console (it holds no data),
listed under Tools, reading as the caller, and writing only through the
governed actions."""

import pathlib
import re

import pytest
from fastapi.testclient import TestClient

import packs.infrastructure_demand.functions  # noqa: F401  registers the actions and /demand
from ontology_engine.generator import apply_plan, build_plan
from ontology_engine.ingest import sync
from ontology_engine.runtime import pack_api
from ontology_engine.runtime.app import app
from packs.infrastructure_demand import pack
from packs.infrastructure_demand.functions import classify_pending_lines
from tests import infrastructure_demand_boqs as intake

pack_api.include_pack_routers(app)
client = TestClient(app)
PAGE = (pathlib.Path(__file__).parents[1] / "packs" / "infrastructure_demand"
        / "demand_page.html").read_text()


@pytest.fixture
def district(gen, tmp_path):
    pack.load(gen)
    apply_plan(gen, build_plan(gen))
    intake.configure_access(gen)
    pack.install_boq_source(gen, "district_boqs", intake.write_intake(tmp_path))
    for feed in ("projects", "documents", "lines"):
        sync(gen, "district_boqs", feed)
    classify_pending_lines(gen, "classifier.bot")
    gen.execute(
        "INSERT INTO idm_funding_allocation (project_id, project_ref, financial_year, funding_source, amount) "
        "SELECT id, project_ref, '2027/28', 'MIG', 50000 FROM idm_project WHERE project_ref='SYN-W-001'")
    return gen


def test_the_page_is_served_without_data_and_listed_under_tools(bearer):
    r = client.get("/demand/")
    assert r.status_code == 200 and "District demand" in r.text
    pages = client.get("/console/pages", headers=bearer("alice")).json()["data"]
    assert any(p["path"] == "/demand/" for p in pages)


def test_the_register_needs_a_session():
    assert client.get("/demand/register").status_code == 401


def test_the_register_is_built_from_current_classifications(district, bearer):
    reg = client.get("/demand/register", headers=bearer("alice")).json()["data"]
    assert reg["summary"]["lines"] == 7 and reg["summary"]["projects_with_boq"] == 2
    pipe = next(r for r in reg["resources"] if "110" in r["resource"])
    # SYN-W-001 is approved; its pipe is not mixed into another stage
    assert list(pipe["by_stage"]) == ["approved"]
    assert pipe["stage_totals"]["approved"] == pytest.approx(500, rel=1e-6)
    short = next(b for b in reg["budget"] if b["project_ref"] == "SYN-W-001")
    assert short["status"] == "short" and short["allocation"] == 50000


def test_review_queue_and_the_governed_actions(district, bearer):
    alice, carol = bearer("alice"), bearer("carol")
    queue = client.get("/demand/review", headers=alice).json()["data"]
    graves = next(r for r in queue if r["description"].startswith("Exhumation"))
    assert graves["category_code"] is None and graves["source"]["sheet"] == "Bill 1"

    # The page reclassifies through /actions: gated, so alice only proposes.
    proposed = client.post("/actions/reclassify_line", headers=alice, json={
        "classification_id": graves["classification_id"], "category_code": "PROV.SUM",
        "reason": "Specialist heritage work under permit"}).json()["data"]
    assert "proposal_id" in proposed
    pending = client.get("/proposals?status=pending&action=reclassify_line", headers=carol).json()["data"]
    assert pending[0]["proposed_params"]["classification_id"] == graves["classification_id"]
    assert client.post(f"/proposals/{proposed['proposal_id']}/approve", headers=carol).status_code == 200

    after = client.get("/demand/review", headers=alice).json()["data"]
    assert graves["classification_id"] not in {r["classification_id"] for r in after}


def test_the_page_writes_only_through_governed_paths_and_never_html_from_data():
    script = re.search(r"<script>(.*)</script>", PAGE, re.S).group(1)
    assert "innerHTML" not in script and "insertAdjacentHTML" not in script
    posts = set(re.findall(r"api\(['`](/[a-z_/]+)", script))
    assert posts <= {"/demand/register", "/demand/review", "/demand/categories", "/auth/me",
                     "/actions/reclassify_line", "/actions/confirm_classification", "/proposals"}
    assert "/proposals/${p.id}/approve" in script and "/proposals/${p.id}/reject" in script
