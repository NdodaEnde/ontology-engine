"""Detection — the queue's other half: turning stock into alerts.

Replay asks "was there a viable intervention?" against history. This asks the
same question against today, through the same `viability.assess`, and raises an
alert for each one it can answer YES to.

Two rules shape everything here.

  NO ALERT WITHOUT AN ACTION PATH. An expiry that nobody can absorb is not an
  alert, it is a write-off already decided. Raising it anyway trains people to
  ignore the queue, and a queue people ignore takes instruction adherence — a
  contractual condition — down with it. So detection raises only where `assess`
  names a partner, and the recommendation quotes that partner.

  DETECTION IS NOT A MUTATION. It reads, decides, and then calls `raise_alert`
  through the ordinary action gate — one audited invocation per alert. It holds
  no locks while it thinks, which is the same rule that keeps external I/O out of
  `apply()`: the deciding is the slow part and belongs outside the transaction.

Runs on a schedule matched to the capability profile's operating mode. A weekly
extract gets a weekly sweep; running it hourly against weekly data would only
re-derive the same answer.
"""

from psycopg.rows import dict_row

from ontology_engine import engine
from ontology_engine.errors import RevalidationError

from .viability import Candidate, Rules, assess

DEFAULT_ALERT_LEAD_DAYS = 90
DEFAULT_LOOKBACK_DAYS = 90
DEFAULT_COVER_HORIZON_DAYS = 14


# --- candidate gathering ----------------------------------------------------

def _candidates(cur, sku_id, source_site_id, lookback_days) -> list:
    """Every other site's appetite for this SKU: what it burns, what it holds.

    Expired batches are excluded from own_stock for the same reason replay
    excludes them — expired stock is not cover, and counting it understates what
    a site can absorb, biasing toward "nothing can be done".
    """
    cur.execute(
        """SELECT st.id, st.site_code, coalesce(st.cold_chain_capable, true) AS cold_ok,
                  coalesce((SELECT sum(d.quantity) FROM sc_demand_signal d
                             WHERE d.site_id = st.id AND d.sku_id = %(sku)s
                               AND d.occurred_at > now() - make_interval(days => %(lb)s)
                               AND d.recorded_at <= now()), 0) / %(lb)s AS burn_rate,
                  coalesce((SELECT sum(ip.quantity) FROM sc_inventory_position ip
                             LEFT JOIN sc_batch b ON b.id = ip.batch_id
                            WHERE ip.site_id = st.id AND ip.sku_id = %(sku)s
                              AND (b.expiry IS NULL OR b.expiry > CURRENT_DATE)), 0)
                    AS own_stock
             FROM sc_site st
            WHERE st.id <> %(source)s""",
        {"sku": sku_id, "source": source_site_id, "lb": lookback_days})
    return [
        (r["site_code"], Candidate(site=r["site_code"], burn_rate=float(r["burn_rate"]),
                                   own_stock=float(r["own_stock"]),
                                   cold_chain_capable=r["cold_ok"]))
        for r in cur.fetchall()
    ]


def _already_open(cur, alert_class, target_id) -> bool:
    cur.execute(
        "SELECT 1 FROM sc_alert WHERE alert_class = %s AND raised_on_id = %s "
        "  AND state <> 'resolved' LIMIT 1", (alert_class, str(target_id)))
    return cur.fetchone() is not None


# --- expiry risk ------------------------------------------------------------

