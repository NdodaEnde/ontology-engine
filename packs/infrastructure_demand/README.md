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
in `mechanism/`. Parsing and classification are tuned on the first four real
OR Tambo BOQs (a water-supply scheme, reservoirs, a bulk-water contract and an
off-channel storage dam; three as PDF, one as Excel): 99–100% of lines get a
category, and a hand-checked random sample was about 88% right. The rest is
what the review queue is for.

| Layer | Where | What |
|---|---|---|
| Horizontal | `ontology_engine/` | registry, generator (tables + RLS + PII masking), ingest pipeline, action engine, proposals, audit. **Unchanged** |
| Vertical | `packs/infrastructure_demand/` | object types, links, feeds, the `boq_workbook` adapter, actions, taxonomy, mechanism |
| Instance | the district's deployment | file locations (`install_boq_source` config), users and roles, approved coefficients |

## Files

| File | What |
|---|---|
| `pack.py` | 12 object types (`idm_` tables), 10 links, 3 ingest feeds, 5 actions, `load()`, `install_boq_source()` |
| `adapter.py` | `boq_workbook` adapter: project register (.csv/.xlsx) plus BOQs (.xlsx/.csv/text-layer .pdf), emitted as flat records |
| `functions.py` | the five actions, plus `classify_pending_lines()` (the audited second pass after a `lines` sync) |
| `inputs.py` | the one query the page and `publish_register` both build the register from |
| `console.py`, `demand_page.html` | the **District demand** page in the console (`/demand/`): demand by quarter and stage, review queue, budget check, projects by municipality |
| `mechanism/` | pure logic, no DB: BOQ parsing (`boq.py`; `pdf.py` for PDFs), units, taxonomy loader, classifier, resource derivation, FY phasing, the register (`register.py`) |
| `data/samples/` | three SYNTHETIC BOQ workbooks for the demo (`scripts/demand_demo_seed.py`) |
| `data/taxonomy.yaml` | about 90 categories with patterns, units, attributes and resource coefficients. Versioned (`version:`, now 0.2) |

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
- **The director signs a register, and only the one that was proposed.**
  `publish_register` carries a hash of the inputs the proposer saw. Approval
  recomputes it under the director's name; if a line, project or allocation
  changed in between, nothing is published. It is also refused while any
  line waits for review, and when nothing changed since the last version.
- **A published version never moves.** It keeps the register exactly as
  shown (read back, never recomputed, so a later taxonomy cannot change it),
  the SHA-256 of every BOQ and of the taxonomy file, and one
  `demand_projection` row per line, resource, stage and quarter, so any
  figure in it traces to the BOQ line it came from.
- **The bill decides what kind of line it is; the unit decides what it is.**
  Lines in a Preliminary & General bill only get P&G, provisional or daywork
  categories. A category measured in the line's unit outranks the earliest
  word match, and a `%` line is always a mark-up (its quantity column holds a
  rand base, not 40 000 of anything). A trade sub-heading ("FORMWORK") gives
  context to a terse line ("Outside wall"); a bill name ("2 ML RESERVOIR")
  does not, because it names the structure, not the work.
- **A page header is not a heading.** Some tender templates print the first
  bill's name on every page. The PDF reader uses a page-header section only
  when it changes, and a "TOTAL OF SECTION … CARRIED TO SUMMARY" row ends a bill.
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

### The console page

`/demand/` is listed under Tools in the console. It reads as the signed-in
user (role and row scope) and computes the register on request from the
current classifications. Its buttons write only through the governed path:
Confirm calls `confirm_classification`, Reclassify proposes
`reclassify_line`, and a quantity surveyor who is not the proposer approves
it from the same page. Demand is stacked by stage and never added across
stages.

To see it with synthetic data:

```bash
./.venv/bin/python scripts/demand_demo_seed.py     # its own database, ddi_demo
export DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:54322/ddi_demo
export OE_JWT_SECRET=demo-secret OE_PACKS=packs.infrastructure_demand.functions
./.venv/bin/python -m uvicorn ontology_engine.runtime.app:app --port 8077
# sign in at /console as analyst, qs or director (password demo-password), then open /demand/
```

Client BOQs never go in this repo. The config points at files on the
deployment's storage, and the tests build synthetic workbooks
(`tests/infrastructure_demand_boqs.py`).

## Not built yet

- **Scanned PDFs.** Text-layer PDFs are read locally. A scanned BOQ returns a
  warning and no lines; it needs an OCR / document-extraction step first.
- **Known misclassifications.** The parent clause can outweigh the sub-item
  ("Valves and specials: 600 mm pipe" → valve), and a place word can win over
  the unit ("graves on the pipeline route", in No, → pipe). Ranking the
  sub-item first fixed as many lines as it broke, so these go to review.

- **Comparing versions.** Each version is frozen and listed, but the page
  does not yet show what changed between two of them.
- **Coefficient governance.** Coefficients still come from `taxonomy.yaml`.
  The `coefficient` table (draft → approved) is declared but nothing reads it.
- **Register versions and publishing.** `register_version` is declared, with
  input hashes for reproducibility. There is no publish action yet.
- **Funding allocations, milestones, suppliers.** These are declared with no
  feeds, waiting on the district's MTEF and CSD/CIDB extracts. The budget
  check reads `funding_allocation` rows already; the demo seed writes them
  directly.
- **BOQ supersession.** `doc_status` exists, but a superseding BOQ does not yet
  retire the old document's lines.
- **Ward key (open question).** The PRD links projects to the `municipal`
  pack's `ward`, which is keyed by ward *number*. Ward numbers repeat across a
  district's local municipalities, so this pack stores the MDB ward ID in
  `project.ward_code` and declares no cross-pack link until that is settled.
