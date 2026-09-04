# Ask the Platform

**Progno Labs** · Concept & architecture · v0.5 · September 2026
**Status:** concept document, shared as a web page (`design/Ask the Platform.html`, republished 2026-09-04 with the two QA fixes: pen test timing, connector library). Markdown transcription for the repo. The page's own header still reads "Version 0.1"; bump it on the next republish. See `README.md` in this folder for status and QA flags.

---

One enterprise platform at the centre of every process a telecom operator runs — starting on a new hire's first day, and growing until it sits inside engineering, network operations, product, finance and go-to-market.

Prepared by **Luzuko Ndzuta, Progno Labs (Pty) Ltd** · Illustrative target **Vodacom-class operator** · Version **0.1 · September 2026** (page header; content is the v0.5 revision)

## A single place to ask, and a single place that acts

Most large companies answer questions with a wiki, a colleague, or a ticket queue. We propose replacing that pattern with a platform every employee asks first — and that, over time, does the work itself: onboards people, grants access, files expenses, triages incidents, aggregates customer feedback and proposes what to build next.

The platform is not a chatbot bolted onto documents. It is built on Progno Labs' enterprise ontology engine: a live model of the company's real objects (people, sites, systems, tickets, customers, products), the actions allowed on them, who may approve those actions, and a permanent audit of everything that happened. Answers come from the model, and actions go through it. That is what lets the same platform be trusted on day one for "where is the office?" and in year two for "roll back the change that caused this outage."

We suggest a Vodacom-class operator as the first target because the pain and the payoff are both large: eight markets, hundreds of millions of customers, a fintech business the size of a bank, and a workforce spread across engineering, network operations, retail, customer care and finance — each with its own tools and tribal knowledge.

## Why a telecom operator, why now

Vodacom Group reported 237.3 million customers across eight African markets for the year to March 2026, with group service revenue of R133.6 billion and 103 million financial-services customers. Its Vision 2030 targets were raised, not trimmed. An organisation growing at that pace hires, moves and reorganises people constantly, and every one of those moves triggers the same questions and the same access requests.

In late 2025 Vodacom signed a multi-year collaboration with Google Cloud covering data modernisation on BigQuery, AI-powered customer care on Gemini and Vertex AI, network optimisation and fraud prevention. That is the right foundation, and it is customer-facing. The gap it leaves is the inside of the company: the employee-facing, cross-functional layer where knowledge and process actually live. This proposal fills that gap and runs on the same cloud foundation rather than against it.

**The test we set ourselves.** A new network engineer in Polokwane, a product manager in Cape Town, and a finance analyst in Dar es Salaam should each be able to open one interface, ask a question in their own words, and get an answer grounded in *their* company's data — or have the task done — without knowing which of the company's forty systems holds the answer.

## It begins on a new hire's first day

Onboarding is the wedge because it is where the "search the wiki, ask a coworker" habit is formed. If the platform is the first thing a new hire is taught to ask, it becomes the default for their whole tenure. The early questions are mundane, which is the point: they build trust cheaply.

**New hire:** Where's the office? What's the address for my Uber?

**Platform:** You're assigned to Vodacom Corporate Park, 082 Vodacom Boulevard, Midrand. Your access card is ready at reception from 08:00. Your team sits in Building C, 3rd floor — I've added the floor map to your onboarding checklist.

**New hire:** Where's the codebase for the app I'm joining, and how do I get access?

**Platform:** Your team owns the *myvodacom-mobile* repositories on GitLab. Access requires your manager's approval — I've raised the request (ACC-48112) and Thandi has it in her queue. You'll also need the developer VPN profile; I've queued that behind the same approval.

**New hire:** I travelled to the Durban site last week. How do I file the expense?

**Platform:** Upload the receipts here and I'll create the SAP Concur claim against cost centre 4410 (Network Field Ops). Mileage is reimbursed at the SARS rate; anything over R2 500 needs a second approver, which I'll route automatically.

