"""Integration: accredited-lab CSV exports flow through core ingest into the
water-ops ontology, and the command-centre read path sees the result.

The spine this proves:
  install_lab_source (pack declares column meanings, deployment declares the
  path) -> sync lands samples then results with provenance, converging on
  re-run -> evaluate_pending_results judges each row through the audited action
  engine -> the read API traverses works -> units -> samples -> results and
  filters on the exceedance flag the dashboard is built on.
"""

import packs.water_ops.functions  # noqa: F401 — registers the pack's domain functions
from ontology_engine.generator import apply_plan, build_plan
from ontology_engine.ingest import sync
from ontology_engine.runtime import repository
from packs.water_ops import pack
from packs.water_ops.functions import evaluate_pending_results

HEADER = "SampleNo,SamplePoint,DateSampled,Lab,Determinand,Result,Unit"
ROWS = [
    # S-1001: clean final-effluent sample, two determinands, both within limits
    "S-1001,FE-01,2026-08-03T08:30:00,Talbot Labs,Chemical Oxygen Demand,40,mg/L",
    "S-1001,FE-01,2026-08-03T08:30:00,Talbot Labs,pH,7.4,pH units",
    # S-1002: COD over the general limit of 75 — the pilot's red flag
    "S-1002,FE-01,2026-08-04T08:30:00,Talbot Labs,Chemical Oxygen Demand,120,mg/L",
    # a determinand the resolver corpus does not know yet
    "S-1002,FE-01,2026-08-04T08:30:00,Talbot Labs,Colour (Pt-Co),15,mg/L",
    # a sample point that is not a process unit — optional link stays NULL
    "S-1003,RIV-01,2026-08-04T09:00:00,Talbot Labs,pH,7.9,pH units",
]


def _setup(gen, tmp_path, sync_feeds=("samples", "results")):
    pack.load(gen)
    apply_plan(gen, build_plan(gen))
    works_id = gen.execute(
        "INSERT INTO treatment_works (works_code, name) "
        "VALUES ('WCW01', 'Pilot Works') RETURNING id").fetchone()["id"]
    gen.execute(
        "INSERT INTO process_unit (works_id, unit_code, unit_type) "
        "VALUES (%s, 'FE-01', 'final_effluent')", (works_id,))
    path = tmp_path / "lab_export.csv"
    path.write_text("\n".join([HEADER, *ROWS]) + "\n")
    pack.install_lab_source(gen, "lab", {"path": str(path)})
    reports = {feed: sync(gen, "lab", feed) for feed in sync_feeds}
    return works_id, reports


def test_lab_export_syncs_links_and_converges(gen, tmp_path):
    _, reports = _setup(gen, tmp_path)
    # 5 rows describe 3 samples (S-1001 and S-1002 repeat) and 5 results
    assert reports["samples"]["counts"]["read"] == 5
    assert reports["samples"]["counts"]["inserted"] == 3
    assert reports["results"]["counts"]["inserted"] == 5

    # every result resolved its sample link; no orphans
    assert gen.execute(
        "SELECT count(*) AS n FROM lab_result WHERE sample_id IS NULL"
    ).fetchone()["n"] == 0
    # FE-01 samples linked to the process unit; the river point stayed unlinked
    linked = {r["sample_number"]: r["unit_id"] for r in
              gen.execute("SELECT sample_number, unit_id FROM lab_sample").fetchall()}
    assert linked["S-1001"] is not None and linked["S-1003"] is None

    # the headline ingest invariant: re-running converges, it does not duplicate
    again = sync(gen, "lab", "results")
    assert again["counts"]["inserted"] == 0
    assert gen.execute("SELECT count(*) AS n FROM lab_result").fetchone()["n"] == 5


def test_results_before_samples_reject_rather_than_orphan(gen, tmp_path):
    _, reports = _setup(gen, tmp_path, sync_feeds=("results",))
    # no samples have landed, so every result's required link fails to resolve
    assert reports["results"]["counts"]["rejected"] == 5
    assert gen.execute("SELECT count(*) AS n FROM lab_result").fetchone()["n"] == 0


def test_evaluate_pending_flags_exceedances_and_reports_unknowns(gen, tmp_path):
    _setup(gen, tmp_path)
    report = evaluate_pending_results(gen, "compliance.bot")
    assert report["pending"] == 5 and report["evaluated"] == 4
    assert len(report["failures"]) == 1 and "Colour" in report["failures"][0]["reason"]

    rows = {(r["sample_number"], r["determinand_code"]): r for r in
            gen.execute("SELECT * FROM lab_result").fetchall()}
    assert rows[("S-1001", "COD")]["exceedance"] is False
    assert rows[("S-1002", "COD")]["exceedance"] is True     # 120 > 75
    # each evaluation went through the gate — one audit row per judged result
    assert gen.execute(
        "SELECT count(*) AS n FROM audit_log WHERE actor='compliance.bot'"
    ).fetchone()["n"] == 4


def test_command_centre_reads_works_to_exceedance(gen, tmp_path):
    works_id, _ = _setup(gen, tmp_path)
    evaluate_pending_results(gen, "compliance.bot")

    # works -> units -> samples -> results, all through the role-scoped read API
    units = repository.traverse_link(gen, "app_read", "treatment_works",
                                     works_id, "works_units")
    assert [u["unit_code"] for u in units] == ["FE-01"]
    samples = repository.traverse_link(gen, "app_read", "process_unit",
                                       units[0]["id"], "unit_lab_samples")
    assert {s["sample_number"] for s in samples} == {"S-1001", "S-1002"}

    # the dashboard's red-flag query: every exceedance, network-wide
    flagged = repository.list_objects(gen, "app_read", "lab_result",
                                      filters={"exceedance": "true"})
    assert len(flagged) == 1
    assert flagged[0]["sample_number"] == "S-1002" and flagged[0]["determinand_code"] == "COD"
