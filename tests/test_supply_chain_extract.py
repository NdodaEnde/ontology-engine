"""Binding a client extract, and the validation report that comes back.

Discovery deliverable 1, end to end: install the mapping, dry-run a deliberately
imperfect CSV set, and produce the document a systems owner is walked through —
including the one thing it must never omit, which is what their data does NOT
support.
"""

import csv
import pathlib

import pytest

import packs.supply_chain.functions  # noqa: F401
from ontology_engine.capability import LatencyClass, derive
from ontology_engine.errors import UnknownSource
from ontology_engine.generator import apply_plan, build_plan
from ontology_engine.ingest import sync
from ontology_engine.registry import load_alert_classes, load_bindings
from packs.supply_chain import pack
from packs.supply_chain.extract import FEED_ORDER, install
from packs.supply_chain.pack import W1_WORKFLOW
from packs.supply_chain.validation import render, validate

SOURCE = "clinix_pharmacy_extract"


def write_csv(directory: pathlib.Path, feed: str, rows, header):
    path = directory / f"{feed}.csv"
    with path.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=header)
        w.writeheader()
        for r in rows:
            w.writerow(r)
    return path


@pytest.fixture
def extract_dir(tmp_path):
    """A clean extract: two sites, two SKUs, batches, stock and dispensing."""
    write_csv(tmp_path, "sites", [
        {"SiteCode": "MAIN", "SiteName": "Main Pharmacy", "SiteType": "pharmacy",
         "ColdChainCapable": "true", "TransferLeadDays": "2"},
        {"SiteCode": "THEATRE", "SiteName": "Theatre Store", "SiteType": "theatre_store",
         "ColdChainCapable": "true", "TransferLeadDays": "1"},
    ], ["SiteCode", "SiteName", "SiteType", "ColdChainCapable", "TransferLeadDays"])

    write_csv(tmp_path, "skus", [
        {"SKUCode": "CEF1G", "Description": "Ceftriaxone 1g", "Category": "antibiotic",
         "PackSize": "1", "UnitValue": "40", "ShelfLifeDays": "730",
         "ColdChain": "false", "NappiCode": "700123001"},
        {"SKUCode": "PARA500", "Description": "Paracetamol 500mg", "Category": "analgesic",
         "PackSize": "100", "UnitValue": "12", "ShelfLifeDays": "1095",
         "ColdChain": "false", "NappiCode": "700456002"},
    ], ["SKUCode", "Description", "Category", "PackSize", "UnitValue",
        "ShelfLifeDays", "ColdChain", "NappiCode"])

    write_csv(tmp_path, "suppliers", [
        {"SupplierCode": "ACME", "SupplierName": "Acme Pharma",
         "LeadTimeDays": "5", "OTIFRate": "0.94"},
    ], ["SupplierCode", "SupplierName", "LeadTimeDays", "OTIFRate"])

    write_csv(tmp_path, "batches", [
        {"BatchNo": "B001", "SKUCode": "CEF1G", "ExpiryDate": "2026-11-30",
         "RecallStatus": "none"},
        {"BatchNo": "B002", "SKUCode": "PARA500", "ExpiryDate": "2027-04-30",
         "RecallStatus": "none"},
    ], ["BatchNo", "SKUCode", "ExpiryDate", "RecallStatus"])

    write_csv(tmp_path, "stock_on_hand", [
        {"SiteCode": "MAIN", "SKUCode": "CEF1G", "BatchNo": "B001",
         "QuantityOnHand": "50", "Status": "available",
         "AsAtDate": "2026-08-17", "ExtractedAt": "2026-08-17"},
        {"SiteCode": "THEATRE", "SKUCode": "PARA500", "BatchNo": "B002",
         "QuantityOnHand": "20", "Status": "available",
         "AsAtDate": "2026-08-17", "ExtractedAt": "2026-08-17"},
    ], ["SiteCode", "SKUCode", "BatchNo", "QuantityOnHand", "Status",
        "AsAtDate", "ExtractedAt"])

    write_csv(tmp_path, "dispensing", [
        {"SiteCode": "THEATRE", "SKUCode": "CEF1G", "QuantityIssued": "28",
         "IssueDate": "2026-08-10", "ExtractedAt": "2026-08-17"},
        {"SiteCode": "THEATRE", "SKUCode": "CEF1G", "QuantityIssued": "28",
         "IssueDate": "2026-08-03", "ExtractedAt": "2026-08-17"},
    ], ["SiteCode", "SKUCode", "QuantityIssued", "IssueDate", "ExtractedAt"])

    write_csv(tmp_path, "purchase_orders", [
        {"PONumber": "PO-1", "SupplierCode": "ACME", "SKUCode": "CEF1G",
         "SiteCode": "MAIN", "PromisedDate": "2026-09-01", "Quantity": "100",
         "Price": "4000", "Status": "open", "TenderRef": "T-77"},
    ], ["PONumber", "SupplierCode", "SKUCode", "SiteCode", "PromisedDate",
        "Quantity", "Price", "Status", "TenderRef"])
    return tmp_path


