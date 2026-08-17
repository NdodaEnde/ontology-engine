"""Capability declarations loaded FROM THE REGISTRY, not constructed in Python.

The derivation itself is covered DB-free in test_capability_profile.py. This
module proves the other half: that the same profile falls out of registry rows,
so a client instance's capability report is generated from what was actually
bound rather than from what someone typed into a document.
"""

import json

import pytest

from ontology_engine.capability import LatencyClass, SourceTier, derive, require_mode
from ontology_engine.errors import CapabilityRefused
from ontology_engine.registry import load_alert_classes, load_bindings

WORKFLOW = "w1_control_tower"


@pytest.fixture
def registry(gen):
    """A clean registry plus the alert-class declarations. `gen` already clears
    object_type/property/link_type before and after, so this only has to add and
    remove what it owns."""
    conn = gen
    conn.execute("DELETE FROM alert_class WHERE workflow = %s", (WORKFLOW,))

    for name, requires, requires_any in (
        ("expiry_risk", ["inventory_position", "batch.expiry"], []),
        ("stock_out_projection", ["inventory_position"], [["demand_signal", "forecast"]]),
        ("supplier_otif", ["purchase_order"], []),
    ):
        conn.execute(
            "INSERT INTO alert_class (api_name, pack_id, workflow, requires, requires_any) "
            "VALUES (%s, 'supply_chain', %s, %s, %s)",
            (name, WORKFLOW, json.dumps(requires), json.dumps(requires_any)),
        )
    yield conn
    conn.execute("DELETE FROM alert_class WHERE workflow = %s", (WORKFLOW,))


def declare(conn, api_name, tier, *, provides=None, latency=None, paces=True):
    """Declare an object type and, when a latency is given, bind a feed to it."""
    conn.execute(
        "INSERT INTO object_type (api_name, backing_table, source_tier) VALUES (%s,%s,%s)",
        (api_name, api_name, int(tier)),
    )
    if provides is None and latency is None:
        return
    conn.execute(
        "INSERT INTO source_system (api_name, adapter) VALUES (%s,'flat_file') "
        "ON CONFLICT (api_name) DO NOTHING", ("pharmacy_extract",),
    )
    conn.execute(
        "INSERT INTO source_mapping (source_system_id, object_type_id, feed, "
        "  natural_key, field_map, latency_class, provides, paces) "
        "SELECT s.id, o.id, %s, '[]'::jsonb, '{}'::jsonb, %s, %s, %s "
        "  FROM source_system s, object_type o "
        " WHERE s.api_name = 'pharmacy_extract' AND o.api_name = %s",
        (api_name, latency, json.dumps(provides or [api_name]), paces, api_name),
    )


def test_profile_derives_from_registry_rows(registry):
    conn = registry
    declare(conn, "alert", SourceTier.PACK_NATIVE)
    declare(conn, "forecast", SourceTier.PACK_NATIVE)
    declare(conn, "inventory_position", SourceTier.REQUIRED_EXTERNAL,
            provides=["inventory_position"], latency="weekly")
    declare(conn, "batch", SourceTier.DEGRADABLE,
            provides=["batch", "batch.expiry"], latency="weekly")
    declare(conn, "purchase_order", SourceTier.DEGRADABLE)      # declared, never bound

    p = derive(WORKFLOW, load_alert_classes(conn, WORKFLOW), load_bindings(conn))

    assert "expiry_risk" in p.enabled
    assert "stock_out_projection" in p.enabled          # forecast is pack-native
    assert "supplier_otif" in p.disabled                # declared but unbound
    assert p.mode is LatencyClass.WEEKLY
    assert p.mode_set_by == "inventory_position"


def test_unbound_declaration_is_reported_as_bindable_not_missing(registry):
    """A declared-but-unbound object type must produce 'bind it', not 'extend the
    extract' — the registry knows the feed exists, so the remedy should say so."""
    conn = registry
    declare(conn, "inventory_position", SourceTier.REQUIRED_EXTERNAL,
            provides=["inventory_position"], latency="weekly")
    declare(conn, "purchase_order", SourceTier.DEGRADABLE)

    p = derive(WORKFLOW, load_alert_classes(conn, WORKFLOW), load_bindings(conn))
    status = next(c for c in p.classes if c.name == "supplier_otif")

    assert not status.enabled
    assert "bind purchase_order" in status.remedy


