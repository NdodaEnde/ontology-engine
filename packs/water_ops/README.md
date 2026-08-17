# water_ops pack — Water / Wastewater Operations

Vertical pack for bulk water and wastewater utilities. First target engagement:
**ERWAT** (19 water care works, Ekurhuleni). Named for the domain, not the
client — the same pack should later serve any water utility.

Concept note: `docs/ERWAT_Concept_Note_2026-07-27.docx` (supersedes the earlier
`docs/ERWAT .docx` draft). Engagement material lives in `/Users/luzuko/ERWAT`.

## Status

Scaffolded (follows the `healthcare` pack shape):

- `pack.py` — declarative registry rows: 13 object types below, 12 links, and
  the `record_lab_result` action. `load(conn)` + generator stands up the tables.
- `functions.py` — `record_lab_result`: resolves the determinand, judges the
  value against discharge limits in the write path. An **exceedance is data** —
  it persists flagged, never refused; only untrustworthy input (unknown
  determinand, unit mismatch) is rejected.
- `validators/` — the moat: `determinands.py` (corpus-then-fuzzy resolver for
  messy lab spellings, same shape as the NAPPI resolver) and `limits.py`
  (General/Special Authorisation limits — **DRAFT, needs process-engineer
  sign-off**; a works' actual Water Use Licence limits load as their own regime).
- Lab-CSV ingest: `install_lab_source` declares `samples` + `results` feeds
  over one export (pack knows what "SampleNo" means; deployment knows the
  path). Results land raw, then `evaluate_lab_result` / a
  `evaluate_pending_results` batch judges each row through the audited action
  engine — unresolvable spellings are reported as the resolver-corpus
  work-queue, never fatal.
- Tests: `tests/test_water_ops_validators.py`, `tests/test_water_ops_pack.py`,
  `tests/test_water_ops_ingest.py` (sync converges, feed-order rejection,
  exceedance flagging, command-centre traversal + exceedance filter).

Not yet built: SCADA/energy ingest, works-specific licence limits (load as
their own regime once the pilot works' WUL is in hand), the command-centre UI
itself (the read API and its queries are proven), an `operator` object type
(in the concept note's entity list, not yet modelled).

## Object types (Phase 1)

- **TreatmentWorks** — one of the 19 plants (natural key: works code)
- **ProcessUnit** — inlet works, PST, biological reactor, clarifier, digester…
- **Asset** — pumps, blowers, motors, instruments (condition, lifecycle)
- **WorkOrder** — maintenance records against assets
- **LabSample / LabResult** — accredited lab water-quality results
- **ComplianceRequirement / ComplianceEvidence** — Green Drop / DWS obligations
- **EnergyReading / ChemicalDose** — operating-cost drivers
- **Discharger** — industrial dischargers and the municipality (distinct
  "customer" entities — flagged in the concept note as an early design decision)
- **Incident / CapitalProject**

## Candidate links

works → units → assets; asset → work orders; unit → lab samples;
works → compliance requirements; discharger → works (inflow); works → energy /
chemical readings.

## Phase 1 scope (8-week pilot, single works)

Ontology for one works + live operational dashboard + command centre v1 +
executive business case. Predictive maintenance, digital twin and the
18-works rollout are Phase 2 — do not scaffold them into the pilot pack.
