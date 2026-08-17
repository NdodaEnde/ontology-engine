"""Is there a viable intervention? — the one decision, shared.

Replay asks this question BACKWARDS, against reconstructed history at simulated
alert time. Detection asks it FORWARDS, against current stock. If those two ever
answered differently, the Discovery number would stop describing the pilot: we
would have told a client "X% of your write-offs were rescuable" using one rule
and then run a queue on another. So the decision lives here, once, and both
callers do nothing but gather the inputs it needs.

That is also the honest form of the pilot's central claim. "Our replay found the
opportunity and our queue chases the same opportunity" is a statement about code
identity, not a figure of speech.
"""

from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class Candidate:
    """A site that might absorb stock, with what we know about its appetite."""
    site: str
    burn_rate: float            # units per day
    own_stock: float            # what it already holds of this SKU
    cold_chain_capable: bool = True


@dataclass(frozen=True)
class Rules:
    transfer_lead_days: int = 7
    min_days_cover: int = 0     # cover a receiving site keeps for itself


@dataclass(frozen=True)
class Decision:
    viable: bool
    reason: str                 # rescuable | no_time | not_eligible | no_demand
    partner: Optional[str] = None
    absorbable: float = 0.0
    usable_days: int = 0


def assess(*, days_to_expiry: int, quantity: float, cold_chain: bool,
           source_cold_capable: bool, candidates, rules: Rules = Rules()) -> Decision:
    """Three tests, cheapest first, each naming itself when it fails.

    Naming the failure is not decoration: it is what lets the replay report say
    WHY the unrescuable share is unrescuable, and it is what stops the live queue
    raising an alert it cannot attach an action to.
    """
    if days_to_expiry < rules.transfer_lead_days:
        return Decision(False, "no_time")

    if cold_chain and not source_cold_capable:
        return Decision(False, "not_eligible")

    # The shelf life the receiving site actually gets, after the movement.
    usable_days = days_to_expiry - rules.transfer_lead_days

    best = None
    for c in candidates:
        if cold_chain and not c.cold_chain_capable:
            continue
        if c.burn_rate <= 0:
            continue
        # What they can absorb: what they will burn through the usable window,
        # less what they already hold, less the cover they keep for themselves.
        absorbable = (c.burn_rate * usable_days
                      - c.own_stock
                      - c.burn_rate * rules.min_days_cover)
        if absorbable >= quantity and (best is None or absorbable > best[1]):
            best = (c.site, absorbable)

    if best is None:
        return Decision(False, "no_demand", usable_days=usable_days)
    return Decision(True, "rescuable", partner=best[0], absorbable=best[1],
                    usable_days=usable_days)