Notice what the third answer does that a wiki cannot: it knows the person, the team, the manager, the policy threshold and the system of record, and it *acts* — creating a proposal, routing it for approval, and leaving a record. The details in this exchange are illustrative; the shape is the product.

From there the platform stops being an onboarding tool and becomes the operating fabric. The same object model that knows "who is on which team and who approves what" is exactly what is needed to triage an incident, route customer feedback to the right product owner, or prepare a go-to-market brief.

## At the centre of every function

Below is what "at the centre" means concretely for an operator. Each row is a capability the platform provides once the relevant systems are connected; the phase column says when it arrives in the rollout described later.

| Function | What people ask or need done | What the platform does | Phase |
|----|----|----|----|
| People & onboarding | Where do I sit, who is my buddy, what's my leave balance, how do I enrol dependants on medical aid, what training is mandatory this month? | Personalised answers from HR, facilities and learning systems; a living onboarding checklist that opens tickets and access requests on the hire's behalf. | 0 |
| IT & access | Get me into the repo, the VPN, the BSS test environment, Jira project X. | Raises access proposals with the correct approver, tracks them, and revokes on role change or exit. Joiner–mover–leaver becomes a workflow on the ontology, not an email chain. | 0–1 |
| Finance & admin | File this expense, book travel to Maputo, who approves a PO over R500k in my cost centre? | Drafts and routes claims and requisitions with policy applied; answers policy questions with the actual threshold that applies to *this* person. | 1 |
| Engineering (SDLC) | Which service owns this API, who reviewed the last change, is this release blocked, what changed in prod today? | Connects repositories, CI/CD, ticketing and change management into one model; answers questions across them and prepares release notes, review summaries and change records. | 1 |
| Network & incidents | Sites down in Limpopo — what changed, who's on call, has this happened before? | Triage: correlates alarms, recent changes, on-call rosters and past incidents; proposes a first action and pages the right engineer. Every proposal is approved by a human before it touches the network. | 2 |
| Customer ops & product | What are customers complaining about this week, by market, by product? What should we build next? | Aggregates care transcripts, app reviews, NPS verbatims and social mentions into themed feedback attached to real product objects; generates ranked product ideas with the evidence behind each. | 2 |
| Fintech & compliance | Is this M-Pesa / VodaPay change within the regulatory sandbox? What KYC rule applies in Tanzania? | Answers from the policy corpus with jurisdiction applied; attaches compliance checks to product changes as required approvals. | 2–3 |
| Marketing & GTM | Draft the Q3 prepaid campaign brief for Mozambique; what did the last one return? | Pulls performance from the data warehouse, brand guidelines from the DAM and market context from the ontology; drafts the brief and routes it for sign-off. | 3 |
| Design | Where's the current design system, which screens use the old checkout, who owns them? | Design assets, components and their consuming products are objects too — so questions of ownership and impact are answerable. | 3 |

## Why an ontology, not a chatbot over documents

A retrieval chatbot answers "how do I file an expense?" with a paragraph from the policy PDF. Useful, and every vendor will sell one. It cannot tell you *your* cost centre, cannot know that your claim needs a second approver, cannot file it, and cannot prove afterwards what it did. As soon as the question moves from "how does the company work?" to "do this for me," documents are the wrong substrate.

The Progno Labs engine models the company as objects with typed relationships and permitted actions. An *Employee* reports to a *Manager*, belongs to a *Team*, holds *Roles*, sits at a *Site*, and is authorised on *Systems*. A *Site* hosts *Network Elements* that raise *Alarms* that become *Incidents* that are handled by *On-call Rotations*. An *Expense Claim* is an action on an Employee with a Cost Centre, governed by a Policy that names its Approvers. The AI layer sits on top of this model: it retrieves from it, reasons over it, and — crucially — acts only through it.

Our internal doctrine, The Canon, organises the platform around six pillars. In this product they map as follows.

- **Enterprise Ontology** — The typed model of people, places, systems, products, customers and the actions allowed on each.

- **Enterprise Memory** — Every document, ticket, transcript and decision, attached to the object it is about — so knowledge accrues rather than evaporates.

