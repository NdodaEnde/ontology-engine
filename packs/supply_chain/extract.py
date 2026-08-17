"""The pharmacy extract: binding a client's export onto the ontology.

The split that matters. The PACK knows that a stock file has a site code, a SKU
code, a batch number, a quantity and an as-at date, and that those identify a
position — that is true at every hospital group. The DEPLOYMENT knows where the
files land and what the client's columns are actually called. So the feed shapes
live here and the column names are supplied per client.

FEED ORDER IS LOAD-BEARING. Positions resolve their links by site code, SKU code
and batch number, and a link that cannot resolve is REJECTED rather than silently
orphaned. Sync the masters first or every stock row lands in the reject ledger
with a correct and unhelpful complaint.

Every mapping declares its capability facets alongside its field map, so that
binding an extract is also what switches alert classes on. That is the whole
point of the pre-flight check: what the client sent decides what the queue can
do, and nobody has to remember to write it down twice.
"""

import json

from psycopg.rows import dict_row

from ontology_engine.capability import LatencyClass

# (feed, object_type, natural_key, default column map, link map, facets)
#
# The default column names are a STARTING POINT — a Sage export and a Syspro
# export disagree about everything — but they are the names in the client-facing
# extract specification, so a client who follows the spec needs no remapping.
FEEDS = (
    ("sites", "site", ["site_code"],
     {"SiteCode": "site_code", "SiteName": "name", "SiteType": "site_type",
      "ColdChainCapable": "cold_chain_capable", "TransferLeadDays": "transfer_lead_days"},
     {}, ["site"]),

    ("skus", "sku", ["sku_code"],
     {"SKUCode": "sku_code", "Description": "name", "Category": "category",
      "PackSize": "pack_size", "UnitValue": "unit_value",
      "ShelfLifeDays": "shelf_life_days", "ColdChain": "cold_chain",
      "NappiCode": "nappi_code"},
     {}, ["sku", "sku.cold_chain_flag"]),

    ("suppliers", "supplier", ["supplier_code"],
     {"SupplierCode": "supplier_code", "SupplierName": "name",
      "LeadTimeDays": "lead_time_days", "OTIFRate": "otif_rate"},
     {}, ["supplier"]),

    # Batch carries the expiry date, and the expiry-risk alert class depends on
    # that facet specifically. A client whose WMS holds batches without expiry
    # binds this feed and still cannot run expiry risk — which the capability
    # profile then says, by name, before baseline rather than after.
    ("batches", "batch", ["batch_number"],
     {"BatchNo": "batch_number", "ExpiryDate": "expiry", "RecallStatus": "recall_status"},
     {"SKUCode": {"link": "sku_batches", "match": "sku_code"}},
     ["batch", "batch.expiry"]),

    ("stock_on_hand", "inventory_position", ["site_code", "sku_code", "batch_number"],
     {"SiteCode": "site_code", "SKUCode": "sku_code", "BatchNo": "batch_number",
      "QuantityOnHand": "quantity", "Status": "status",
      "AsAtDate": "observed_at", "ExtractedAt": "recorded_at"},
     {"SiteCode": {"link": "site_inventory", "match": "site_code"},
      "SKUCode": {"link": "sku_inventory", "match": "sku_code"},
      "BatchNo": {"link": "batch_positions", "match": "batch_number"}},
     ["inventory_position"]),

    ("dispensing", "demand_signal", ["site_code", "sku_code", "occurred_at"],
     {"SiteCode": "site_code", "SKUCode": "sku_code", "QuantityIssued": "quantity",
      "IssueDate": "occurred_at", "ExtractedAt": "recorded_at"},
     {"SiteCode": {"link": "site_demand", "match": "site_code"},
      "SKUCode": {"link": "sku_demand", "match": "sku_code"}},
     ["demand_signal"]),

    ("purchase_orders", "purchase_order", ["po_number"],
     {"PONumber": "po_number", "PromisedDate": "promised_date",
      "Quantity": "quantity", "Price": "price", "Status": "status",
      "TenderRef": "tender_ref"},
     {"SupplierCode": {"link": "supplier_orders", "match": "supplier_code"},
      "SKUCode": {"link": "sku_orders", "match": "sku_code"},
      "SiteCode": {"link": "site_orders", "match": "site_code"}},
     ["purchase_order"]),
)

# Master data is required and slow-changing; a monthly refresh of the item master
# says nothing about how fast an alert can fire. Only the transactional feeds set
# the workflow's tempo — see Binding.paces.
NON_PACING = {"sites", "skus", "suppliers"}

FEED_ORDER = tuple(f[0] for f in FEEDS)


def install(conn, api_name: str, config: dict, *, adapter: str = "flat_file",
            latency: LatencyClass = LatencyClass.WEEKLY,
            column_overrides: dict = None) -> str:
    """Declare a client's pharmacy extract and validate the mapping immediately.

    `column_overrides` is {feed: {source_column: property}} — the escape hatch for
    a client whose export calls things something else. It REPLACES that feed's map
    rather than merging, so a partial override cannot leave half the old column
    names silently in place.

    Validation runs now, not at the first scheduled sync: a bad mapping should
    fail while an engineer is installing it, not overnight when the first file
    lands and every row is rejected.
    """
    overrides = column_overrides or {}
    cur = conn.cursor(row_factory=dict_row)
    cur.execute(
        "INSERT INTO source_system (api_name, adapter, config, description) "
        "VALUES (%s,%s,%s,'Pharmacy stock and dispensing extract') "
        "ON CONFLICT (api_name) DO UPDATE SET adapter=EXCLUDED.adapter, "
        "config=EXCLUDED.config RETURNING id",
        (api_name, adapter, json.dumps(config)))
    source_id = cur.fetchone()["id"]

    for feed, object_type, natural_key, field_map, link_map, provides in FEEDS:
        ot = cur.execute("SELECT id FROM object_type WHERE api_name = %s",
                         (object_type,)).fetchone()
        if ot is None:
            raise RuntimeError(
                f"object type {object_type!r} is not in the registry — load the "
                "pack before installing an extract against it")
        cur.execute(
            """INSERT INTO source_mapping
                   (source_system_id, object_type_id, feed, natural_key, field_map,
                    link_map, update_mode, latency_class, provides, paces)
               VALUES (%s,%s,%s,%s,%s,%s,'replace',%s,%s,%s)
               ON CONFLICT (source_system_id, feed) DO UPDATE SET
                   natural_key   = EXCLUDED.natural_key,
                   field_map     = EXCLUDED.field_map,
                   link_map      = EXCLUDED.link_map,
                   update_mode   = EXCLUDED.update_mode,
                   latency_class = EXCLUDED.latency_class,
                   provides      = EXCLUDED.provides,
                   paces         = EXCLUDED.paces""",
            (source_id, ot["id"], feed, json.dumps(natural_key),
             json.dumps(overrides.get(feed, field_map)), json.dumps(link_map),
             latency.label, json.dumps(provides), feed not in NON_PACING))

    # update_mode is 'replace' throughout because a pharmacy extract is a FULL
    # STATEMENT of current stock. A batch that has left the shelf disappears from
    # the file, and merge semantics would keep asserting stock the client no
    # longer has — which is exactly the failure that makes a detector call an
    # expiry rescuable when the receiving site is actually empty.

    from ontology_engine.ingest import load_mapping, load_source
    source = load_source(conn, api_name)
    for feed in FEED_ORDER:
        load_mapping(conn, source, feed)
    return source_id