@pytest.fixture
def bound(gen, extract_dir):
    pack.load(gen)
    apply_plan(gen, build_plan(gen))
    install(gen, SOURCE, {"directory": str(extract_dir), "pattern": "{feed}.csv"},
            latency=LatencyClass.WEEKLY)
    return gen


# --- the binding itself -----------------------------------------------------

def test_install_declares_every_feed_and_validates_the_mapping_now(bound):
    """A bad mapping should fail while an engineer is installing it, not
    overnight when the first file lands."""
    feeds = {r["feed"] for r in bound.execute(
        "SELECT feed FROM source_mapping").fetchall()}
    assert feeds == set(FEED_ORDER)


def test_installing_against_an_unloaded_pack_says_so(gen, extract_dir):
    with pytest.raises(RuntimeError, match="not in the registry"):
        install(gen, SOURCE, {"directory": str(extract_dir)})


def test_binding_the_extract_is_what_switches_alert_classes_on(bound):
    """The point of declaring facets alongside the field map: nobody has to
    remember to write down twice what the client sent."""
    profile = derive(W1_WORKFLOW, load_alert_classes(bound, W1_WORKFLOW),
                     load_bindings(bound))

    assert "expiry_risk" in profile.enabled
    assert "stock_out_projection" in profile.enabled
    assert profile.mode is LatencyClass.WEEKLY
    # master data is required but slow-changing, so it must not set the tempo
    assert profile.mode_set_by in {"inventory_position", "batch", "demand_signal"}


def test_master_feeds_do_not_pace_the_workflow(bound):
    paces = {r["feed"]: r["paces"] for r in bound.execute(
        "SELECT feed, paces FROM source_mapping").fetchall()}
    assert paces["sites"] is False and paces["skus"] is False
    assert paces["stock_on_hand"] is True and paces["dispensing"] is True


# --- the extract actually loads ---------------------------------------------

def test_the_feeds_load_in_dependency_order(bound):
    for feed in FEED_ORDER:
        result = sync(bound, SOURCE, feed)
        assert result["counts"]["rejected"] == 0, f"{feed} rejected rows"

    position = bound.execute(
        "SELECT ip.quantity, ip.site_id, ip.sku_id, ip.batch_id "
        "  FROM sc_inventory_position ip WHERE ip.site_code = 'MAIN'").fetchone()
    assert float(position["quantity"]) == 50
    # links resolved, not left as orphaned islands
    assert position["site_id"] and position["sku_id"] and position["batch_id"]