- **Operational Intelligence** — Live state: who is where, what is down, what is waiting for whom.

- **Decision Intelligence** — Ranked options with evidence: which incident to work first, which product idea to fund.

- **Digital Twins** — The network, the org and the product estate as navigable models, not spreadsheets.

- **AI** — Agents that answer, draft, triage and propose — always inside the permissions and audit of the layers below.

The Canon is the enduring doctrine; a telecom *Playbook* — the specific object types, integrations and policies of an operator — is what gets built and refined on each engagement. That split is what lets the same engine serve a hospital group, a metro transit agency and a mobile operator without becoming three products.

## How it is put together

Reading top to bottom: people and systems ask through surfaces; agents answer from the ontology; anything that changes a system of record is a governed action. (The rendered diagram is in `design/Ask the Platform.html`.)

| Layer | What sits there |
|---|---|
| Surfaces | Chat & web app (ask, approve, track) · Teams / Slack / mobile · Dashboards (onboarding, incidents, feedback) · API (other systems ask too) |
| AI agents | Answer · Onboard · Triage · Aggregate feedback · Propose ideas · Draft. Retrieve from the ontology and memory; propose actions; never execute directly. Models: Gemini on Vertex AI (existing estate) or any hosted / in-country model. |
| Action & governance | Proposal → approval → committed · Proposer ≠ approver · Audit row per affected object · Tiered risk per workflow. Every change to a system of record passes through here, whether a person or an agent proposed it. |
| Enterprise ontology & memory | Employees · Teams · Sites · Systems · Repos · Incidents · Customers · Products · Policies · Documents. Typed objects and relationships; documents and decisions attached to the objects they concern. One database per client. |
| Systems of record (read, and write via approved actions) | HR (Workday / SAP SuccessFactors) · ITSM (ServiceNow, IAM, Concur) · Engineering (GitLab, CI, Jira) · OSS/BSS · NOC alarms · BigQuery |

Vendor names are examples of what a Vodacom-class estate typically contains.

### Design decisions that matter to a buyer

**Agents propose; the platform commits.** An AI agent never writes to HR, IAM, the network or the ledger directly. It creates a proposal on the relevant object, the proposal moves through an approval state machine, and only a committed proposal is executed. The proposer can never be the approver, and that rule is enforced centrally, not per integration. For low-risk workflows (add a new hire to the floor plan) approval can be automatic; for high-risk ones (change a production configuration) it is always a named human. Risk tier is assigned per object *and* workflow, so the same Site object can be read freely but changed only under change control.

**It defers to existing controls; it never becomes one.** In a large organisation the platform is not the system of record for who may approve what. It reads the approval map, the segregation-of-duties rules and the access policies from the systems that already own them — IAM, GRC, the HR system, change management — and routes to them. Authority stays where the risk function already governs it; the platform is a consumer of that authority, never its source. This is deliberate: a vendor system that *holds* approval limits or information barriers is classified as a high-risk supplier and the evaluation that follows is where most enterprise deals stall, regardless of the software. A platform that follows controls the organisation already trusts is a materially lighter conversation with the risk department, and it is the true description of the architecture.

**Everything is auditable to the object.** Every action writes one audit row per affected object, all sharing an invocation identifier. When an auditor, a regulator or an incident review asks "what did the platform do, and on whose authority?", the answer is a query, not an investigation.

**One database per client.** The operator's ontology and memory live in their own database, deployable in their own cloud tenancy and region. For a group operating in eight jurisdictions this also allows a per-market split where data-residency rules require it.

**Model-agnostic, foundation-friendly.** The AI layer calls a model through one interface. A Vodacom-class operator that has standardised on Gemini and Vertex AI uses that; a market that needs in-country inference uses a hosted open model. The ontology, the governance and the audit are unchanged either way — and they are where the value is.

**Integrations are read-first.** Phase 0 connects systems read-only and earns trust by answering well. Write access is added one workflow at a time, each with its own risk tier and approvers, so the blast radius of any single integration is bounded.

## Phased, and useful at every phase

