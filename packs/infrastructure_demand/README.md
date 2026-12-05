# infrastructure_demand pack — district capital-pipeline demand

Vertical pack for district municipalities. It turns a district's project
register and the bills of quantities (BOQs) behind it into a register of what
the pipeline will need to buy, hire and employ: by resource, place, quarter and
stage. First target: **OR Tambo District Municipality** (Eastern Cape). The pack
is named for the domain, not the client, so another district is a new instance,
not a new pack.

Status: **scaffold.** Intake, classification and governance work end to end
against synthetic BOQs. Resource derivation and phasing exist as tested
mechanism but are not yet written to the database (see *Not built yet*).
Specified by the DDI PRD; prototyped standalone as `ddi`, whose logic now lives
in `mechanism/`.

| Layer | Where | What |
|---|---|---|
| Horizontal | `ontology_engine/` | registry, generator (tables + RLS + PII masking), ingest pipeline, action engine, proposals, audit. **Unchanged** |
| Vertical | `packs/infrastructure_demand/` | object types, links, feeds, the `boq_workbook` adapter, actions, taxonomy, mechanism |
| Instance | the district's deployment | file locations (`install_boq_source` config), users and roles, approved coefficients |

## Files

| File | What |
|---|---|
| `pack.py` | 12 object types (`idm_` tables), 10 links, 3 ingest feeds, 4 actions, `load()`, `install_boq_source()` |
| `adapter.py` | `boq_workbook` adapter: project register (.csv/.xlsx) plus BOQ workbooks, emitted as flat records |
| `functions.py` | the four actions, plus `classify_pending_lines()` (the audited second pass after a `lines` sync) |
| `mechanism/` | pure logic, no DB: BOQ parsing, units, taxonomy loader, classifier, resource derivation, FY phasing |
| `data/taxonomy.yaml` | about 70 categories with patterns, units, attributes and resource coefficients. Versioned (`version:`) |

## Design decisions the tests pin

- **Core is unchanged.** BOQs need their own adapter because a BOQ is not a
  table, but adapters register by name, so the adapter lives in the pack.
  Mapping, coercion, upsert, links, rejects and dry-run are core's pipeline.
- **A document's identity is its content.** `boq_document` is keyed by the
  file's SHA-256 and a line by file + sheet + row, the only reference an
  official can open and check ("Bill 1, row 7"). A re-sent intake converges.
- **No demand without a project.** A BOQ whose `project_ref` the register does
  not know is rejected with a reason, and so are its lines. A project with no
  municipality code still lands, so the gap shows up in the dry-run.
- **Classification is an action, not a batch update.** One audited invocation
  per line, keyed by taxonomy version, so every figure traces back to a run, a
  rule set and, where one decided, a person.
- **A human decision outranks a re-run.** `confirmed` and `overridden` rows are
  never re-classified by the rules, including after a taxonomy release.
- **Changing what a line *is* takes a qualified second person.**
  `reclassify_line` is gated: a `quantity_surveyor` who is not the proposer
  approves it. The category is an enum from the taxonomy, so neither a person
  nor an LLM tool call can name a category that does not exist.
- **Stages only move forward, and the director signs.** `advance_project_stage`
  is gated on `infrastructure_director` and re-checked at approval, so two
  racing proposals cannot both land. Stages are never summed together.
- **Supplier contacts are personal data.** `contact_*` is masked from
  `app_read`.

## Usage

```python
import packs.infrastructure_demand.functions  # registers the actions
from packs.infrastructure_demand import pack
from packs.infrastructure_demand.functions import classify_pending_lines
from ontology_engine.ingest import sync

pack.load(conn); apply_plan(conn, build_plan(conn))
pack.install_boq_source(conn, "ortdm_boqs", {
    "projects": "/secure/intake/project_register.xlsx",
    "documents": [{"path": "/secure/intake/W-001_boq.xlsx", "project_ref": "W-001"}],
})
for feed in ("projects", "documents", "lines"):      # this order: each links to the one before
    sync(conn, "ortdm_boqs", feed, dry_run=True)     # first run at a client: dry-run
classify_pending_lines(conn, "classifier.bot")
```

Client BOQs never go in this repo. The config points at files on the
deployment's storage, and the tests build synthetic workbooks
(`tests/infrastructure_demand_boqs.py`).

## Not built yet

- **Demand projection.** `demand_projection` and `resource` tables exist, and
  `mechanism/derive.py` and `phasing.py` are tested, but no action yet writes
  projections from confirmed classifications.
- **Coefficient governance.** Coefficients still come from `taxonomy.yaml`.
  The `coefficient` table (draft → approved) is declared but nothing reads it.
- **Register versions and publishing.** `register_version` is declared, with
  input hashes for reproducibility. There is no publish action yet.
- **Funding allocations, milestones, suppliers.** These are declared with no
  feeds, waiting on the district's MTEF and CSD/CIDB extracts.
- **BOQ supersession.** `doc_status` exists, but a superseding BOQ does not yet
  retire the old document's lines.
- **Ward key (open question).** The PRD links projects to the `municipal`
  pack's `ward`, which is keyed by ward *number*. Ward numbers repeat across a
  district's local municipalities, so this pack stores the MDB ward ID in
  `project.ward_code` and declares no cross-pack link until that is settled.
