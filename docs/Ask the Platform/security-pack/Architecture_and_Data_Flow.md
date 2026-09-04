Progno Labs · Draft v0.1 · September 2026 · for review before release

# Ask the Platform: Architecture and Data Flow

**On-premises configuration for a small fund (about fifteen people, one GPU workstation in the firm's office).**

This document describes what runs where, what data moves between which components, and what crosses the firm's network perimeter. It is written for the person who owns risk at the firm, and it is written to be checked: every control it names is either built and demonstrable in the current engine, or is labelled as a defined later phase.

## Status of what is described

Progno Labs has no deployed clients today. The fund would be the first deployment of this edition. The ontology engine underneath it (database-per-client, row-level security, column-level masking, the proposal-and-approval gate, the append-only audit trail, the model bridge) is built, tested and can be shown running. Three pieces named below are not yet built and are marked as such wherever they appear: the connectors to Microsoft 365 / Google Workspace and the order-management system (OMS), the adapter that puts a locally served open-weight model behind the engine's model interface, and the fund Playbook (default objects and policies). They are built against the design-partner fund's own systems and documents, under NDA, not before.

## 1. The shape of the deployment

Everything runs on one machine in the firm's office. There are four parts.

| Part | What it is | Where it runs | Status |
|---|---|---|---|
| **Database** | PostgreSQL 15. One database for the firm, holding the ontology (people, teams, policies, documents, funds, counterparties, research notes), the confirmed rules, the proposals, the audit trail and user accounts. | A container on the workstation. Not reachable from the office network; only the engine on the same machine can connect to it. | Built |
| **Ontology engine** | The Progno Labs runtime: the API and browser console that staff use, the action engine (propose, approve, commit, audit), authentication, the privacy register and the model bridge. | A container on the same machine, behind a reverse proxy that terminates TLS. | Built |
| **Language model** | An open-weight model (the shortlist is gpt-oss-120B, Qwen3 or Mistral Small; the benchmark on the firm's documents chooses) served by vLLM on the workstation's GPU. Stateless: it holds no memory between calls, and no model is ever trained on the firm's data. | The same machine. Reachable only from the engine. | Model serving: standard open-source tooling. **The adapter connecting the engine to a locally served model is a defined later phase** (the first engineering item of the prototype). Today the bridge speaks to a hosted Anthropic model through an injectable client. |
| **Connectors** | Read-only feeds from the systems the firm already runs: the directory and document estate in Microsoft 365 or Google Workspace, and positions and counterparties from the OMS or administrator feed. | Run inside the engine on the same machine, on a schedule. | **A defined later phase.** The engine has a scheduled-feed mechanism and a flat-file adapter; no Microsoft 365, Google Workspace or OMS connector exists yet. |

The three containers (reverse proxy, engine, database) are the same `deploy/` stack the engine ships with. Only the reverse proxy is published to the network; the engine and the database have no published ports at all, so a misconfigured host firewall cannot expose them. Reaching the database means being on the machine.

## 2. The model call stays inside the perimeter

In this configuration the language model runs on the firm's own GPU, and the engine calls it over the machine's internal network. A question, the documents and objects retrieved to answer it, and the draft that comes back never leave the workstation. There is no vendor model, no API key and no inference bill.

Two further properties follow from how the bridge is built, and both hold today with the hosted model and will hold unchanged with the local one, because the adapter sits behind the same injection point:

- **The model has no privilege of its own.** Its only route to the data is the same read path a staff member uses, scoped to the role of the person it is acting for, so row-level security and column masking apply to the model exactly as to a human. Where a person's row scope is not set, the model's view fails closed (empty), never open.
- **The model cannot change anything directly.** Every action it proposes goes through the same validation, approval gate and audit as a human proposal. An action that requires approval produces a proposal a named person must approve; the model is the proposer and, by the separation-of-duties rule, can never be the approver. In the fund edition the highest-risk tier is permanently human.

Note on the serving software: vLLM collects anonymous usage statistics by default; the deployment configuration disables this. That is a configuration commitment, to be verified at install.

## 3. Data-flow diagram

**FIRST DRAFT. Luzuko must review this diagram personally before it goes out.** A risk officer reads this page first; it has to show the on-premises configuration exactly as it will be installed, including anything that reaches outside the office. If the fund's Microsoft 365 or Google Workspace tenancy, mail server or OMS is cloud-hosted, the dashed arrows are real and must stay on the page.

```mermaid
flowchart TB
  subgraph office["FIRM'S OFFICE NETWORK (perimeter)"]
    direction TB
    U["Staff browsers<br/>(office LAN)"]
    subgraph box["ONE GPU WORKSTATION"]
      direction TB
      P["Reverse proxy<br/>TLS termination<br/>(only published port)"]
      E["Ontology engine<br/>API + console<br/>auth · gate · audit · model bridge"]
      DB[("PostgreSQL<br/>the firm's database<br/>ontology · rules · audit · users")]
      M["Open-weight model<br/>vLLM on the GPU<br/>stateless, no training"]
      B["Nightly backup file<br/>on local disk"]
    end
    OMSL["OMS / admin feed<br/>(if hosted in the office)"]
  end

  subgraph outside["OUTSIDE THE PERIMETER"]
    M365["Microsoft 365 /<br/>Google Workspace<br/>(the firm's existing tenancy)"]
    OMSC["OMS / administrator portal<br/>(if vendor-hosted)"]
    UPD["Software and model updates<br/>container images, packages,<br/>model weights: inbound only"]
    MAIL["The firm's mail service<br/>(password-reset and<br/>notification e-mails)"]
    OFF["Off-machine backup copy<br/>(the firm's choice of location)"]
  end

  U -- "HTTPS: questions, approvals, credentials" --> P
  P --> E
  E <-- "reads and writes,<br/>internal network only" --> DB
  E -- "prompt: question + role-scoped<br/>retrieved objects and excerpts" --> M
  M -- "answer / draft / proposed action" --> E
  DB -- "pg_dump" --> B
  OMSL -. "read-only feed<br/>(connector: later phase)" .-> E
  M365 -. "read-only: directory, groups,<br/>calendars, documents<br/>(connector: later phase)" .-> E
  OMSC -. "read-only: positions,<br/>counterparties<br/>(connector: later phase)" .-> E
  UPD -. "inbound only,<br/>no firm data" .-> box
  E -. "SMTP, optional:<br/>username + reset link only" .-> MAIL
  B -. "copied by the firm or<br/>the managed service" .-> OFF
```

Solid arrows never leave the workstation or the office network. Dashed arrows are the flows that may cross the perimeter, and each is itemised below.

## 4. Every data flow

| # | Source | Destination | What moves | Direction | Crosses the perimeter? |
|---|---|---|---|---|---|
| 1 | Staff browser (office LAN) | Reverse proxy, then engine | Login credentials, questions, approvals, console pages. Bearer tokens over TLS only. | Both ways | **No** |
| 2 | Engine | Database | All reads and writes: objects, rules, proposals, audit rows, user records. | Both ways | **No** (internal container network; no published port) |
| 3 | Engine | Local model server | The question, plus the objects and document excerpts retrieved for it under the asking user's role; tool calls and their results. Back: the answer, draft or proposed action. | Both ways | **No** (same machine). *Adapter: a defined later phase.* |
| 4 | Database | Local disk on the workstation | Nightly `pg_dump` of the firm's database. Contains personal information; unredacted by nature. | One way, out of the database | **No**, unless the firm copies it off the machine (flow 9) |
| 5 | Microsoft 365 / Google Workspace | Engine | Read-only: people, roles, groups, calendars, the document estate (compliance manual, policies). | Inbound to the perimeter. The request itself goes out to Microsoft's or Google's service, which already holds this data. | **The request goes out to the firm's existing cloud tenancy; the data comes in.** Nothing the platform holds is sent out beyond the connector's credential and its query. *Connector: a defined later phase.* |
| 6 | OMS / administrator feed | Engine | Read-only: funds, portfolios, positions, counterparties. | Inbound | **No** if the OMS runs in the office; **same as flow 5** if it is vendor-hosted. The fund's stack decides. *Connector: a defined later phase.* |
| 7 | Engine | The firm's mail service (SMTP) | Password-reset links and, if the firm turns them on, notification e-mails. Content: the username and a single-use link, or the notification text. No object data. Optional; off if not configured. | Outbound | **Yes, if the firm's mail is cloud-hosted** (it usually is). Contains no personal information beyond the recipient's address and username. |
| 8 | Public package and image sources | Workstation | Software updates: the engine's container image, the PostgreSQL and Python base images, Python packages, the Caddy build, operating-system patches, and model weights (downloaded once, then static). | Inbound only | **Yes.** No firm data travels. For a fully air-gapped install, standard Docker tooling allows images and weights to be transferred by file; Progno Labs has not yet performed an air-gapped install and would rehearse it first. |
| 9 | Local backup file | Off-machine location chosen by the firm | A copy of flow 4. | Outbound | **Only if the firm chooses an off-site location.** An off-machine copy is strongly advised (a lost machine is otherwise a lost database) and is the firm's decision or part of the optional managed service. |
| 10 | Reverse proxy | Certificate authority | TLS certificate issuance. Caddy uses Let's Encrypt when the hostname is publicly resolvable; on a private office network it can instead use an internal certificate authority or a certificate the firm issues. | Both ways | **Depends on the firm's choice.** No firm data either way. |
| 11 | Progno Labs | Workstation | **Nothing.** There is no remote-access path, agent, telemetry or "phone home" in the engine. Any support session is one the firm grants (on site, or a screen share it initiates). | None | **No** |

## 5. Controls that apply on every flow

These are built, covered by the automated test suite, and can be shown running.

- **One database, physically the firm's.** Tenancy is database-per-client; there is no `client_id` column anywhere. Cross-client access is not a missing filter, it is a different database on a different machine.
- **The database decides what a caller sees.** Every generated table has row-level security enabled and forced; personal columns are withheld from the general role by column-level grants, and the API never receives the masked values, so it cannot over-share them.
- **Identity is never self-declared.** Bearer tokens signed with a deployment secret; scrypt-hashed passwords with a twelve-character minimum; failed-login throttling both in the engine and at the proxy; roles resolved from the database on every request, so disabling a user takes effect on their next call. Refresh tokens and a self-service password-reset flow exist; changing a password invalidates every outstanding token for that account.
- **Every change is audited in the same transaction.** One audit row per affected object, sharing an invocation identifier, written atomically with the change. A database trigger refuses UPDATE and DELETE on the audit table, even for the table owner.
- **Redaction holds on every path.** Audit snapshots and proposal parameters are redacted for callers without personal-information clearance, and the ingest reject store redacts at write.
- **Logs carry no personal information.** Query parameters are logged as names only; passwords, tokens and secrets never appear.
- **Browser hardening at the proxy.** Strict Content-Security-Policy, HSTS, no third-party scripts in the console.

## 6. What is deliberately not there, or not yet

- **No high availability.** One machine. An outage is minutes to hours (see the Business Continuity Statement).
- **No automated retention enforcement.** Retention is the firm's policy; nothing expires on its own.
- **No connector library.** Built starting from this fund's systems.
- **No independent penetration test yet.** It is commissioned against the firm's own deployment before go-live, so the report describes the system the firm will actually run. There is no SOC 2 or ISO 27001 certification.
- **A hardening step the installer must take:** the engine's database connection must be created as a dedicated user with `BYPASSRLS` rather than the PostgreSQL superuser. This is documented in the operations runbook.
- **Rotating the token-signing secret signs everyone out**; there is no rollover window yet.