The rollout is ordered so that each phase is valuable on its own and produces the objects the next phase needs. Onboarding builds the people-and-access model; engineering adds systems and changes; operations adds sites, alarms and incidents; the remaining functions ride on all of it.

| Phase | Focus | Connected | Outcome the sponsor can see |
|---|---|---|---|
| 0 · Onboarding ~90 days | New hires and movers in one business unit (suggest Technology). Ask-anything for people, place, policy and access. | HR, IAM/directory, ITSM, facilities, the wiki and policy corpus (read); access requests (write, approved). | Time-to-productive measured for every hire; access requests raised on day one instead of week two; a first cohort that never learned to "ask a coworker." |
| 1 · Engineering & finance + 4–6 months | The SDLC: code, changes, releases, ownership. Expenses and requisitions. | GitLab/GitHub, CI/CD, Jira, change management, Concur/SAP (write, approved). | Ownership questions answered instantly; release and change records drafted by the platform; expense cycle time down. |
| 2 · Operations & product + 6–9 months | Incident triage across the network estate. Customer feedback aggregation and product ideation. | NOC alarms, OSS/BSS, on-call rosters, care transcripts, app-store and social feeds, BigQuery. | Mean time to acknowledge and to identify probable cause reduced; a weekly ranked feedback digest per product with evidence; a product-idea pipeline with provenance. |
| 3 · Every function + 6 months | Marketing, GTM, design, fintech compliance, legal. | Data warehouse, DAM, CRM, regulatory corpus per market. | Briefs, campaign post-mortems and compliance checks produced through the same ask-and-approve loop; the platform is the default first stop company-wide. |


The engagement model follows the Canon/Playbook split: the engine and its governance are stable; the telecom Playbook — object types, integrations, policies and approval maps — is co-authored with the operator during Phase 0 and extended each phase.

## Governance, privacy and regulation

An employee-facing platform holds personal information about every employee and, through customer-feedback and fintech workflows, about customers. The design treats this as a first-class constraint rather than a compliance afterthought.

- **POPIA by construction.** Row-level security is enforced in the ontology, so an answer never contains an object the asker is not authorised to see. Purpose limitation is modelled: a care transcript attached to a Product object for feedback analysis is not visible to an expense workflow. The engine's row-level security and South African identity validation carry over from its healthcare origins, where the same constraints are stricter still.
- **Residency and sovereignty.** Database-per-client deployment allows the ontology to run in the operator's own tenancy, and per-market instances where a regulator requires local residency. Model inference can be pinned to region or to in-country capacity.
- **Sector regulation.** Network-affecting actions live under change control with named approvers; fintech workflows carry jurisdiction-specific KYC and sandbox rules as modelled policies, so a proposed product change surfaces its regulatory approvals automatically rather than relying on someone remembering to ask.
- **Explainability.** Every answer cites the objects and documents it drew on; every action shows its proposal, its approver and its audit trail. Nothing the platform does is unexplainable after the fact.
- **Human authority.** Agents are advisory until a workflow is explicitly tiered for automatic approval, and high-risk tiers can never be automated. The proposer-not-approver rule applies to agents exactly as to people.
- **Supplier risk, answered before it is asked.** The security and vendor-risk pack is part of the product, not an afterthought: the architecture and data-flow document, a POPIA data-protection impact assessment and a business-continuity statement are prepared before discovery; an independent penetration test is commissioned against the client's own deployment before go-live, so the report describes the system they will actually run; SOC 2 / ISO 27001 are on the roadmap. No model is trained on client data; the platform's knowledge of the organisation is configuration and records in the client's own database.

## How value is measured

We deliberately avoid quoting savings figures before a baseline exists. Each phase instead names the measures it will move and captures the baseline in its first fortnight, so the business case is built on the operator's own numbers.

