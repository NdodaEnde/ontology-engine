# MedicData — Application Portfolio & Pipeline

*Working document for the investor meeting. One horizontal engine, many vertical
applications. Verify the commercial figures (marked ⚑) against your own records
before presenting — they're drawn from each project's own docs.*

---

## The thesis in one line

We built **one horizontal engine** — a registry-plus-generated-tables "ontology"
platform with governed actions, row-level security, and a tamper-evident audit
trail — and each industry becomes a thin **vertical pack** on top of it. The
first client in a vertical pays to build the pack; **every client after that costs
a fraction**, because the engine, the governance, and the audit spine are already
there.

The portfolio below is the pipeline of verticals. Several already exist as working
products; the strategic move is to **consolidate them onto the one engine** so the
marginal cost of the next vertical keeps falling.

---

## Why this isn't a bet — the pattern already generalised

The strongest evidence that the horizontal engine is the right architecture:
**two of these projects independently re-invented it.** Built separately, with no
shared code, both **City Power** and the **Bus Rapid Transit** platform arrived at
the *exact* same spine — a declared ontology, a schema generator that emits the
Postgres tables, row-level security, a **hash-chained append-only audit log**, and
governed actions as the only write path. When two unrelated domains (electricity
revenue protection and municipal transport) converge on the same design, that's
not a coincidence — it's the platform asserting itself. Our job is to make them
all share *one* engine instead of three.

---

## Engine status (the asset everything sits on)

The generic engine is **built and proven** (private repo, 63 automated tests green
under a non-bypassable verification gate). Six core modules:

1. **Ontology registry** — object/property/link/action types as data.
2. **Schema generator** — emits real Postgres tables (typed columns, FKs, indexes),
   risk-gated and fleet-aware (rolls a change across every client database safely).
3. **Object runtime** — registry-driven read API, role-scoped through RLS.
4. **Action engine** — governed writes: validate → approval gate → transaction →
   append-only audit row.
5. **LLM bridge** — actions become model tools, routed through the *same* gate and
   audit as a human (the AIP-equivalent + the POPIA story, fused).
6. **Governance** — RLS, central audit log, PII/sensitivity tagging, proposal store.

Plus a first proven vertical pack — **Healthcare** (NAPPI drug resolver, SA ICD-10
MIT edit rules, SA ID validation, POPIA classification) — demonstrating that a
pack plugs in with zero core changes.

---

## Pipeline at a glance

| # | Application | Sector | Customer | Stage | Commercial signal ⚑ |
|---|-------------|--------|----------|-------|---------------------|
| 1 | **Bus Rapid Transit** (TRT/Rustenburg) | Public transport | Municipal BRT operators | **Live in production** (Rustenburg, 226 vehicles) | Rustenburg running; Tshwane template ready |
| 2 | **Compact (ESG)** | ESG / compliance | UN Global Compact, ESG analysts | Working POC, demoed | UNGC founding-partner terms in scoping (~R2.5M/yr, 3-yr) |
| 3 | **COIDAflow** | Occupational injury claims | Employers / TES firms | Working MVP ~80% | Adcorp (TES) pilot interest |
| 4 | **City Power** (COJ) | Electricity / revenue protection | City of Johannesburg | Reference build (sophisticated) | CoJ revenue-protection concept |
| 5 | **GP Practice Management** | Healthcare | GP practices | Substantial backend + reusable assets | Source of the healthcare moat |
| 6 | **Umoya Health** | Telemedicine | Student accommodation → students | Working prototype | B2B2C (accommodation subscriptions) |
| 7 | **BedFlow SA** | Hospital operations | SA hospital ICUs | MVP ~80% | R3,200/day/bed loss thesis |
| 8 | **Healthcare pack** | Healthcare (horizontal moat) | (shared across 5,6,7) | Built & proven in the engine | — |
| 9 | **Chest X-ray pathology AI** | Healthcare / radiology | Practices, labs | Working inference (demo AUC ~0.78) | screening / triage assist |
| 10 | **Prognosis & survival AI** | Healthcare / clinical analytics | Clinicians, health systems | Working inference, evaluated (C-index ~0.72) | risk stratification |

---

## The applications

### Public sector & utilities

