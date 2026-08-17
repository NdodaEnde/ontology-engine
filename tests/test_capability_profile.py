"""Capability and latency derivation.

The three scenarios the spec names — full, no-batch-expiry, monthly-inventory —
plus the property that matters commercially: a class that cannot run is REFUSED
and named, never silently absent.

No database: derivation is pure mechanism over declarations.
"""

import pytest

from ontology_engine.capability import (
    AlertClass,
    Binding,
    LatencyClass,
    Profile,
    SourceTier,
    derive,
    render,
    require_mode,
)
from ontology_engine.errors import CapabilityRefused
from packs.supply_chain.capability import ALERT_CLASSES, bindings

pytestmark = pytest.mark.nodb


@pytest.fixture(scope="session", autouse=True)
def schema():
    yield


@pytest.fixture(autouse=True)
def clean():
    yield


def profile_for(**kw) -> Profile:
    return derive("W1 network control tower", ALERT_CLASSES, bindings(**kw))


# --- the three scenarios ----------------------------------------------------

def test_full_binding_enables_the_commercial_classes_at_weekly():
    p = profile_for(inventory=LatencyClass.WEEKLY, batch_expiry=True,
                    demand=LatencyClass.WEEKLY, purchase_orders=LatencyClass.WEEKLY,
                    supplier_history=True)

    assert "expiry_risk" in p.enabled
    assert "stock_out_projection" in p.enabled
    assert "supplier_otif" in p.enabled
    assert p.mode is LatencyClass.WEEKLY
    assert p.mode_set_by == "inventory_position"


def test_no_batch_expiry_refuses_expiry_risk_and_names_the_reason():
    """The scenario the spec calls out. Expiry-risk must fail SPECIFICALLY on the
    missing expiry facet — 'batch is bound' is not an answer, and a silently
    absent class would take the pilot's headline metric with it."""
    p = profile_for(inventory=LatencyClass.WEEKLY, batch_expiry=False,
                    demand=LatencyClass.WEEKLY)

    status = next(c for c in p.classes if c.name == "expiry_risk")
    assert not status.enabled
    assert "batch.expiry" in status.missing
    assert "expiry_risk" in p.disabled
    # and the rest of the queue is unaffected
    assert "stock_out_projection" in p.enabled


def test_monthly_inventory_downgrades_the_whole_workflow():
    """W1's mode is the WORST latency among Tier-1 dependencies. A monthly
    inventory extract makes this a retrospective exception report, whatever else
    is bound weekly."""
    p = profile_for(inventory=LatencyClass.MONTHLY, batch_expiry=True,
                    demand=LatencyClass.WEEKLY)

    assert p.mode is LatencyClass.MONTHLY
    assert p.mode_set_by == "inventory_position"


# --- refusal is the feature -------------------------------------------------

def test_realtime_mode_is_refused_against_a_monthly_binding():
    p = profile_for(inventory=LatencyClass.MONTHLY, batch_expiry=True,
                    demand=LatencyClass.MONTHLY)

    with pytest.raises(CapabilityRefused) as e:
        require_mode(p, LatencyClass.REALTIME)

    msg = str(e.value)
    assert "inventory_position" in msg      # names the deciding binding
    assert "monthly" in msg
    assert "not a control tower" in msg     # states what they actually get


def test_a_supportable_mode_is_permitted():
    p = profile_for(inventory=LatencyClass.WEEKLY, batch_expiry=True,
                    demand=LatencyClass.WEEKLY)
    require_mode(p, LatencyClass.WEEKLY)     # exactly supportable
    require_mode(p, LatencyClass.MONTHLY)    # asking for less is always fine


def test_unbound_required_input_refuses_outright():
    """With inventory unbound, every class that reads stock is off. The refusal
    must say THAT — 'nothing is enabled' — rather than blame pacing: a binding is
    present, nothing switched on reads from it. Two distinct failures, two
    messages."""
    p = profile_for(inventory=None, batch_expiry=True)
    assert p.mode is None
    assert p.enabled == ()
    with pytest.raises(CapabilityRefused, match="no alert class is enabled"):
        require_mode(p, LatencyClass.MONTHLY)


# --- mode derivation edges --------------------------------------------------

def test_optional_enrichment_never_paces_the_workflow():
    """Energy Window is Tier 3. Binding a daily energy feed alongside a weekly
    inventory feed must not make anything look daily — nor slow anything down."""
    p = profile_for(inventory=LatencyClass.WEEKLY, batch_expiry=True,
                    demand=LatencyClass.WEEKLY, energy_window=True)

    assert "energy_gated_cold_chain" in p.enabled
    assert p.mode is LatencyClass.WEEKLY
    assert p.mode_set_by == "inventory_position"


