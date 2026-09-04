# Ask the Platform

**The vertical:** one employee-facing platform at the centre of every process a company runs. It starts as the thing a new hire asks instead of a wiki or a coworker ("where is the office", "how do I get repo access", "how do I file this expense") and grows until it triages incidents, aggregates customer feedback, drafts briefs and routes approvals across engineering, product, design, marketing, GTM and finance.

**Why it belongs on this engine:** every answer comes from a typed model of the company (people, teams, sites, systems, policies, documents) and every action goes through the proposal-to-commit gate with an audit row per object. That is the existing core, unchanged. What is new is the Playbook: the object types, the connectors, and the policy-extraction step.

**Status (2026-09-04): concept and planning only. No pack, no code.** This folder is the planning record. When engineering starts, the pack goes in `packs/` alongside the others and this README gets a "what is built" table like the one in `docs/design/pre-revenue-build-plan.md`.

---

## Files

| File | What it is |
|---|---|
| `Ask_the_Platform_Concept_v0.5.md` | The concept and architecture document, transcribed from the shared web page (v0.5 revision, 2026-09-04). Vodacom-class operator as illustrative target, plus the fund small-firm edition. |
| `design/Ask the Platform.html` | The web page itself, as republished at v0.5 (artifact `f2319750…`). The fund owner saw the v0.1 version; the two sentences that changed are QA rows 1 and 2 below. |
| `Fund_Owner_Feedback_and_Plan_2026-09.md` | First external feedback (a hedge fund owner), the analysis, the fund-first sequencing decision, the agreed execution order, the on-edge model shortlist, what this machine can run, and open items. |
| `Fund_Owner_Reply_Draft.md` | The reply to send him, in the spoken voice, ending with the NDA document ask. |
| `Mutual_NDA_Template.md` | Short mutual NDA under SA law so it is in drafts before the reply goes out. Template; attorney to glance before first use. |
| `security-pack/` | Architecture and data-flow, POPIA impact assessment, business-continuity statement. Drafted from existing material; the data-flow diagram needs Luzuko's personal review. |

## The two tracks

| Track | Buyer | State | Next |
|---|---|---|---|
| **Fund small-firm edition** | Owner of a ~15-person hedge fund. Warm. Said "we would need something like this" conditional on plug-and-play. | Reply drafted and NDA ready; sending is on Luzuko. | Prototype on his documents, on-edge, within eight weeks. Confirmation-list length is the metric. |
| **Vodacom-class operator** | No sponsor yet. | Groundwork only: find the person, build the security pack, shape a Phase 0 one sponsor can sign. | Sponsor note through a warm introduction. |

Sequencing decision and reasoning: `Fund_Owner_Feedback_and_Plan_2026-09.md` §3.

## Relationship to the rest of the repo

- **Core reuse, all built:** action engine (proposal lifecycle, proposer ≠ approver, audit row per object), registry-driven object runtime, RLS and PII masking, database-per-client, the LLM bridge's actions-as-tools and scoped retrieval, and the model-agnostic model interface.
- **Not built, and this vertical needs it:** a pre-built fund Playbook (default objects and policies); policy extraction from documents into structured rules with a confirm loop; a connector library (Microsoft 365 / Google Workspace, Slack/Teams, OMS/EMS, administrator portal); "infer a rule from observed approvals and propose it"; on-edge serving of an open-weight model behind the model interface.
- **Doctrine:** the six pillars in the concept map to The Canon (`The Canon.docx`, `docs/The Canon.pdf`). "The Operating Enterprise" (`The Operating Enterprise _ Gamma.pdf`) is the founder-level thesis this vertical is the most direct expression of.

## Buyer-facing QA flags on the concept page

Checked against `docs/BUYER_FACING_QA.md`. Rows 1 and 2 were real defects on the v0.1 page the fund owner saw; both are fixed on the republished v0.5 page and in the transcription here.

| # | Claim on the page | QA item | Outcome |
|---|---|---|---|
| 1 | v0.1: "an independent penetration test … are available at discovery" (Governance section) | Capability claim, bucket 3 (not built). The plan defers the pen test until a deal pays for it. | **Fixed in v0.5.** Architecture and data-flow document, POPIA impact assessment and continuity statement are prepared before discovery; the penetration test is commissioned against the client's own deployment before go-live. That is also the better claim: a pen test of a generic build tells a risk officer little. |
| 2 | v0.1: "from a library of standard connectors" (Fund, Step 3) | Capability claim, bucket 3. No connector library exists. | **Fixed in v0.5.** Now "each through a standard connector", with the library built out starting from the design-partner fund's systems. The closing callout now names three missing pieces, the connector library explicitly among them. |
| 3 | "The engine's row-level security and South African identity validation carry over from its healthcare origins" | Bucket 1, built. | None needed. |
| 4 | "It reads the approval map … from IAM, GRC, the HR system" | Bucket 3 as a working integration; bucket 1 as an architectural property (the engine consumes roles rather than defining them). | Still open. Add "connected during Phase 0" on the next revision so it is not read as an existing integration. |
| 5 | "Simple aggregations — by counterparty, sector, fund — it does itself" | Bucket 1 (object runtime list/filter/traverse). | None needed. |
| 6 | Pricing table (fund edition) | Item 5, commercial terms. Indicative only, no payment schedule. Acceptable for a concept page; not for a proposal. | Add payment schedule and thirty-day exit mechanics when this becomes a pilot proposal. |
| 7 | Vodacom public figures | Item 3, attributed to FY2026 results and the Google Cloud announcement. | Re-verify before any Vodacom-facing send. |
| 8 | Brand | Progno Labs throughout. | None needed. |
| 9 | Page header still reads "Version 0.1" | Housekeeping. | Bump to 0.5 on the next republish. |

Language rule from the fund feedback: never say the platform "learns". It "infers a rule and asks you to confirm it".