**1 · Bus Rapid Transit — TRT / Rustenburg** &nbsp;·&nbsp; *flagship reference, live*
The most mature asset. An Integrated Command Centre that fuses three legacy
systems (live AVL/GPS, maintenance CMMS, SAGE finance) into one governed
operational + financial backbone. Two components already mirror our engine
exactly: **EIMS** (the semantic runtime — UID identity registry, ontology in YAML,
schema generator, role-based sensitivity masking, hash-chained audit) and
**ERDMP** (a records platform with a 10-slot payment-file lifecycle, SHA-256
hash-chaining, CFO→Legal→CEO approval workflow, ECT-Act-admissible audit).
**Live on Rustenburg Transit (226 vehicles, months of production data); Tshwane
is a frozen, plug-and-play template.** Objects: vehicle, route, trip, driver,
shift, inspection, defect, work order, incident, supplier, purchase order,
document. Vertical capability: geospatial route topology + time-series telemetry
(TimescaleDB). **This is the proof the model works in production.**

**4 · City Power — COJ revenue protection** &nbsp;·&nbsp; *sophisticated reference build*
A read-only "loss register" that reconciles billing, network, and smart-meter
feeds to quantify non-technical losses (theft, illegal connections, meter
tampering) at each transformer, in defensible ZAR, with an immutable hash-chained
audit so the number survives audit scrutiny. Independently built on the same
registry+generator+RLS+audit spine as our engine — plus an energy-balance engine,
probabilistic identity resolution, and a case lifecycle (identify → quantify →
regularise → recover). Vertical capability: geospatial topology, time-series meter
readings, energy-balance physics. The defensible "moat" logic (resolution, loss
quantification) is exactly what a vertical pack should hold.

### Compliance, claims & ESG

**2 · Compact — ESG assessment** &nbsp;·&nbsp; *working POC, strong commercial signal*
AI-assisted ESG assessment: auto-fills the UN Global Compact "Communication on
Progress" questionnaire (72 questions) from a company's sustainability reports,
with every answer pinned to a verbatim, page-cited quote — turning a 3–6 hour
manual review into verification. Maps to GRI/IFRS-S2/TCFD/CDP/SASB. Working code
(scrape → extract → assess → research), 121 JSE companies in the corpus, demoed to
UNGC, **founding-partner commercial terms in scoping ⚑**. ESG is an
audit/governance-obsessed buyer — *the* ideal fit for an append-only, fully-audited
engine. Objects: company, report, assessment, submission, pillar score, benchmark,
evidence citation. Vertical capability: emissions factor library, document/evidence
grounding, assurance workflow.

**3 · COIDAflow — occupational injury claims** &nbsp;·&nbsp; *working MVP ~80%*
Multi-tenant SaaS that digitises the COIDA workplace-injury claim lifecycle
(incident → WCL2/4/5/6 forms → Compensation Fund submission → treatment → wage
reimbursement → closure) for employers, especially TES firms. Already engine-shaped:
13 migrations with full RLS, composite FKs enforcing tenant isolation, a
**hash-chained append-only audit**, a **17-state claim machine** with role gates
(branch_clerk vs claims_admin), and audit-pack generation for regulators. Stack:
FastAPI + Postgres + Next.js. Vertical moat: the curated WCL form-schema library,
the SA occupational ICD-10 subset, CompEasy portal automation (the Fund has no
API), and payroll-feed wage reconciliation. Adcorp (TES) is the early target ⚑.

### Healthcare cluster (shares one moat)

These three share patient/clinical objects and the **healthcare pack** (NAPPI,
ICD-10/MIT, SA ID, POPIA) we already built — the clearest example of the
"build-the-moat-once" payoff.

**5 · GP Practice Management** &nbsp;·&nbsp; *substantial backend; source of the moat*
The original GP practice system — patient records, clinical coding, NAPPI/ICD-10
lookups, a structured patient schema, and a knowledge-base compiler. It's where
the **healthcare pack's reference assets came from** (NAPPI catalogue, SA ICD-10
standards, patient PII schema). Objects: patient, diagnosis, medication,
prescription, vitals, investigation, progress note.

**6 · Umoya Health — telemedicine** &nbsp;·&nbsp; *working prototype*
B2B2C telehealth: student-accommodation providers subscribe so students get remote
consultations (video/phone/async) with a clinician network — including chronic-care
plans, vitals logging with threshold alerts, e-prescribing (NAPPI), and specialist
referral routing. Full schema with RLS + append-only audit, FastAPI + Supabase +
React, Daily.co video, Whisper voice transcription. Reuses the same patient/clinical
objects as GP and BedFlow — differentiated by multi-clinician matching, async
messaging, and referral dispatch.

**7 · BedFlow SA — ICU bed management** &nbsp;·&nbsp; *MVP ~80%*
Real-time hospital ICU bed-status tracking, quantifying the revenue lost to slow
discharge→clean→admit turnover (~R3,200/day/bed). Cleanly ontology-shaped: bed
status is an **8-state semantic ontology** (productive/available/problem flags as
data), current state is **derived from an immutable append-only event log**, and a
state machine governs transitions — the Foundry pattern done right. Schema + API +
MQTT ingest working; Next.js frontend scaffolded. Objects: ward, bed, bed-status
event, problem-bed/ward-summary views.