| Phase | Measures | Baseline source |
|----|----|----|
| 0 | Days from start date to full system access; onboarding questions answered without a ticket or a colleague; new-hire satisfaction at 30 and 90 days. | ITSM ticket timestamps, IAM logs, HR pulse survey. |
| 1 | Time to answer ownership and change questions; release documentation effort; expense-claim cycle time and rework rate. | Engineering survey, Jira/GitLab timestamps, Concur data. |
| 2 | Incident time-to-acknowledge and time-to-probable-cause; repeat-incident rate; share of customer feedback themed and routed within 24 hours; product ideas with traceable evidence. | NOC/ITSM incident records, care and feedback systems. |
| 3 | Share of employees whose first stop is the platform; brief and compliance-check turnaround; audit findings related to undocumented actions. | Platform analytics, function-level surveys, internal audit. |

Beyond the measured items, the strategic return is the accumulation itself: after two years the operator owns a governed, queryable model of how it actually works — its people, systems, incidents, customers and decisions — which no document repository, however well indexed, can become.

## The same platform in other industries

Nothing in the engine is specific to a telecom operator. The ontology, the proposal-to-commit state machine, the proposer-not-approver rule, per-object audit, one-database-per-client and row-level security are the same in every deployment. What changes is the Playbook: the object types, the systems of record, the policies and the approval map. Onboarding is the wedge everywhere, because every organisation hires people who need to know where things are and how to get access to them.

The table shows what stays and what changes across five industries. The last two columns matter most to a buyer: how far the platform is permitted to *act*, and which rules the governance layer has to enforce.

| Industry | Playbook objects | Systems of record | Where the platform is allowed to act | Rules the governance layer enforces |
|----|----|----|----|----|
| Telecom operator | Sites, network elements, alarms, incidents, on-call rotations, products, customers, campaigns | HR, IAM, ITSM, GitLab/CI, OSS/BSS, NOC, data warehouse | Access requests, expenses, change records, incident first actions — production network changes always under named human approval | POPIA, RICA, ICASA licence conditions, change control, per-market fintech KYC |
| Retail / commercial bank | Accounts, customers, products, branches, cases, controls, policies | Core banking, CRM, case management, GRC, HR, IAM | Onboarding and access, case routing, policy answers, drafting credit and compliance memos — never account or ledger changes | FAIS, FICA/KYC, Prudential Authority reporting, conduct rules, segregation of duties |
| Hedge fund / asset manager | Funds, portfolios, positions, counterparties, research notes, trade orders, restricted lists, compliance rules | OMS/EMS, portfolio accounting, market data (Bloomberg/Refinitiv), research management, compliance platform | Research retrieval and institutional memory ("what did we know, when, who decided"), pre-trade rule answers, drafting orders and memos — orders are never committed by the platform | Information barriers and MNPI, restricted and watch lists, side-by-side management of vehicles, FSCA/SEC/FCA record-keeping, in-tenancy inference |
| Hospital group | Patients, episodes, theatres, clinicians, devices, claims, tariffs (NAPPI/ICD-10) | HIS/EMR, theatre scheduling, billing, medical-aid claims, HR, procurement | Rostering and theatre-list proposals, claims preparation, procurement requests — clinical orders never | POPIA special-category data, HPCSA scope, medical-aid rules, consent and purpose limitation |
| Utility / grid operator | Assets, substations, feeders, outages, work orders, crews, meters, customers | SCADA/OMS, EAM/work management, GIS, billing, HR, IAM | Work-order creation, crew dispatch proposals, outage communications — switching operations always under operator authority | NERSA licence conditions, OHS, grid code, asset-protection rules, customer data protection |

Two things this comparison makes visible. First, the risk ceiling differs by industry: a telecom will let the platform raise an access ticket on day one and a change record within months, while a fund or a hospital will keep the highest-risk actions permanently human. The tiering model handles that as configuration, not architecture, and the value story shifts accordingly — toward memory, evidence and compliance where automation is off the table. Second, the governance layer *is* the product in regulated finance: information barriers have to hold even through aggregated answers, and buyers will want them tested and deployed inside their own perimeter. Both are already how the engine is built; the Playbook is where they are configured.

## Plug-and-play for a fund

A fifteen-person hedge fund cannot spare a week to feed a platform its policies and procedures. It should not have to. The small-firm edition connects to the systems the fund already runs, reads the policies that already exist, proposes its own understanding of the firm, and asks the owner to confirm a short list. Setup is a review, not an authoring exercise.