def test_a_position_whose_master_is_missing_is_rejected_not_orphaned(bound, extract_dir):
    """Feed order is load-bearing, and the failure must be loud. A stock row
    attached to nothing would quietly disappear from every calculation."""
    write_csv(extract_dir, "stock_on_hand", [
        {"SiteCode": "GHOST", "SKUCode": "CEF1G", "BatchNo": "B001",
         "QuantityOnHand": "10", "Status": "available",
         "AsAtDate": "2026-08-17", "ExtractedAt": "2026-08-17"},
    ], ["SiteCode", "SKUCode", "BatchNo", "QuantityOnHand", "Status",
        "AsAtDate", "ExtractedAt"])
    for feed in ("sites", "skus", "suppliers", "batches"):
        sync(bound, SOURCE, feed)

    result = sync(bound, SOURCE, "stock_on_hand")

    assert result["counts"]["rejected"] == 1
    assert result["counts"]["inserted"] == 0
    reason = bound.execute("SELECT reason FROM ingest_reject").fetchone()["reason"]
    assert "GHOST" in reason or "site" in reason.lower()


# --- the validation report --------------------------------------------------

def test_a_clean_extract_validates_with_nothing_written(bound):
    result = validate(bound, SOURCE)
    report = render(bound, result, W1_WORKFLOW)

    assert "Nothing was rejected." in report
    assert "Nothing was written" in report
    # dry run: the tables are still empty
    assert bound.execute(
        "SELECT count(*) AS c FROM sc_inventory_position").fetchone()["c"] == 0


def test_the_report_lists_rejects_by_reason_with_examples(bound, extract_dir):
    """A count tells a systems owner nothing they can act on. The value of the
    document is that it hands them a fixable list."""
    write_csv(extract_dir, "batches", [
        {"BatchNo": "B001", "SKUCode": "CEF1G", "ExpiryDate": "2026-11-30",
         "RecallStatus": "none"},
        {"BatchNo": "B009", "SKUCode": "NOT_A_SKU", "ExpiryDate": "2026-12-31",
         "RecallStatus": "none"},
        {"BatchNo": "B010", "SKUCode": "ALSO_MISSING", "ExpiryDate": "2027-01-31",
         "RecallStatus": "none"},
    ], ["BatchNo", "SKUCode", "ExpiryDate", "RecallStatus"])

    report = render(bound, validate(bound, SOURCE), W1_WORKFLOW)

    assert "WHAT WAS REJECTED, AND WHY" in report
    assert "batches" in report
    assert "e.g." in report                      # named examples, not just a count


def test_the_report_ends_with_what_the_data_does_not_support(bound):
    """The sentence that decides the gate. A partial binding must never be
    presented as a working one."""
    report = render(bound, validate(bound, SOURCE), W1_WORKFLOW)

    assert "CAPABILITY & LATENCY PROFILE" in report
    assert "[ON ] expiry_risk" in report
    assert "[OFF] late_movement" in report        # no shipment feed was supplied
    assert "to enable:" in report
    assert "generated from the bindings above, not written by hand" in report


def test_a_feed_that_cannot_be_read_is_a_finding_not_a_crash(bound, extract_dir):
    """The client needs the whole picture in one pass, not the first thing that
    went wrong."""
    (extract_dir / "dispensing.csv").unlink()

    report = render(bound, validate(bound, SOURCE), W1_WORKFLOW)

    assert "COULD NOT RUN" in report or "COULD NOT BE READ" in report
    assert "stock_on_hand" in report              # the other feeds still reported


def test_missing_batch_expiry_disables_expiry_risk_in_the_report(gen, extract_dir):
    """The gate criterion, end to end: a client whose batch feed carries no
    expiry date is told BEFORE baseline, by name, that the pilot's headline
    metric cannot run."""
    pack.load(gen)
    apply_plan(gen, build_plan(gen))
    install(gen, SOURCE, {"directory": str(extract_dir), "pattern": "{feed}.csv"},
            column_overrides={"batches": {"BatchNo": "batch_number",
                                          "RecallStatus": "recall_status"}})
    gen.execute("UPDATE source_mapping SET provides = '[\"batch\"]' WHERE feed = 'batches'")

    report = render(gen, validate(gen, SOURCE), W1_WORKFLOW)

    assert "[OFF] expiry_risk" in report
    assert "batch.expiry" in report
