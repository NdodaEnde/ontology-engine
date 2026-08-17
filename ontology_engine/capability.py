"""Capability and latency derivation — what a client instance can actually run.

The mechanism behind the Discovery deliverable "generated capability & latency
profile". Pure mechanism: this module knows nothing about pharmacies, batches or
expiry dates. It knows that declarations name *facets*, that bindings *provide*
facets at a *latency*, and that a workflow's alert classes *require* them. What
those strings mean is the pack's business.

Two rules, and they are the whole point:

  ENABLEMENT  an alert class is available iff every facet it requires is
              provided by a bound source (or is pack-native, which needs no
              binding at all).

  MODE        a workflow's operating mode is the WORST latency class among the
              Tier-1 bindings its enabled classes depend on.

Both are checked before anything runs. A workflow asked to run in a mode its
bindings cannot support is a startup error — refused, named, and attributable to
the one binding that decides it. The alternative is discovering in week three of
a pilot that the "real-time control tower" has been reading a monthly extract,
which is the failure this module exists to make impossible.
"""

from dataclasses import dataclass
from enum import Enum, IntEnum
from typing import Optional

from .errors import CapabilityRefused


class SourceTier(IntEnum):
    """Where a declaration's data comes from — the provenance question v0.1 of
    the pack spec conflated by listing 'pack rules/ML' beside 'WMS'."""
    PACK_NATIVE = 0         # the pack IS the system of record; no binding exists
    REQUIRED_EXTERNAL = 1   # no pack without it
    DEGRADABLE = 2          # available at several fidelities; fidelity sets latency
    OPTIONAL_ENRICHMENT = 3 # absence narrows context and nothing else


class LatencyClass(Enum):
    """Ordered best-to-worst. The value IS the ordering, so `max()` over a set of
    latencies yields the worst one — which is exactly the mode rule."""
    REALTIME = 0
    INTRADAY = 1
    DAILY = 2
    WEEKLY = 3
    MONTHLY = 4

    def __lt__(self, other):
        return self.value < other.value

    @property
    def label(self) -> str:
        return self.name.lower()


# What each mode means operationally, for the rendered profile. Held here rather
# than in the pack because it describes the mechanism, not the domain.
MODE_MEANING = {
    LatencyClass.REALTIME: "live queue",
    LatencyClass.INTRADAY: "near-live queue; alerts age by up to a shift",
    LatencyClass.DAILY: "daily projector",
    LatencyClass.WEEKLY: "weekly review cadence",
    LatencyClass.MONTHLY: "retrospective exception report — not a control tower",
}


@dataclass(frozen=True)
class Binding:
    """One source declaration for a client instance.

    `provides` is a set of facet names. Facets are deliberately finer than object
    types: a client can bind a Batch feed that carries no expiry date, and an
    alert class that needs expiry must fail for that reason specifically rather
    than be told 'Batch is bound, good luck'.

    `paces` separates two things the first draft of this rule conflated. Latency
    says how fresh a feed is; pacing says whether that freshness sets the
    workflow's tempo. Reference and master data is Tier-1 — there is no pack
    without an item master — but it is slow-changing by nature, and a monthly
    item-master refresh does not make a control tower monthly. Only feeds whose
    staleness genuinely bounds how quickly an alert can fire should pace.
    """
    object_type: str
    tier: SourceTier
    provides: frozenset
    bound: bool = False
    latency: Optional[LatencyClass] = None
    note: str = ""
    paces: bool = True

    @property
    def available(self) -> bool:
        # Pack-native declarations have no external dependency and are therefore
        # always available — they cannot fail to arrive because nobody sends them.
        return self.tier == SourceTier.PACK_NATIVE or self.bound


@dataclass(frozen=True)
class AlertClass:
    """`requires` is all-of. `requires_any` is a tuple of any-of groups — e.g.
    stock-out projection needs a demand signal OR a forecast, either will do."""
    name: str
    requires: tuple = ()
    requires_any: tuple = ()


@dataclass(frozen=True)
class ClassStatus:
    name: str
    enabled: bool
    missing: tuple = ()
    remedy: str = ""


@dataclass(frozen=True)
class Profile:
    workflow: str
    mode: Optional[LatencyClass]
    mode_set_by: Optional[str]
    classes: tuple

    @property
    def enabled(self) -> tuple:
        return tuple(c.name for c in self.classes if c.enabled)

    @property
    def disabled(self) -> tuple:
        return tuple(c.name for c in self.classes if not c.enabled)


def _facet_index(bindings) -> dict:
    """facet -> the bindings that declare it, bound or not. Unbound bindings stay
    in the index on purpose: they are how remediation can say 'bind the PO feed'
    instead of the useless 'something is missing'."""
    index: dict = {}
    for b in bindings:
        for facet in b.provides:
            index.setdefault(facet, []).append(b)
    return index


def _remedy_for(missing, index) -> str:
    """Name the specific binding change that would enable a class. This is what
    makes the profile a commercial artefact as well as a technical one — it
    states the upgrade path in the client's own terms rather than leaving them to
    infer it."""
    steps = []
    for facet in missing:
        candidates = [b for b in index.get(facet, []) if not b.available]
        if candidates:
            b = candidates[0]
            detail = f" ({b.note})" if b.note else ""
            steps.append(f"bind {b.object_type} to supply '{facet}'{detail}")
        else:
            steps.append(f"extend the extract to carry '{facet}'")
    return "; ".join(steps)