### Day one

- **Step 1 · 10 min — Sign in.** Connect Microsoft 365 or Google Workspace. The platform pulls people, roles, groups, calendars and the document estate — it now knows who reports to whom, who sits on which desk, and where the compliance manual lives.

- **Step 2 · automatic — Read the policies.** The compliance manual, expense policy, personal-account-dealing and trading policies, the onboarding checklist and the offering documents are read and extracted into structured rules: thresholds, approvers, restricted-list logic, record-keeping duties.

- **Step 3 · one sign-in each — Connect the stack.** Slack or Teams, the OMS/EMS, the administrator's portal, market data, the research library and the compliance platform, each through a standard connector. Small funds run on a well-known stack, so a connector built for the first fund serves the next; the library is built out starting with the systems the design-partner fund actually runs.

- **Step 4 · ~1 hour — Confirm.** The owner or COO reviews "here is what I think your rules are" — typically twenty to thirty items — and confirms or corrects each. That is the only work on the firm's side. The platform is live when the list is done.

From then on it infers rules and asks. The first time an expense is approved, a research note is circulated, or a new broker is set up, the platform notices the path that was taken and proposes it as a rule — "expenses over R5 000 went to the COO three times; make that the rule?" — which the owner confirms or dismisses. To be precise about what that is: a confirmed rule is a line of configuration stored in the firm's own database. No model is trained on the firm's behaviour or documents, ever; nothing about the firm lives in any model. A firm that never touches the defaults still has a working platform; effort scales with how unusual the firm is, not with how large the platform is.

### What is inferred, what is confirmed

Almost everything can be inferred safely. A small set of things must never be guessed and then quietly enforced — a regulator would not accept an inferred information barrier, and neither should the owner. Those go on the confirmation list, always.

#### Inferred from what already exists

- Org structure, desks, reporting lines, seating and office details
- Where documents live and which is the current version of each policy
- Expense categories, thresholds and the usual approver, from the policy and observed approvals
- Standard fund objects — funds, portfolios, positions, counterparties, research notes — from the OMS and administrator feeds
- Onboarding checklist items and the systems a new joiner in each role needs
- Record-keeping and reporting duties named in the licence conditions

#### Confirmed by the owner or COO

- Approval limits: who may approve what, above which size
- Information barriers and restricted or watch lists — who is walled off from what
- Which actions the platform may ever take without a person, and which it may only draft
- Who is the compliance officer of record, and who deputises
- Anything the extracted policies contradict each other on

### What the platform does for a fund — and what it is not

The standard fund setup — funds, portfolios, positions, counterparties, research notes, restricted lists — is the platform's *vocabulary*: the objects it understands so that it can answer questions about them and route work to the right place. It is not a portfolio-analytics or risk engine, and it does not replace Bloomberg PORT, the risk system or the administrator's reporting. It knows what a position is so that it can tell a new analyst where the position data lives, answer "what is our exposure to this name?" off the OMS and administrator feeds, and attach a research note to the right security. Simple aggregations — by counterparty, sector, fund — it does itself; VaR, factor models and optimisation stay in the firm's existing tools, and the platform becomes the layer that makes those tools askable in plain language, with sources attached.

The onboarding wedge is the same: a new analyst asks where the research library is, how to get market-data entitlements, what the PA-dealing rule is, how to file an expense — and gets an answer for *this* firm, with the access request already raised. The centre of gravity then shifts to memory and evidence rather than automation: what did we know about a name, when, and who decided; which positions are exposed to a given move; what the pre-trade rules are for a security; a first draft of the compliance-committee pack or the investor letter, with its sources attached. The platform drafts orders, memos and filings; it never commits a trade. The highest-risk tier is permanent in this edition, by design, and the audit trail is the product a regulator sees.

### Where it runs

