"""Supply chain capability declarations — pure declaration, no mechanism.

Which objects sit at which source tier, which facets each source is expected to
carry, and what each alert class needs. The engine does the deriving; this file
only says what is true of this domain. See
docs/Supply Chain/SupplyChain_Pack_Spec_v0.2.md §3.

Facets are finer than object types on purpose. "Batch is bound" is not the
question an expiry-risk alert asks — it asks whether the batch feed carries
expiry dates, and a client whose WMS holds batches without expiry must be told
exactly that.
"""

from ontology_engine.capability import AlertClass, Binding, LatencyClass, SourceTier

# --- alert classes and what each one actually needs -------------------------

ALERT_CLASSES = (
    AlertClass(
        name="expiry_risk",
        requires=("inventory_position", "batch.expiry"),
    ),
    AlertClass(
        name="stock_out_projection",
        requires=("inventory_position",),
        # Either a real demand signal or a forecast will do — the projection just
        # needs a burn rate from somewhere.
        requires_any=(("demand_signal", "forecast"),),
    ),
    AlertClass(
        name="supplier_otif",
        requires=("purchase_order", "supplier.receipt_history"),
    ),
    AlertClass(
        name="late_movement",
        requires=("shipment.dispatch_timestamp",),
    ),
    AlertClass(
        name="energy_gated_cold_chain",
        requires=("inventory_position", "sku.cold_chain_flag", "energy_window"),
    ),
)


# --- tiers, per the pack spec ----------------------------------------------
# Tier 0 objects carry no binding: the pack is their system of record, so they
# are declared bound=False and are still available.

PACK_NATIVE = (
    Binding("alert", SourceTier.PACK_NATIVE, frozenset({"alert"})),
    Binding("task", SourceTier.PACK_NATIVE, frozenset({"task"})),
    Binding("forecast", SourceTier.PACK_NATIVE, frozenset({"forecast"})),
)


def bindings(*, inventory: LatencyClass = None, batch_expiry: bool = False,
             demand: LatencyClass = None, purchase_orders: LatencyClass = None,
             supplier_history: bool = False, shipment_timestamps: bool = False,
             energy_window: bool = False, cold_chain_flag: bool = True):
    """Build a client instance's binding set.

    Written as a constructor rather than a table because bindings are per-client
    facts discovered at Discovery, not pack declarations — the pack declares the
    shape, the instance fills it in from what the extract actually contained.
    """
    return PACK_NATIVE + (
        Binding("inventory_position", SourceTier.REQUIRED_EXTERNAL,
                frozenset({"inventory_position"}),
                bound=inventory is not None, latency=inventory,
                note="stock-on-hand per batch, running snapshot"),
        # Master data: required, but slow-changing by nature. A monthly item-master
        # refresh says nothing about how quickly an alert can fire, so it must not
        # pace the workflow.
        Binding("sku", SourceTier.REQUIRED_EXTERNAL,
                frozenset({"sku", "sku.cold_chain_flag"} if cold_chain_flag else {"sku"}),
                bound=True, latency=LatencyClass.MONTHLY, paces=False,
                note="item master"),
        # Batch is Tier 2 in the pack and Tier 1 for any instance that commits to
        # an expiry metric — see spec §3.1. Declared at its pack tier; the alert
        # class dependency is what makes it binding in practice.
        Binding("batch", SourceTier.DEGRADABLE,
                frozenset({"batch", "batch.expiry"} if batch_expiry else {"batch"}),
                bound=True, latency=inventory,
                note="batch numbers with expiry dates"),
        Binding("demand_signal", SourceTier.DEGRADABLE,
                frozenset({"demand_signal"}),
                bound=demand is not None, latency=demand,
                note="issues / dispensing, aggregated site-day"),
        Binding("purchase_order", SourceTier.DEGRADABLE,
                frozenset({"purchase_order"}),
                bound=purchase_orders is not None, latency=purchase_orders,
                note="open and closed POs"),
        Binding("supplier", SourceTier.DEGRADABLE,
                frozenset({"supplier", "supplier.receipt_history"} if supplier_history
                          else {"supplier"}),
                bound=True, latency=purchase_orders,
                note="receipt history for OTIF"),
        Binding("shipment", SourceTier.DEGRADABLE,
                frozenset({"shipment", "shipment.dispatch_timestamp"}
                          if shipment_timestamps else {"shipment"}),
                bound=shipment_timestamps, latency=inventory,
                note="dispatch and receipt timestamps"),
        # From packs/common. Optional enrichment: its absence narrows context and
        # nothing more, so it must never pace the workflow.
        Binding("energy_window", SourceTier.OPTIONAL_ENRICHMENT,
                frozenset({"energy_window"}),
                bound=energy_window, latency=LatencyClass.DAILY,
                note="utility schedule or site generator telemetry"),
    )
