"""Supply chain vertical pack — inventory and replenishment, pure declaration
plus domain analytics.

Named for the domain, not the buyer. The first binding is hospital pharmacy and
theatre stock, but nothing here is pharmacy-specific: SKU, Site, Inventory
Position, Supplier, Purchase Order, Batch, Alert and Task are general
inventory/replenishment objects. NAPPI resolution, GDP batch/recall semantics and
POPIA posture stay in the healthcare pack, which a client instance binds
alongside this one. Energy Window and Disruption Event come from packs/common.

See docs/Supply Chain/SupplyChain_Pack_Spec_v0.2.md.
"""