def test_reference_data_is_required_but_does_not_pace():
    """Master data is Tier-1 — there is no pack without an item master — but a
    monthly item-master refresh must not downgrade a weekly queue. Required-ness
    and tempo-setting are different properties; conflating them would report a
    control tower as monthly because a reference table is."""
    p = profile_for(inventory=LatencyClass.WEEKLY, batch_expiry=True,
                    demand=LatencyClass.WEEKLY, energy_window=True)

    sku = next(b for b in bindings() if b.object_type == "sku")
    assert sku.tier is SourceTier.REQUIRED_EXTERNAL and sku.latency is LatencyClass.MONTHLY
    assert not sku.paces
    assert p.mode is LatencyClass.WEEKLY
    assert p.mode_set_by == "inventory_position"


def test_mode_ignores_bindings_no_enabled_class_reads_from():
    """A slow Tier-1 feed that nothing switched on depends on must not drag the
    mode down. Only dependencies of ENABLED classes pace the workflow."""
    slow_unused = Binding("legacy_feed", SourceTier.REQUIRED_EXTERNAL,
                          frozenset({"legacy"}), bound=True,
                          latency=LatencyClass.MONTHLY)
    fast_used = Binding("live_feed", SourceTier.REQUIRED_EXTERNAL,
                        frozenset({"live"}), bound=True,
                        latency=LatencyClass.REALTIME)
    classes = (AlertClass("only_class", requires=("live",)),)

    p = derive("W", classes, (slow_unused, fast_used))

    assert p.mode is LatencyClass.REALTIME
    assert p.mode_set_by == "live_feed"


def test_pack_native_classes_need_no_binding():
    """Tier 0 declarations are available with nothing bound at all — the pack is
    their system of record, so they cannot fail to arrive."""
    classes = (AlertClass("native_only", requires=("alert", "task")),)
    p = derive("W", classes, bindings(inventory=None))
    assert "native_only" in p.enabled


def test_any_of_group_is_satisfied_by_either_member():
    p_demand = profile_for(inventory=LatencyClass.DAILY, demand=LatencyClass.DAILY)
    assert "stock_out_projection" in p_demand.enabled

    # forecast is pack-native, so the projection stays enabled with no demand feed
    p_forecast = profile_for(inventory=LatencyClass.DAILY, demand=None)
    assert "stock_out_projection" in p_forecast.enabled


def test_missing_any_of_group_is_reported_as_one_requirement():
    classes = (AlertClass("c", requires_any=(("a", "b"),)),)
    p = derive("W", classes, ())
    status = p.classes[0]
    assert not status.enabled
    assert status.missing == ("a or b",)


# --- the profile is a client-facing artefact --------------------------------

def test_disabled_class_states_the_specific_binding_change():
    """The commercial half: a disabled class must name the upgrade path, not just
    report absence. This is what pre-writes the variation-order conversation."""
    p = profile_for(inventory=LatencyClass.WEEKLY, batch_expiry=True,
                    demand=LatencyClass.WEEKLY, purchase_orders=None)

    status = next(c for c in p.classes if c.name == "supplier_otif")
    assert not status.enabled
    assert "bind purchase_order" in status.remedy
    assert "open and closed POs" in status.remedy      # the binding's own note


def test_facet_no_source_can_supply_says_extend_the_extract():
    classes = (AlertClass("c", requires=("nobody_provides_this",)),)
    p = derive("W", classes, ())
    assert "extend the extract" in p.classes[0].remedy


def test_render_is_walkable_and_names_the_pacing_binding():
    p = profile_for(inventory=LatencyClass.MONTHLY, batch_expiry=False,
                    demand=LatencyClass.MONTHLY)
    text = render(p)

    assert "MONTHLY" in text
    assert "set by: inventory_position" in text
    assert "[OFF] expiry_risk" in text
    assert "to enable:" in text
    assert "[ON ] stock_out_projection" in text


def test_a_slow_tier2_dependency_paces_the_workflow():
    """The silent downgrade this module exists to prevent, and the one the first
    draft let through: realtime stock beside a MONTHLY demand feed reported
    REALTIME, and require_mode(REALTIME) passed. A stock-out projection reading
    month-old demand is a monthly projection whatever the stock feed does."""
    p = profile_for(inventory=LatencyClass.REALTIME, batch_expiry=True,
                    demand=LatencyClass.MONTHLY)

    assert "stock_out_projection" in p.enabled
    assert p.mode is LatencyClass.MONTHLY
    assert p.mode_set_by == "demand_signal"
    with pytest.raises(CapabilityRefused, match="demand_signal"):
        require_mode(p, LatencyClass.REALTIME)


def test_optional_enrichment_still_never_paces_even_when_slow():
    """Tier 3 is excluded by definition: absence narrows context, and presence
    must not set tempo."""
    p = profile_for(inventory=LatencyClass.WEEKLY, batch_expiry=True,
                    demand=LatencyClass.WEEKLY, energy_window=True)
    assert p.mode is LatencyClass.WEEKLY


def test_the_named_pacing_binding_is_the_one_worth_changing():
    """On a tie, name the lower tier. The profile's job is to tell a client what
    to fix, and 'batch is pacing you' sends them at the wrong file."""
    p = profile_for(inventory=LatencyClass.WEEKLY, batch_expiry=True,
                    demand=LatencyClass.WEEKLY)
    assert p.mode_set_by == "inventory_position"