Two things happen in the platform and they should not be confused. The firm's knowledge — org structure, policies, confirmed rules, decisions, documents — is data, and it lives in a database the firm controls. The language model that reads a document or drafts a memo is a stateless call: it retains nothing and trains on nothing. The only question is where that call runs, and the platform is model-agnostic so the answer is a deployment setting, chosen on day one.

| Option | Where the data lives | Where the model runs | Trade-off |
|----|----|----|----|
| Own cloud tenancy | Database in the firm's own Azure / Google / AWS subscription | Vendor model called from that tenancy under an enterprise agreement with no training on inputs | Most capable models, lowest cost, but an inference call leaves the firm's network |
| Private VPC | Same | Open-weight model (Llama, Qwen, Mistral) on GPU capacity reachable only from the firm's network | Nothing leaves the perimeter; somewhat less capable on the hardest drafting; modest cloud GPU spend |
| On-premises / edge | Database on the firm's own server | Open-weight model on a GPU workstation or server in the firm's office | Fully air-gappable; one well-specified machine for a firm of fifteen; the firm owns patching and backups, or contracts us to |

For a fund that would otherwise not buy, the on-premises option is the right default, and it costs nothing in the platform's function: the ontology, the governance and the audit are identical in all three.

### Pricing shape for a small firm

The small-firm edition is a self-serve subscription, not a project. No discovery fee, no Playbook sprint, no implementation milestones: the pre-built fund Playbook, the connector library and the inference-and-confirm setup replace them. Pricing is per seat, in bands, with a platform minimum; the on-premises option adds a one-off hardware cost the firm buys directly and, if wanted, a managed-service line for patching and backups.

| Line | Shape | Indicative (ZAR, ex VAT) |
|----|----|----|
| Setup | Connect, read, confirm. Included; an optional half-day with us for the confirmation pass if the owner wants a second pair of eyes. | R0 – R15k once |
| Subscription | Per seat, monthly or annual, bands at 1–10, 11–25, 26–50 seats. Includes onboarding, policy and access modules, research memory and the standard connectors. | R1 500 – R2 500 per seat / month, minimum R20k / month |
| Compliance module | Information barriers, restricted lists, pre-trade rule answers, committee-pack drafting, regulator-ready audit export. | +R10k – R20k / month |
| Inference | Model usage in the firm's tenancy, passed through at cost plus margin, itemised. Most small firms sit well inside a flat allowance. | Allowance included; overage at cost + 20% |
| On-premises managed service | Optional. Patching, backups, model updates and monitoring of the on-site server. | +R8k – R15k / month |
| Custom connector | A system not in the library, built once and added to the library. | R25k – R60k once |

For a fifteen-person fund this lands between roughly R30k and R55k a month all-in — comparable to a single junior hire, and cheaper than the compliance consultant hours it displaces. Annual payment carries a discount; a thirty-day exit with full data export removes the lock-in objection that small firms rightly raise.

**What has to be true for this to be honest.** Three pieces of engineering do not exist yet and must before this edition is sold: a pre-built fund Playbook with default objects and policies; policy extraction good enough that the confirmation list is twenty items rather than two hundred; and the connector library itself, which today is a set of patterns, not shipped connectors. The ontology engine carries all three; the work is in the Playbook, the extraction and the connectors, and it should be built against a real fund's documents and systems, under NDA, with the first design-partner fund rather than before it.

## Proposed next steps

Three things would take this from concept to a Phase 0 plan. First, a half-day discovery with the sponsor's Technology HR, IT service and security leads to confirm the systems in scope and the approval map for access requests. Second, a two-week Playbook sprint in which we model the onboarding objects and policies on the engine and connect the directory and ITSM read-only, ending in a working "ask anything about your first month" demonstration on the operator's own data. Third, agreement on the Phase 0 measures and their baselines, so the ninety-day outcome is judged on numbers chosen together.

**A note on this document.** Vodacom is used as an illustrative target. Public figures are from Vodacom Group's FY2026 annual results (May 2026) and the Vodacom–Google Cloud collaboration announcement (November 2025). Employee-facing details in the examples — addresses, systems, thresholds, names — are placeholders and would be replaced with the operator's own during discovery.