def detect_expiry_risk(conn, actor, *, alert_lead_days=DEFAULT_ALERT_LEAD_DAYS,
                       transfer_lead_days=7, lookback_days=DEFAULT_LOOKBACK_DAYS,
                       min_days_cover=0) -> dict:
    """Raise an alert per at-risk position that a named site could still absorb."""
    cur = conn.cursor(row_factory=dict_row)
    cur.execute(
        """SELECT ip.id, ip.quantity, st.id AS site_id, st.site_code,
                  coalesce(st.cold_chain_capable, true) AS source_cold_ok,
                  sk.id AS sku_id, sk.sku_code, sk.name AS sku_name,
                  coalesce(sk.unit_value, 0) AS unit_value,
                  coalesce(sk.cold_chain, false) AS cold_chain,
                  b.batch_number, b.expiry,
                  (b.expiry - CURRENT_DATE) AS days_to_expiry
             FROM sc_inventory_position ip
             JOIN sc_site st ON st.id = ip.site_id
             JOIN sc_sku  sk ON sk.id = ip.sku_id
             JOIN sc_batch b ON b.id = ip.batch_id
            WHERE ip.quantity > 0
              AND coalesce(ip.status, 'available') = 'available'
              AND coalesce(b.recall_status, 'none') <> 'recalled'
              AND b.expiry IS NOT NULL
              AND b.expiry >= CURRENT_DATE
              AND b.expiry - CURRENT_DATE <= %s
            ORDER BY b.expiry ASC""", (alert_lead_days,))
    at_risk = cur.fetchall()

    raised, skipped, no_action = 0, 0, 0
    rules = Rules(transfer_lead_days=transfer_lead_days, min_days_cover=min_days_cover)

    for row in at_risk:
        if _already_open(cur, "expiry_risk", row["id"]):
            skipped += 1                       # the sweep is re-runnable by design
            continue

        candidates = [c for _, c in _candidates(cur, row["sku_id"], row["site_id"],
                                                lookback_days)]
        decision = assess(days_to_expiry=int(row["days_to_expiry"]),
                          quantity=float(row["quantity"]),
                          cold_chain=row["cold_chain"],
                          source_cold_capable=row["source_cold_ok"],
                          candidates=candidates, rules=rules)
        if not decision.viable:
            # Deliberately silent. This stock will very likely be written off,
            # and that loss belongs in the replay/baseline numbers — not in a
            # queue as an alert whose only honest recommendation is "nothing".
            no_action += 1
            continue

        qty = float(row["quantity"])
        try:
            engine.execute(conn, "raise_alert", {
                "alert_class": "expiry_risk",
                "severity": "high" if int(row["days_to_expiry"]) < 30 else "medium",
                "summary": (f"{qty:g} x {row['sku_name'] or row['sku_code']} "
                            f"(batch {row['batch_number']}) expires in "
                            f"{int(row['days_to_expiry'])} days at {row['site_code']}"),
                "recommendation": (
                    f"Transfer {qty:g} units to {decision.partner}, which can absorb "
                    f"about {decision.absorbable:.0f} units within the "
                    f"{decision.usable_days} days of shelf life left after transfer."),
                "raised_on_type": "inventory_position",
                "raised_on_id": str(row["id"]),
                "value_at_risk": qty * float(row["unit_value"]),
                "context": {"partner_site": decision.partner,
                            "batch": row["batch_number"],
                            "expiry": str(row["expiry"]),
                            "source_site": row["site_code"]},
            }, actor)
            raised += 1
        except RevalidationError:
            skipped += 1                       # raced with another sweep; harmless

    return {"alert_class": "expiry_risk", "examined": len(at_risk), "raised": raised,
            "already_open": skipped, "no_viable_action": no_action}


# --- projected stock-out ----------------------------------------------------

