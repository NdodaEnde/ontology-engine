"""Synthetic pharmacy history with PLANTED ground truth.

Built pre-signature, so replay cannot be developed against a real extract. That
is not a compromise: synthetic data supplies the one thing client data never can
— a correctness oracle. Because we plant which write-offs were rescuable and
which were not, replay's precision and recall become measured properties of the
analysis rather than claims about it, and the lookahead test gets an unambiguous
pass/fail.

The measured false-positive rate has a contractual job downstream: the Tier 2
committed range is set as a fraction of replay opportunity NET of it.

Deterministic by construction — the planted cases are built explicitly, and the
seeded RNG only adds background noise, so a failing test always names a real
regression rather than an unlucky draw.
"""

import random
from datetime import date, timedelta

from .replay import (
    Consumption,
    History,
    SiteProfile,
    SkuProfile,
    StockObservation,
    WriteOff,
)

# Kept in step with ReplayParams defaults; the planted cases are built relative
# to these, so a params change that breaks the plant fails loudly in tests.
ALERT_LEAD = 90
TRANSFER_LEAD = 7

SITES = {
    "HOSP_A": SiteProfile("HOSP_A", cold_chain_capable=True),
    "HOSP_B": SiteProfile("HOSP_B", cold_chain_capable=True),
    "CLINIC_C": SiteProfile("CLINIC_C", cold_chain_capable=False),
}

SKUS = {
    "SKU_COMMON": SkuProfile("SKU_COMMON", "general", cold_chain=False),
    "SKU_SOLO": SkuProfile("SKU_SOLO", "specialist", cold_chain=False),
    "SKU_COLD": SkuProfile("SKU_COLD", "cold", cold_chain=True),
}

# Units/day each site burns. SKU_SOLO is deliberately used at ONE site — that is
# what makes a write-off of it genuinely unrescuable rather than merely unlucky.
DEMAND = {
    ("HOSP_A", "SKU_COMMON"): 1.5,
    # HOSP_B is the intended rescue partner for SKU_COMMON, so its burn rate is
    # set well clear of the planted quantity rather than marginal to it — a
    # planted case that only just qualifies tests the RNG, not the analysis.
    ("HOSP_B", "SKU_COMMON"): 4.0,
    ("CLINIC_C", "SKU_COMMON"): 0.5,
    ("HOSP_A", "SKU_SOLO"): 0.8,
    ("HOSP_A", "SKU_COLD"): 1.0,
    ("HOSP_B", "SKU_COLD"): 1.2,
}

UNIT_VALUE = {"SKU_COMMON": 40.0, "SKU_SOLO": 900.0, "SKU_COLD": 350.0}


def _weekly_consumption(start: date, weeks: int, rng) -> list:
    """Weekly issue records per site/SKU. Weekly rather than daily because that is
    what a pharmacy extract realistically carries, and it is enough resolution for
    a 90-day rate."""
    out = []
    for (site, sku), rate in DEMAND.items():
        for w in range(weeks):
            when = start + timedelta(days=7 * w)
            qty = max(0.0, rate * 7 * (1.0 + rng.uniform(-0.15, 0.15)))
            out.append(Consumption(site, sku, round(qty, 2), when, when))
    return out


def _background_batches(start: date, weeks: int, rng) -> list:
    """Batches that live and die uneventfully. They exist to give the expiry-risk
    alert band real support — the band describes the queue's whole volume, not
    just the batches that ended badly.

    Each is DEPLETED three weeks after arrival (a zero-quantity observation). A
    stock extract is a running snapshot, not an append-only ledger: without the
    depletion record, on-hand accumulates forever and every site looks
    permanently glutted, which would make every write-off unrescuable for a
    reason that exists only in the generator.
    """
    out = []
    for i in range(weeks):
        when = start + timedelta(days=7 * i)
        sku = rng.choice(["SKU_COMMON", "SKU_COLD"])
        site = rng.choice(["HOSP_A", "HOSP_B"])
        expiry = when + timedelta(days=rng.randint(120, 300))
        qty = round(rng.uniform(10, 40), 1)
        out.append(StockObservation(site, sku, f"BG{i:03d}", qty, expiry, when, when))
        drained = when + timedelta(days=21)
        out.append(StockObservation(site, sku, f"BG{i:03d}", 0.0, expiry,
                                    drained, drained))
    return out


def _cover_stock(start: date, weeks: int) -> list:
    """A little standing stock of each SKU at each consuming site, so receiving
    sites are not modelled as empty — an empty site absorbs anything and would
    make every write-off look rescuable."""
    out = []
    for (site, sku) in DEMAND:
        for w in range(0, weeks, 4):
            when = start + timedelta(days=7 * w)
            out.append(StockObservation(
                site=site, sku=sku, batch=f"COVER-{site}-{sku}",
                quantity=20.0,
                expiry=when + timedelta(days=400),
                observed_at=when, recorded_at=when,
            ))
    return out


def generate(seed: int = 7, start: date = date(2025, 8, 1), weeks: int = 52,
             n_rescuable: int = 12, n_no_time: int = 8, n_no_demand: int = 6):
    """Build a year of history plus the truth dict keyed by (site, sku, batch).

    Three planted families, each unrescuable for a DIFFERENT reason, so a bug that
    collapses the reasons together is visible:

      rescuable  — long dated, and a partner site with real demand and low stock
      no_time    — first seen with days to expiry under the transfer lead time
      no_demand  — a SKU only the holding site consumes
    """
    rng = random.Random(seed)
    stock = _background_batches(start, weeks, rng) + _cover_stock(start, weeks)
    consumption = _weekly_consumption(start, weeks, rng)
    write_offs = []
    truth: dict = {}

    def add(site, sku, batch, qty, expiry, first_seen, rescuable):
        stock.append(StockObservation(site, sku, batch, qty, expiry,
                                      observed_at=first_seen, recorded_at=first_seen))
        write_offs.append(WriteOff(
            site=site, sku=sku, batch=batch, quantity=qty,
            value=round(qty * UNIT_VALUE[sku], 2),
            occurred_at=expiry, recorded_at=expiry + timedelta(days=3),
        ))
        truth[(site, sku, batch)] = rescuable

    # --- rescuable: seen early, ample warning, HOSP_B has demand for it -------
    # HOSP_B burns 2/day; usable window is 90 - 7 = 83 days, so it can absorb far
    # more than the planted quantity even after its own cover stock.
    for i in range(n_rescuable):
        seen = start + timedelta(days=30 + 14 * i)
        add("HOSP_A", "SKU_COMMON", f"RES{i:03d}", 50.0,
            expiry=seen + timedelta(days=ALERT_LEAD + 60), first_seen=seen,
            rescuable=True)

    # --- no_time: appears with less warning than a transfer takes -------------
    for i in range(n_no_time):
        seen = start + timedelta(days=60 + 21 * i)
        add("HOSP_A", "SKU_COMMON", f"NOT{i:03d}", 30.0,
            expiry=seen + timedelta(days=TRANSFER_LEAD - 4), first_seen=seen,
            rescuable=False)

    # --- no_demand: nobody else uses SKU_SOLO ---------------------------------
    for i in range(n_no_demand):
        seen = start + timedelta(days=45 + 28 * i)
        add("HOSP_A", "SKU_SOLO", f"NOD{i:03d}", 10.0,
            expiry=seen + timedelta(days=ALERT_LEAD + 45), first_seen=seen,
            rescuable=False)

    history = History(
        stock=tuple(stock),
        consumption=tuple(consumption),
        write_offs=tuple(write_offs),
        skus=dict(SKUS),
        sites=dict(SITES),
    )
    return history, truth
