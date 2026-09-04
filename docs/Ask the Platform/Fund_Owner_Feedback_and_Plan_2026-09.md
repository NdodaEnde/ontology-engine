# Fund owner feedback, and the plan that follows from it

**Progno Labs** · working note · September 2026
**Status:** planning. Records the first external reaction to the concept, the analysis of it, the sequencing decision across the two tracks, and the on-edge model shortlist. Nothing here is built.

---

## 1. The feedback

The concept page (then at v0.1; now `Ask_the_Platform_Concept_v0.5.md`, "Plug-and-play for a fund" section) was shown to the owner of a small hedge fund (~15 people). Verbatim:

> We would need something like this; but so long as is mainly plug and play. Is that possible? I.e. don't have to spend man hours feeding it our policies and procedures. Otherwise for a small company we just can't spare the man hours.

Three further points came out of the same exchange:

1. **The confirmation list.** He flagged the "confirm approval limits and information barriers" step. Not the hour of his time: the point is that once a vendor system sits in the path of approval limits and barriers, a large organisation's risk function classifies it as a high-risk supplier and the evaluation that follows kills most deals regardless of the software.
2. **"Learns by watching."** He read this as the model being trained on the firm's operational behaviour, and asked where that happens.
3. **Analytics.** He saw "funds, portfolios, positions, counterparties" and concluded the product is a portfolio-analytics tool.

## 2. What each point actually means, and the answer

### 2.1 The confirmation list is a warning about the enterprise pitch, not the fund one

For a large organisation, do not lead with "the platform enforces your approval limits and barriers." Lead with the platform sitting **behind** existing controls: it reads the approval map from IAM and GRC and routes to it, and it is never the system of record for who may approve what. Enforcement authority stays where it already lives; the platform is a consumer of it. That is a materially lighter supplier classification, and it is the true description of the architecture.

For the fund the confirmation list stands. In a fifteen-person firm there is no GRC system to defer to; the owner is the control.

The concept page's "It defers to existing controls; it never becomes one" paragraph was added in response to this point.

### 2.2 It is not learning; it is a rule in the ontology, proposed for confirmation

What "learns" is a rule stored as configuration in a database in the firm's environment: "expenses over R5k went to the COO three times; make that the rule?" No model weights change, nothing about the firm trains anything, and the observation happens inside the tenancy. The only thing that can leave is a stateless inference call, and that can run on the firm's own hardware.

**Language rule from here on:** stop saying "learns". Say "infers a rule and asks you to confirm it".

### 2.3 The fund objects are vocabulary, not an analytics engine

Funds, portfolios, positions, counterparties, research notes and restricted lists are the objects the platform understands so it can answer questions and route work about them. It knows what a position is so it can tell a new analyst where the position data lives, answer "what is our exposure to X" off the OMS feed, and attach a research note to the right name. VaR, factor models and optimisation stay in PORT or the risk system, and the platform is the layer that makes those askable. **Under-promise here.**

## 3. Sequencing: fund first, Vodacom as groundwork

The two tracks are not equal, and treating them as equal slows both. One principal engineer, Clinix as the primary paying deal, the LEC bid in flight.

### 3.1 Why the fund goes first

- Named buyer who has stated exactly what would make him say yes: plug-and-play, on-edge, honest scope. That is a spec.
- Faster cycle. Vodacom has no sponsor yet, a nine-month cycle, and a risk department at the door.
- Everything built for the fund (fund Playbook, inference-and-confirm setup, on-edge deployment, security pack) is the same asset set that makes the Vodacom room credible later.

### 3.2 Fund track: the next eight weeks

