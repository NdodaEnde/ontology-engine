"""Infrastructure-demand register: how classified lines become demand by
quarter, stage and municipality, and how BOQ cost meets the allocation.

No database: the rows here are shaped like the console's query results.
"""

from datetime import date
from decimal import Decimal

import pytest

from packs.infrastructure_demand.mechanism.register import (
    build_register,
    digest,
    inputs_digest,
)
from packs.infrastructure_demand.mechanism.taxonomy import load_taxonomy

pytestmark = pytest.mark.nodb


@pytest.fixture(scope="session", autouse=True)
def schema():
    yield


@pytest.fixture(autouse=True)
def clean():
    yield


@pytest.fixture(scope="module")
def tax():
    return load_taxonomy()


def project(ref, stage, start="2027-07-01", end="2028-06-30", lm="Synthetic LM"):
    return {"project_ref": ref, "name": f"Project {ref}", "stage": stage,
            "start_date": date.fromisoformat(start) if start else None,
            "end_date": date.fromisoformat(end) if end else None, "municipality_name": lm}


def pipe(ref, metres, amount, row=1, **classification):
    c = {"category_code": "PL.PIPE", "category_name": "Pipes", "unit": "m", "quantity": metres,
         "attributes": {"diameter_mm": 110, "pipe_material": "uPVC"}, "confidence": 0.9,
         "method": "description", "status": "auto", "needs_review": False}
    c.update(classification)
    return {"project_ref": ref, "file_name": "boq.xlsx", "file_sha256": "x", "sheet": "Bill 1",
            "row_number": row, "description": "uPVC pipe 110 mm diameter", "unit_raw": "m",
            "line_quantity": metres, "rate": amount / metres, "amount": amount, **c}


def _pipe_resource(reg):
    return next(r for r in reg["resources"] if r["type"] == "material" and "110" in r["resource"])


def test_stages_are_kept_apart_and_each_stage_phases_its_whole_quantity(tax):
    reg = build_register([project("A", "awarded"), project("B", "planned")],
                         [pipe("A", 1000, 200_000), pipe("B", 400, 80_000)], [], tax)
    r = _pipe_resource(reg)
    assert set(r["by_stage"]) == {"awarded", "planned"}
    assert r["stage_totals"]["awarded"] == pytest.approx(1000, rel=1e-6)
    assert r["stage_totals"]["planned"] == pytest.approx(400, rel=1e-6)
    # one FY of four quarters, municipal Q1 = Jul-Sep
    assert reg["quarters"] == ["2027/28 Q1", "2027/28 Q2", "2027/28 Q3", "2027/28 Q4"]
    assert reg["summary"]["boq_value_by_stage"] == {"planned": 80_000, "awarded": 200_000}


def test_a_project_without_dates_is_counted_but_not_phased(tax):
    reg = build_register([project("A", "approved", start=None)], [pipe("A", 100, 10_000)], [], tax)
    assert reg["summary"]["lines"] == 1 and reg["resources"] == []
    assert any("A: no start and end date" in w for w in reg["warnings"])


def test_a_project_without_a_boq_is_named_not_hidden(tax):
    reg = build_register([project("A", "approved"), project("B", "planned")],
                         [pipe("A", 100, 10_000)],
                         [{"project_ref": "B", "financial_year": "2028/29", "amount": 40e6}], tax)
    assert any(w.startswith("B: no BOQ lines") for w in reg["warnings"])
    b = next(x for x in reg["budget"] if x["project_ref"] == "B")
    assert b["status"] == "no_boq" and b["boq_cost_incl_vat"] is None


@pytest.mark.parametrize("allocation,status", [(500_000, "short"), (1_150_000, "aligned"), (3e6, "spare")])
def test_budget_check_compares_phased_cost_incl_vat_with_the_allocation(tax, allocation, status):
    reg = build_register([project("A", "approved")], [pipe("A", 5000, 1_000_000)],
                         [{"project_ref": "A", "financial_year": "2027/28", "amount": allocation}], tax)
    (b,) = reg["budget"]
    assert b["status"] == status
    assert b["boq_cost_incl_vat"] == pytest.approx(1_150_000, rel=1e-6)


def test_unreviewed_and_unclassified_lines_count_as_waiting(tax):
    lines = [pipe("A", 100, 10_000, row=1),
             pipe("A", 50, 5_000, row=2, needs_review=True),
             pipe("A", 10, 1_000, row=3, category_code=None, status=None, needs_review=None)]
    reg = build_register([project("A", "approved")], lines, [], tax)
    assert reg["summary"]["review"] == 2
    assert reg["summary"]["classified_share"] == pytest.approx(2 / 3, abs=1e-4)
    assert reg["spend"]["unclassified"]["approved"] == 1_000


def test_projections_trace_every_quarter_back_to_its_line(tax):
    reg = build_register([project("A", "awarded")], [{**pipe("A", 1000, 200_000), "line_id": "L1"}],
                         [], tax, with_projections=True)
    pipe_rows = [x for x in reg["projections"] if "110" in x["resource_name"]]
    assert {x["line_id"] for x in pipe_rows} == {"L1"}
    assert sum(x["quantity"] for x in pipe_rows) == pytest.approx(1000, rel=1e-6)
    assert "projections" not in build_register([project("A", "awarded")], [pipe("A", 1, 1)], [], tax)


def test_the_inputs_digest_moves_with_what_the_register_says_and_nothing_else(tax):
    projects, lines = [project("A", "approved")], [pipe("A", 100, 10_000)]
    base = inputs_digest(projects, lines, [], "0.2", "sha")
    # the database hands back Decimals: 100.0 and 100.00 are the same input
    same = [{**lines[0], "line_quantity": Decimal("100.00"), "line_id": "any id"}]
    assert inputs_digest(projects, same, [], "0.2", "sha") == base
    assert inputs_digest(projects, [{**lines[0], "category_code": "PL.FITTING"}], [], "0.2", "sha") != base
    assert inputs_digest([project("A", "tendered")], lines, [], "0.2", "sha") != base
    assert inputs_digest(projects, lines, [], "0.2", "another taxonomy file") != base
    assert digest({"b": 1, "a": 2}) == digest({"a": 2, "b": 1})