def derive(workflow: str, alert_classes, bindings) -> Profile:
    """Derive enablement and operating mode from declarations alone.

    Mode is computed over the Tier-1 bindings that the ENABLED classes actually
    depend on — not over every binding present. A slow optional-enrichment feed
    must not drag a workflow's mode down when nothing enabled reads from it.
    """
    index = _facet_index(bindings)
    available = {f for b in bindings if b.available for f in b.provides}

    statuses = []
    depended_on: set = set()
    for ac in alert_classes:
        missing = tuple(f for f in ac.requires if f not in available)
        # An unmet any-of group is reported as one requirement for the reader,
        # but its members are carried through separately so the remedy can name
        # the binding that would satisfy it instead of falling back to "extend
        # the extract" for a feed the registry already knows about.
        unmet_groups = tuple(g for g in ac.requires_any
                             if not any(f in available for f in g))
        missing += tuple(" or ".join(g) for g in unmet_groups)
        enabled = not missing
        if enabled:
            depended_on.update(ac.requires)
            for group in ac.requires_any:
                depended_on.update(f for f in group if f in available)
        remedy_facets = tuple(f for f in ac.requires if f not in available)
        remedy_facets += tuple(f for g in unmet_groups for f in g)
        statuses.append(ClassStatus(
            name=ac.name, enabled=enabled, missing=missing,
            remedy="" if enabled else _remedy_for(remedy_facets, index),
        ))

    # Worst latency among every binding that feeds something switched on AND
    # paces it — see Binding.paces for why those differ.
    #
    # Tier 2 counts. Restricting this to Tier 1 was a silent downgrade waiting to
    # happen: a realtime inventory feed beside a MONTHLY demand feed reported
    # REALTIME and let require_mode(REALTIME) pass, when a stock-out projection
    # reading month-old demand is a monthly projection whatever the stock feed
    # does. A workflow is as timely as the slowest input it actually reads.
    # Tier 3 is excluded by definition — optional enrichment narrows context and
    # must never set tempo.
    pacing = [
        b for b in bindings
        if b.available and b.paces and b.latency is not None
        and b.tier in (SourceTier.REQUIRED_EXTERNAL, SourceTier.DEGRADABLE)
        and (b.provides & depended_on)
    ]
    if pacing:
        # Several bindings often share the worst latency. Which one gets NAMED
        # matters, because the profile's job is to tell a client what to change:
        # break ties toward the lower tier — the more fundamental feed — then by
        # name so the answer never varies run to run. "inventory_position is
        # pacing you" is actionable; "batch is" sends them at the wrong file.
        worst = max(pacing, key=lambda b: (b.latency.value, -int(b.tier),
                                           b.object_type))
        mode, mode_set_by = worst.latency, worst.object_type
    else:
        mode, mode_set_by = None, None

    return Profile(workflow=workflow, mode=mode, mode_set_by=mode_set_by,
                   classes=tuple(statuses))


def require_mode(profile: Profile, requested: LatencyClass) -> None:
    """Pre-flight gate. Refuse a workflow whose bindings cannot support the mode
    it was asked to run in — loudly, at startup, naming the deciding binding.

    Refusal is the feature. A silently-absent alert class or a quietly downgraded
    queue is the failure this whole apparatus exists to prevent.
    """
    # Two different failures used to share one message, and the shared one was
    # misleading: "no Tier-1 binding is available" is false when a binding is
    # present but nothing enabled reads from it. Say which it actually is.
    if not profile.enabled:
        raise CapabilityRefused(
            f"{profile.workflow} refused: no alert class is enabled — "
            f"nothing to run. Disabled: {', '.join(profile.disabled) or 'none declared'}"
        )
    if profile.mode is None:
        raise CapabilityRefused(
            f"{profile.workflow} cannot run in {requested.label} mode: "
            "no Tier-1 binding paces any enabled alert class"
        )
    if requested < profile.mode:
        raise CapabilityRefused(
            f"{profile.workflow} refused in {requested.label} mode: "
            f"{profile.mode_set_by} is bound at {profile.mode.label} latency, "
            f"so the best supportable mode is {profile.mode.label} "
            f"({MODE_MEANING[profile.mode]})"
        )


def render(profile: Profile) -> str:
    """The client-facing artefact, attached to the baseline report. Deliberately
    plain text: it is walked through in a workshop, and every line has to be
    defensible on its own."""
    lines = [
        f"CAPABILITY & LATENCY PROFILE — {profile.workflow}",
        "",
    ]
    if profile.mode is None:
        lines.append("Operating mode: NONE — no Tier-1 binding available to pace the workflow.")
    else:
        lines.append(
            f"Operating mode: {profile.mode.label.upper()} "
            f"({MODE_MEANING[profile.mode]})"
        )
        lines.append(f"  set by: {profile.mode_set_by} (the slowest Tier-1 binding in use)")
    lines += ["", "Alert classes"]
    for c in profile.classes:
        if c.enabled:
            lines.append(f"  [ON ] {c.name}")
        else:
            lines.append(f"  [OFF] {c.name} — missing: {', '.join(c.missing)}")
            lines.append(f"         to enable: {c.remedy}")
    return "\n".join(lines)