| Window | Work | Exit criterion |
|---|---|---|
| Weeks 1–2 | Send the revised reply. Ask for one thing in return: the compliance manual and expense policy under NDA. In parallel, get an open-weight model running on one GPU machine (or a private VPC while hardware waits) with the ontology engine in front of it. | Documents received. "On-edge" is something that can be shown, not a slide. |
| Weeks 3–6 | Build the prototype against his actual documents. Day-one flow end to end: sign in, read the manual, "here is what I think your rules are", confirm ~20 items, then answer new-analyst questions and one exposure question off sample OMS data. Python, the engine, an open-weight model, nothing leaving the box. | **Confirmation-list length is the metric.** Two hundred items means the extraction is not ready, and we know before he does. |
| Weeks 7–8 | Walkthrough on his data, in his office if he will have it. Then a paid pilot: three months at the small-firm rate, on-prem, thirty-day exit, with him explicitly the design partner for the fund edition. | Design partner gets the pricing floor and a say in the roadmap. We get the reference and the second fund introduction. |

A buyer who hands over documents has already half-committed.

### 3.3 Vodacom track: groundwork only, until a sponsor exists

Three things worth doing now, none expensive:

1. **Find the person, not the company.** A GM or executive head in Technology, Digital or HR who owns onboarding pain or an innovation budget, through a warm introduction. The Africa Data Centres network is the one to mine.
2. **Assemble the security pack.** Architecture and data-flow document, POPIA impact assessment, business-continuity statement. Required for both tracks, largely writable from what already exists (Canon, architecture decisions, `POPIA.md`). The penetration test waits until a deal pays for it.
3. **Shape the Phase 0 offer so one sponsor can sign it without a committee.** Know their discretionary threshold before quoting.

When a sponsor appears, the concept page's sequence applies: free half-day workshop, paid discovery credited against Phase 0, purchase order before work starts.

### 3.4 Execution order (agreed 2026-09-04)

The list above, re-ordered after review. The reply is the gating item; the branch is housekeeping.

| # | Item | Who | When | Note |
|---|---|---|---|---|
| 1 | Send the fund owner the revised reply, ending with the NDA document ask | Luzuko | Today | Draft: `Fund_Owner_Reply_Draft.md` |
| 2 | Mutual NDA sitting in drafts before the reply goes out | Luzuko | Today | Template: `Mutual_NDA_Template.md`. If he says yes and the NDA takes four days, the momentum goes cold. |
| 3 | Ship the `docs/ask-the-platform` branch | Claude | Today | Housekeeping. |
| 4 | Open-weight model behind the engine's model interface | Claude | First hour of engineering | Runs slightly ahead of 5, because 5 produces nothing measurable without a model. See §4.1 for what this machine can and cannot run. |
| 5 | Extraction-and-confirm loop scaffold on the engine | Claude | Weeks 1–2, alongside 4 | Policy document in, structured rules out, confirmation list, confirmed rules stored as registry configuration through the normal gate and audit. |
| 6 | Synthetic compliance manual that looks like a real SA hedge fund's | Claude | With 5 | FSCA Category II licence conditions, a PA-dealing policy, an expense policy with a rand threshold. Built realistic so the diff to his real manual is small; a generic one hides a class of surprises until the first real run. |
| 7 | Security pack drafted from existing material | Delegated | Alongside, zero engineering weeks | Rewriting `POPIA.md`, `ARCHITECTURE.md`, the Canon into buyer-facing form. The data-flow diagram needs Luzuko's judgement: a risk officer reads that page first, and it must show the on-edge configuration truthfully with the model call inside the perimeter. |

**Caution on the small-model run.** A 4B or 20B model proves the interface, nothing more. Extraction quality between 20B and 120B is a real gap. If the synthetic manual comes back as 150 items on a small model, that says something about the model, not the approach. The confirmation-list metric only means something once his real documents meet a 120B-class benchmark.

### 3.5 Capacity

Clinix is the primary deal and the one paying. It is not displaced by this. The fund prototype is roughly three focused engineering weeks, realistic alongside Clinix if the LEC bid is not due in the same window. If it is, the fund waits two weeks rather than three things getting done badly.

## 4. On-edge model shortlist (as of early September 2026)

The job: read a compliance manual into structured rules, answer questions with sources, tool-call into the OMS, draft memos. One machine, fifteen people, a licence a risk officer will not object to.