---

### Clinical AI — model-backed governed actions

Two trained-model modules that show the engine governs **AI inference**, not just
CRUD and workflow — the LLM bridge generalised to *any* model. A prediction is a
validated, **audited, RLS-scoped write** against a patient/study object, run
through the same approval-and-audit path as a human action.

**9 · Chest X-ray pathology AI** &nbsp;·&nbsp; *working inference* &nbsp;(in `groundtruth-clean-gp`)
DenseNet121 over the NIH 14-pathology chest-X-ray set — per-pathology
probabilities plus **GradCAM explainability heatmaps** and a radiologist sign-off
step (positioned as screening/triage assist, not autonomous diagnosis). Demo AUC
~0.78. Tellingly, it *already* logs every prediction to an append-only
`ml_predictions` table with tenant RLS and an `ml.xray_analysis` audit event —
the governed-action pattern, independently built yet again. Vertical-specific:
model weights, DICOM/image handling, the radiology label set.

**10 · Prognosis & survival prediction** &nbsp;·&nbsp; *working inference, evaluated* &nbsp;(`AI Medical/prognosis_platform`)
Disease-outcome and survival modelling — mortality risk, time-to-event survival
curves, and risk stratification using Cox proportional-hazards, random survival
forests, and gradient boosting, validated on the PBC and NHANES cohorts (Harrell
C-index ~0.72). FastAPI + Next.js, 34 tests green. Slots in as a
`predict_prognosis` governed action: run the model → write an audited prognosis
record against the patient. Vertical-specific: the clinical feature set, the
cohort/label (event/time) semantics, and the tuned model.

Together these make the LLM bridge a general **model bridge** — radiology CV and
survival models route through the *same* validation → approval → audit path as a
human. For a regulated buyer, "every AI prediction is logged, explained, and
access-controlled" is the entire trust story.

---

## What's shared vs what's the moat

This is the slide that explains the economics.

**Shared spine (built once, reused by every vertical — our engine):**
identity registry · schema generator → real Postgres tables · row-level security ·
**append-only, hash-chained audit** · governed actions + approval gates ·
PII/sensitivity classification · (optionally) the LLM bridge.

**Per-vertical moat (the only part each new client pays to build):**

| Vertical | The moat (domain data + rules that are hard to copy) |
|----------|------------------------------------------------------|
| Healthcare (GP/Telemedicine/BedFlow) | NAPPI resolver, SA ICD-10 MIT edits, SA ID, POPIA classification |
| COIDA | WCL form-schema library, occupational ICD-10 subset, Fund (CompEasy) automation, wage reconciliation |
| ESG | CoP/GRI/IFRS-S2 question mappings, emissions factor library, evidence grounding |
| City Power | energy-balance physics, probabilistic meter↔transformer resolution, loss quantification |
| Bus Rapid Transit | route/geo topology, telemetry ingest, fare/payment reconciliation, maintenance rules |
| Clinical AI (X-ray, prognosis) | trained model weights, clinical feature sets, label/cohort ontologies, explainability (GradCAM/SHAP) |

Every row in that right-hand column is defensible domain knowledge. Every row in
the spine above it is **already built**. That ratio is the business.

---

## Maturity & commercial summary

- **Already in production:** Bus Rapid Transit (Rustenburg, 226 vehicles) — the
  flagship proof.
- **Working code, near-MVP, commercial signal:** ESG/Compact (UNGC terms in
  scoping ⚑), COIDAflow (Adcorp/TES ⚑), Umoya Health, BedFlow SA.
- **Sophisticated reference builds:** City Power, GP Practice Management.
- **The engine itself:** built, tested, and proven with a first vertical pack.

Two independent teams converging on this architecture, plus one live production
deployment, plus a near-signed ESG anchor customer — across utilities, transport,
healthcare, occupational compensation, and ESG — plus two clinical-AI models that
prove the engine governs AI inference too. That's the pipeline: **one engine,
five sectors, ten applications (eight platforms + two clinical-AI models).**

---

## What we're raising to do

Consolidate these verticals onto the single engine, harden it for production
(hosted deployment, the governance upgrades the live builds already proved out —
hash-chained audit and declared immutability into core), and convert the two
warm commercial signals (ESG anchor, COIDA/TES pilot) into paying anchor clients
that fund the next packs. Each conversion lowers the cost of the one after it.

*— Compiled from the project repositories under `/Users/luzuko`. Figures marked ⚑
are from project docs and should be confirmed before the meeting.*