def detect_stock_out(conn, actor, *, horizon_days=DEFAULT_COVER_HORIZON_DAYS,
                     lookback_days=DEFAULT_LOOKBACK_DAYS) -> dict:
    """Raise an alert per site/SKU projected to run out inside the horizon.

    The recommendation names a donor site where one exists, and falls back to a
    reorder against the SKU's supplier where one does not — but it always names
    something. A projection with no proposed response is a worry, not an alert.
    """
    cur = conn.cursor(row_factory=dict_row)
    cur.execute(
        """SELECT st.id AS site_id, st.site_code, sk.id AS sku_id, sk.sku_code,
                  sk.name AS sku_name, coalesce(sk.unit_value, 0) AS unit_value,
                  coalesce(sum(d.quantity), 0) / %(lb)s AS burn_rate,
                  coalesce((SELECT sum(ip.quantity) FROM sc_inventory_position ip
                             LEFT JOIN sc_batch b ON b.id = ip.batch_id
                            WHERE ip.site_id = st.id AND ip.sku_id = sk.id
                              AND coalesce(ip.status,'available') = 'available'
                              AND (b.expiry IS NULL OR b.expiry > CURRENT_DATE)), 0)
                    AS on_hand
             FROM sc_demand_signal d
             JOIN sc_site st ON st.id = d.site_id
             JOIN sc_sku  sk ON sk.id = d.sku_id
            WHERE d.occurred_at > now() - make_interval(days => %(lb)s)
              AND d.recorded_at <= now()
            GROUP BY st.id, st.site_code, sk.id, sk.sku_code, sk.name, sk.unit_value
           HAVING coalesce(sum(d.quantity), 0) > 0""", {"lb": lookback_days})
    rows = cur.fetchall()

    raised, skipped, covered = 0, 0, 0
    for row in rows:
        burn = float(row["burn_rate"])
        on_hand = float(row["on_hand"])
        days_cover = on_hand / burn if burn > 0 else None
        if days_cover is None or days_cover >= horizon_days:
            covered += 1
            continue
        if _already_open(cur, "stock_out_projection", row["site_id"]):
            skipped += 1
            continue

        shortfall = max(0.0, burn * horizon_days - on_hand)
        donors = [c for _, c in _candidates(cur, row["sku_id"], row["site_id"],
                                            lookback_days)]
        # A donor is a site holding materially more than its own horizon needs.
        surplus = [(c.site, c.own_stock - c.burn_rate * horizon_days) for c in donors]
        surplus = [(site, spare) for site, spare in surplus if spare >= shortfall]
        if surplus:
            site, spare = max(surplus, key=lambda x: x[1])
            recommendation = (f"Transfer {shortfall:.0f} units from {site}, which holds "
                              f"about {spare:.0f} beyond its own {horizon_days}-day need.")
        else:
            cur.execute(
                """SELECT sup.name, sup.lead_time_days FROM sc_purchase_order po
                     JOIN sc_supplier sup ON sup.id = po.supplier_id
                    WHERE po.sku_id = %s ORDER BY po.promised_date DESC NULLS LAST
                    LIMIT 1""", (row["sku_id"],))
            supplier = cur.fetchone()
            if supplier:
                recommendation = (
                    f"No site holds a surplus — raise a purchase order for "
                    f"{shortfall:.0f} units with {supplier['name']} "
                    f"(lead time {supplier['lead_time_days'] or 'unknown'} days).")
            else:
                recommendation = (f"No site holds a surplus and no supplier is on record "
                                  f"— raise a buy-out for {shortfall:.0f} units.")

        engine.execute(conn, "raise_alert", {
            "alert_class": "stock_out_projection",
            "severity": "high" if days_cover < horizon_days / 2 else "medium",
            "summary": (f"{row['sku_name'] or row['sku_code']} at {row['site_code']}: "
                        f"{on_hand:g} on hand, using {burn:.1f}/day — "
                        f"about {days_cover:.0f} days of cover"),
            "recommendation": recommendation,
            "raised_on_type": "site",
            "raised_on_id": str(row["site_id"]),
            "value_at_risk": shortfall * float(row["unit_value"]),
            "context": {"sku": row["sku_code"], "site": row["site_code"],
                        "days_of_cover": round(days_cover, 1),
                        "shortfall": round(shortfall, 1)},
        }, actor)
        raised += 1

    return {"alert_class": "stock_out_projection", "examined": len(rows),
            "raised": raised, "already_open": skipped, "adequately_covered": covered}


def sweep(conn, actor, **kw) -> list:
    """Run every detector once. The unit a scheduler invokes."""
    return [detect_expiry_risk(conn, actor, **kw.get("expiry", {})),
            detect_stock_out(conn, actor, **kw.get("stock_out", {}))]