| Candidate | Licence | Notes |
|---|---|---|
| **gpt-oss-120B** (primary) | Apache 2.0 | 128K context, strong reasoning and tool use, ~80GB VRAM: one H100 or one 96GB Blackwell workstation card. The 20B sibling runs on 16GB and can sit alongside for routing and classification. |
| **Qwen3** (budget tier) | Apache 2.0 | 1.7B to 235B; the 30B mixture-of-experts variant runs on ~20GB, so an RTX 4090/5090-class card. A notch below on hard drafting, very good for extraction and question-answering. |
| Mistral Small 4 | Apache 2.0 | 119B total / 6.5B active, ~75GB quantised. Strong instruction-following, multimodal. Include in the benchmark. |
| Llama 4 Scout | Meta community licence | Best long context (10M tokens). Not Apache/MIT, so one more thing to explain to a risk department. Do not lead with it. |
| DeepSeek V4, GLM-5.x | MIT | Excellent, but multi-GPU. Defeats the one-box promise. |

**Hardware, two realistic configurations** (SA pricing to be confirmed with a local supplier, and the firm buys it directly):

| Configuration | Runs | Indicative cost |
|---|---|---|
| Workstation, one 96GB NVIDIA RTX PRO 6000 Blackwell | gpt-oss-120B plus the 20B alongside | R200k–R300k |
| Workstation, one 32GB RTX 5090 | Qwen3 30B | R80k–R120k |

Serve with vLLM behind the engine's existing model-agnostic interface. Ollama is for laptops only.

**Two caveats.** The landscape moves monthly (GLM and Granite both shipped new open-weight releases in the last week of August), so this is a benchmark shortlist, not a decision. Let his compliance manual pick the winner: run the extraction on each candidate and count confirmation-list items and errors. Whichever wins stays behind the model interface so the answer can change next year without anyone at the fund noticing.

### 4.1 What this machine can run (checked 2026-09-04)

The development laptop is an Apple M1 with 8GB of memory and no inference tooling installed. It cannot run any model on the shortlist. gpt-oss-20B needs roughly 16GB.

| Purpose | Where | Cost |
|---|---|---|
| Prove the interface (item 4) | Ollama on the laptop with Qwen3 4B or similar. Enough to exercise the adapter and the tool-calling path end to end. | R0 |
| 20B-class extraction run | A free hosted GPU notebook tier (Kaggle, Colab) or a borrowed workstation. Fits the zero-spend rule; not a demo environment. | R0 |
| 120B-class benchmark on his real documents | A borrowed 80GB+ card, or the fund's own machine once they buy it. Decide when the documents arrive. | Decided later |

**Interface note.** The LLM bridge (`ontology_engine/llm_bridge.py`) takes an injectable Anthropic-shaped client. vLLM and Ollama expose OpenAI-compatible endpoints. Item 4 is therefore an adapter behind the same injection point, so the bridge, the gate and the audit are untouched and the model becomes a deployment setting as the concept page claims.

**Item 4 status (2026-09-04): adapter built**, `ontology_engine/openai_compat.py`, seven DB-free tests green against a fake server (branch `feat/edge-model-adapter`). The live run is one install away:

```
brew install ollama && ollama serve &
ollama pull qwen3:4b
./.venv/bin/python scripts/edge_smoke.py --model qwen3:4b
```

A `tool_use` line in the output means the translation works against that server. Point `run_agent` at it with `client=OpenAICompatClient(base_url=...)`.

## 5. Open items

- [ ] Send the revised reply to the fund owner. Draft ready: `Fund_Owner_Reply_Draft.md`.
- [ ] Put the NDA in drafts before sending. Template ready: `Mutual_NDA_Template.md`; a lawyer should glance at it before first use.
- [ ] Decide the prototype's GPU path for the 20B and 120B runs (§4.1). The laptop cannot do either.
- [ ] Security pack: draft from `POPIA.md`, `ARCHITECTURE.md` and the Canon.
- [ ] Vodacom sponsor note: the two-paragraph message sent through an introduction. Not written yet.
- [ ] Confirm the LEC bid window before committing the three prototype weeks.