def test_missing_expiry_facet_disables_expiry_risk_from_the_registry(registry):
    """The gate criterion, driven by data: a batch feed bound WITHOUT expiry must
    refuse the expiry-risk class and name the facet."""
    conn = registry
    declare(conn, "inventory_position", SourceTier.REQUIRED_EXTERNAL,
            provides=["inventory_position"], latency="weekly")
    declare(conn, "batch", SourceTier.DEGRADABLE, provides=["batch"], latency="weekly")

    p = derive(WORKFLOW, load_alert_classes(conn, WORKFLOW), load_bindings(conn))
    status = next(c for c in p.classes if c.name == "expiry_risk")

    assert not status.enabled
    assert "batch.expiry" in status.missing


def test_worst_latency_wins_when_two_feeds_supply_one_object_type(registry):
    """Folding rule: adding a second mapping must never make an instance look
    better than it is. A weekly feed beside a monthly one is still monthly."""
    conn = registry
    declare(conn, "inventory_position", SourceTier.REQUIRED_EXTERNAL,
            provides=["inventory_position"], latency="weekly")
    conn.execute(
        "INSERT INTO source_mapping (source_system_id, object_type_id, feed, "
        "  natural_key, field_map, latency_class, provides, paces) "
        "SELECT s.id, o.id, 'second_feed', '[]'::jsonb, '{}'::jsonb, 'monthly', "
        "  '[\"inventory_position\"]'::jsonb, true "
        "  FROM source_system s, object_type o "
        " WHERE s.api_name = 'pharmacy_extract' AND o.api_name = 'inventory_position'"
    )

    bindings = load_bindings(conn)
    inv = next(b for b in bindings if b.object_type == "inventory_position")
    assert inv.latency is LatencyClass.MONTHLY


def test_non_pacing_reference_feed_does_not_downgrade_the_mode(registry):
    """The correction the derivation build surfaced, now driven from registry
    rows: master data is required and slow, and must not set the tempo."""
    conn = registry
    declare(conn, "forecast", SourceTier.PACK_NATIVE)   # enables stock_out_projection
    declare(conn, "inventory_position", SourceTier.REQUIRED_EXTERNAL,
            provides=["inventory_position"], latency="weekly")
    # A second Tier-1 source of the same facet, slower but non-pacing.
    declare(conn, "sku", SourceTier.REQUIRED_EXTERNAL,
            provides=["inventory_position"], latency="monthly", paces=False)

    p = derive(WORKFLOW, load_alert_classes(conn, WORKFLOW), load_bindings(conn))

    assert p.mode is LatencyClass.WEEKLY
    assert p.mode_set_by == "inventory_position"


def test_registry_driven_profile_refuses_an_unsupportable_mode(registry):
    conn = registry
    declare(conn, "forecast", SourceTier.PACK_NATIVE)   # enables stock_out_projection
    declare(conn, "inventory_position", SourceTier.REQUIRED_EXTERNAL,
            provides=["inventory_position"], latency="monthly")

    p = derive(WORKFLOW, load_alert_classes(conn, WORKFLOW), load_bindings(conn))

    with pytest.raises(CapabilityRefused, match="inventory_position"):
        require_mode(p, LatencyClass.REALTIME)


def test_source_tier_defaults_to_required(registry):
    """An object type declared without a tier is treated as required-external,
    not silently optional — the strict end is the safe default."""
    conn = registry
    conn.execute("INSERT INTO object_type (api_name, backing_table) VALUES ('widget','widget')")
    b = next(b for b in load_bindings(conn) if b.object_type == "widget")
    assert b.tier is SourceTier.REQUIRED_EXTERNAL
    assert not b.bound


def test_nothing_enabled_is_refused_with_its_own_reason(registry):
    """A workflow with every class disabled must not be reported as 'no binding
    paces it' — a binding IS present, nothing enabled reads from it. Two failures
    that used to share one misleading message."""
    conn = registry
    declare(conn, "inventory_position", SourceTier.REQUIRED_EXTERNAL,
            provides=["inventory_position"], latency="weekly")

    p = derive(WORKFLOW, load_alert_classes(conn, WORKFLOW), load_bindings(conn))

    assert p.enabled == ()
    with pytest.raises(CapabilityRefused, match="no alert class is enabled"):
        require_mode(p, LatencyClass.WEEKLY)
