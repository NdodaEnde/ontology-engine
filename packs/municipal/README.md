# municipal pack — citizen-reported service delivery & accountability

Vertical pack for municipalities. First target: **City of Johannesburg**
("Joburg Listens. Joburg Acts." working name). Named for the domain, not the
client — Tshwane, Ekurhuleni, eThekwini or Cape Town is a new instance, not a
new pack.

Three layers, kept apart on purpose:

| Layer | Where | What |
|---|---|---|
| Horizontal | `ontology_engine/` | registry, generator (tables + RLS + PII masking), action engine, audit, row scope |
| Vertical | `packs/municipal/` | object types, links, lifecycle actions, sweep, KPIs — true of any municipality |
| Instance | the city's product repo (Johannesburg: Municipal Intelligence Platform, `joburg/instance.py`) | regions, wards, facilities, departments/entities, ladder, **proposed** SLAs, access decisions |

## Design decisions the tests pin

- **Complaint ≠ incident.** Many complaints → one incident. Assignment, SLA,
  escalation, intervention and closure live on the incident.
- **Closed ≠ fixed.** `case_state` and `service_state` are independent. A
  `resolved` closure needs evidence attached to *this* incident and only reaches
  `claimed_restored`; only a reporting resident can `confirm`, and a dispute
  reopens the case. KPIs report `closure_rate` and `resolution_rate` side by side.
- **Silence is checked on the ground.** A closure no resident answers can be
  drawn into a month's random `field_check` sample (`draw_field_check`, once a
  month per closure). An inspector records fixed / not fixed / no access
  (`record_field_check`, closure reviewers only, never on a closure they made);
  not fixed reopens the case. A field "fixed" is not a resident's confirmation:
  `service_state` stays `claimed_restored`.
- **The clock is the resident's.** SLAs run from the first report (not from
  assignment) and survive reassignment; `problem_started_at` is separate from
  `first_reported_at`.
- **Roles, not people.** Escalation targets `role_position` tiers; `official`
  identity is PII and only reachable through restricted conduct reports.
- **Three classifications.** service_failure / conduct_concern /
  corruption_indicator. The platform records and refers; it never concludes.
  After referral, `record_conduct_outcome` (integrity officers only) records the
  investigators' conclusion and their case reference, once; the summary is PII.
- **Consent before capture.** No citizen row without a privacy-notice version.
  Phone numbers are PII; analytics key on a pseudonymous HMAC `citizen_ref`.
- **Measure visits, not just complaints.** `service_visit` (QR check-in/out)
  gives minutes on site and not-helped rates for everyone, and complaints per
  100 visits for fair comparison.
- **Keep the City's references.** `external_reference` holds Joburg Connect /
  entity ticket / Ombudsman numbers beside ours.

## Citizen Service Performance Index (`index.py`, method CSPI-1.0)

Measures service *performance* as residents experience it (not trust, which
would need a survey). Five dimensions, each a **rate**, never a volume:

| Dimension | Cohort | Success |
|---|---|---|
| Accessibility | visits checked out in period | helped within 60 min on site |
| Responsiveness | incidents whose ack fell **due** in period | acknowledged on time |
| Resolution | incidents whose resolution fell **due** in period | closed on time **and** resident-confirmed |
| Reliability | incidents first reported in period | not a repeat (same asset / facility+subcategory, 90 days), never reopened |
| Experience | resident ratings (feedback + visits) | 4 or 5 of 5 |

- Cohorts by due date, so overdue open cases count as failures.
- Scores shrink toward the city rate (Beta prior, 10 pseudo-observations),
  carry a 90% band and n, and are NULL below n=5.
- Composite = equal-weight mean of ≥3 dimensions; each subject's rank under
  every leave-one-dimension-out weighting is reported.
- Exposure diagnostics beside the score: complaints per 100 visits, incidents
  per 10 000 residents (census), staffing ratio vs rostered counters.
- Door-scan visits (<2 min) are excluded and flagged when they become a pattern.
- Rolls up to facility, ward, region, department. Published as immutable
  `index_snapshot` rows via an audited action; a revised method is a new version.

## Contents

- `pack.py` — 25 object types, 34 links, 23 actions, vocabularies
- `index.py` — the Citizen Service Performance Index
- `functions.py` — the lifecycle actions (all audited through the engine)
- `sweep.py` — deterministic escalation ladder, idempotent per rung
- `queries.py` — KPIs, problem-age backlog, facility visit stats, recurrence
- `pseudonym.py` — citizen refs (`OE_PSEUDONYM_KEY`)
- `tests/municipal_city.py` — a synthetic test city; real instances live in
  each city's product repo
- Tests: `tests/test_municipal_pack.py`, `tests/test_municipal_index.py`

## Open items

- **Write-only filing for conduct reports.** The engine treats creating a row
  as acting on it, so the intake account must hold a row-scope grant on
  `conduct_report`. A true drop-box needs a core change — decide deliberately.
- Channel adapters (WhatsApp Business Platform, SMS, USSD) — not built.
- AI classification: complaints carry `suggested` + `classifier_confidence`;
  the classifier itself is not built. Low confidence → `flag_complaint_for_human`.
- Ingest bindings for City registers (facilities, organogram, Joburg Connect).
- Number prefixes are generic (`C-`, `INC-`); a branded prefix is instance config to add.
