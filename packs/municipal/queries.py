"""Read side — the KPIs the executive views are built on.

Two rules the numbers must obey:

  * Resolution means service_state = 'confirmed'. A closed case is reported as
    closed, never as resolved. `resolution_rate` and `closure_rate` are
    reported side by side so the gap between them — closures residents do not
    accept — is visible.
  * Facility comparisons are normalised by exposure (visits), not raw counts.

These read only non-PII columns, so they run under the general read role.
"""


def incident_kpis(conn, *, as_of):
    """City-wide (or, with a WHERE added by the caller later, scoped) KPIs."""
    return conn.execute(
        """
        SELECT
          count(*)                                                        AS incidents,
          sum(complaint_count)                                            AS complaints,
          count(*) FILTER (WHERE case_state <> 'closed')                  AS open,
          count(*) FILTER (WHERE case_state = 'closed')                   AS closed,
          count(*) FILTER (WHERE service_state = 'confirmed')             AS confirmed_restored,
          count(*) FILTER (WHERE service_state = 'disputed')              AS disputed,
          count(*) FILTER (WHERE case_state <> 'closed'
                             AND resolve_due_at < %(as_of)s)              AS overdue,
          round(100.0 * count(*) FILTER (WHERE case_state = 'closed')
                / nullif(count(*), 0), 1)                                 AS closure_rate,
          round(100.0 * count(*) FILTER (WHERE service_state = 'confirmed')
                / nullif(count(*), 0), 1)                                 AS resolution_rate,
          round(100.0 * count(*) FILTER (WHERE reopen_count > 0)
                / nullif(count(*) FILTER (WHERE closed_at IS NOT NULL OR reopen_count > 0), 0), 1)
                                                                          AS reopen_rate,
          round(100.0 * count(*) FILTER (WHERE acknowledged_at IS NOT NULL
                                           AND acknowledged_at <= ack_due_at)
                / nullif(count(*) FILTER (WHERE ack_due_at IS NOT NULL), 0), 1)
                                                                          AS ack_within_target
        FROM mu_incident
        """, {"as_of": as_of}).fetchone()


def backlog_ageing(conn, *, as_of):
    """Open incidents by age of the PROBLEM (onset), not of the ticket."""
    return conn.execute(
        """
        SELECT bucket, count(*) AS incidents FROM (
          SELECT CASE
            WHEN age < interval '1 day'   THEN 1
            WHEN age < interval '3 days'  THEN 2
            WHEN age < interval '7 days'  THEN 3
            WHEN age < interval '30 days' THEN 4
            ELSE 5 END AS ord
          FROM (SELECT %(as_of)s::timestamptz - COALESCE(problem_started_at, first_reported_at) AS age
                  FROM mu_incident WHERE case_state <> 'closed') a) b
        CROSS JOIN LATERAL (SELECT (ARRAY['0-1d','1-3d','3-7d','7-30d','30d+'])[ord] AS bucket) l
        GROUP BY ord, bucket ORDER BY ord
        """, {"as_of": as_of}).fetchall()


def facility_visit_stats(conn):
    """Per facility: visits, median/p90 minutes on site, share not helped, and
    complaints per 100 visits (the normalised measure)."""
    return conn.execute(
        """
        SELECT f.facility_code, f.name,
               count(v.id)                                                     AS visits,
               percentile_cont(0.5) WITHIN GROUP (ORDER BY v.minutes_on_site)  AS median_minutes,
               percentile_cont(0.9) WITHIN GROUP (ORDER BY v.minutes_on_site)  AS p90_minutes,
               round(100.0 * count(*) FILTER (WHERE v.outcome IN ('not_helped','turned_away','left_queue'))
                     / nullif(count(v.left_at), 0), 1)                         AS pct_not_helped,
               round(100.0 * (SELECT count(*) FROM mu_complaint c WHERE c.facility_id = f.id)
                     / nullif(count(v.id), 0), 1)                              AS complaints_per_100_visits
          FROM mu_facility f
          LEFT JOIN mu_service_visit v ON v.facility_id = f.id
         GROUP BY f.id, f.facility_code, f.name
         ORDER BY f.facility_code
        """).fetchall()


def recurring_failures(conn, *, min_incidents=2):
    """Assets and facilities with repeated incidents — the systemic signal."""
    return conn.execute(
        """
        SELECT 'asset' AS kind, a.asset_ref AS ref, count(i.id) AS incidents,
               sum(i.complaint_count) AS complaints
          FROM mu_asset a JOIN mu_incident i ON i.asset_id = a.id
         GROUP BY a.asset_ref HAVING count(i.id) >= %(n)s
        UNION ALL
        SELECT 'facility', f.facility_code, count(i.id), sum(i.complaint_count)
          FROM mu_facility f JOIN mu_incident i ON i.facility_id = f.id
         GROUP BY f.facility_code HAVING count(i.id) >= %(n)s
        ORDER BY incidents DESC, ref
        """, {"n": min_incidents}).fetchall()
