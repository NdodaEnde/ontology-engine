Progno Labs · Draft v0.1 · September 2026 · for review before release

# Ask the Platform: POPIA Data-Protection Impact Assessment

**On-premises configuration for a small fund. Prepared as the technical annex to the fund's own assessment.**

**Not legal advice.** The technical controls described here are implemented and covered by automated tests. The lawful basis, retention periods, contractual positions and policy decisions are the responsible party's, and need the fund's own legal sign-off. POPIA does not itself mandate an impact assessment in these terms; this document follows the shape an Information Officer expects so that the fund's assessment can adopt it as its technical section.

## 1. Who is who

| POPIA role | Party | Meaning |
|---|---|---|
| **Responsible party** | **The fund** | Determines why and how personal information is processed. Owns the lawful basis, the retention policy and the relationship with each data subject. |
| **Operator** | **Progno Labs** | Processes on the fund's behalf and on its instruction only (s20, s21). |
| **Data subjects** | The fund's employees and contractors; contacts at counterparties, brokers, administrators and investors whose details appear in the directory, documents or OMS feed. | |

Progno Labs never determines the purpose of processing and does not process for its own purposes: no analytics across clients, no model training on the fund's data, no secondary use. In the on-premises configuration Progno Labs does not hold the data at all; it lives on the fund's own machine, and Progno Labs has no remote access unless the fund grants a session.

**s21 requires a written operator agreement** obliging the operator to maintain the s19 security measures. That agreement is a precondition to any personal information being loaded, not a formality that follows it. It must also carry the audit-retention position in §7.

## 2. Description of the processing

**What the platform does.** Staff ask questions about the firm (people, policies, procedures, positions, counterparties) and receive answers drawn from a typed model of the firm held in the firm's own database, with sources cited. The platform reads the firm's policies into structured rules the owner confirms, and drafts memos, packs and access requests. Any change to a system of record is a proposal that a named person approves. It never commits a trade.

**Purposes of processing** (to be adopted or amended by the fund):

1. Answering staff questions about the firm's people, structure, policies and procedures.
2. Onboarding new joiners: checklists, access requests, orientation.
3. Routing approvals (expenses, research circulation, broker set-up) to the right person under the firm's confirmed rules.
4. Maintaining a record of decisions and their sources for compliance and audit.
5. Maintaining a record of who asked what and who approved what (the audit trail).

**Categories of personal information expected**

| Category | Source | Examples | Notes |
|---|---|---|---|
| Employee directory data | Microsoft 365 / Google Workspace directory | Name, work e-mail, job title, team, reporting line, desk, group memberships, work calendar entries | Ordinary personal information. Calendars may incidentally carry more than needed; see §5, risk 3. |
| Employee content | The firm's document estate | Names in policies, memos, research notes, committee packs; authorship | Ordinary. Only fields a declared purpose needs are mapped in; everything else is ignored at ingest. |
| Platform user accounts | The platform itself | Username, scrypt password hash, roles, login attempts, tokens | Held to run the service. Passwords never stored in clear. |
| Counterparty and third-party contacts | OMS, administrator feed, documents | Name, firm, role, work contact details of brokers, administrators, auditors, investors' representatives | Ordinary. Likely to be present; the fund's assessment should say whether these individuals are in scope. |
| Audit and proposal records | The platform itself | Who proposed, who approved, before-and-after snapshots of changed records | Snapshots can contain any of the above; redacted for uncleared readers. |

**Special personal information (s26): none expected.** The fund edition is not designed to process health, biometric, religious, trade-union, political or criminal information, and no object type in the planned fund Playbook has a purpose that needs it. It could arrive incidentally (a sick-leave note in a calendar, a medical reason in an HR document). The mitigation is at ingest: only mapped fields are loaded, and the fund's document scope should exclude HR personnel files. **Information about children: none expected.** **Account numbers (s10 and the Regulator's guidance on financial identifiers):** bank account or investor account numbers may appear in administrator feeds and must be flagged personal in the Playbook so they are masked by default; this is a Playbook decision to make with the fund.

**Lawful basis.** The responsible party records the lawful basis per category. For employee data the usual candidates are s11(1)(b) (processing necessary to carry out a contract to which the data subject is party) and s11(1)(f) (legitimate interests of the responsible party); for counterparty contacts, s11(1)(f). The platform cannot determine this and does not attempt to; its generated register reports each object type's declared purpose, and reports any object type with no declared purpose under `undeclared` rather than inventing one.

**Prior authorisation (s57).** Not expected to be required: the platform does not link unique identifiers across responsible parties, does not process for credit reporting, and in the on-premises configuration transfers no special personal information across a border. The fund's legal adviser should confirm.

## 3. Where the information lives, and where it goes

- **One database, on the fund's own machine, in the fund's own office.** Progno Labs' tenancy model is database-per-client with no `client_id` column, so cross-client access is structurally impossible rather than merely prohibited.
- **The language model runs on the same machine.** A question and the material retrieved to answer it never leave the workstation. The model retains nothing and is trained on nothing. (The adapter placing a locally served open-weight model behind the engine's model interface is a defined later phase; the engine's bridge today speaks to a hosted model through the same injection point. The fund's deployment does not go live on a hosted model unless the fund chooses that configuration in writing.)
- **Transborder flows (s72): none introduced by the platform.** The connectors read from the firm's existing Microsoft 365 or Google Workspace tenancy and its OMS; whatever region those services already sit in is the fund's existing arrangement, not a new transfer. Outbound e-mail (password resets, optional notifications) goes to the firm's own mail service and carries a username and a single-use link, no object data.
- **Software updates are inbound only** and carry no firm data.

The full itemised list is in the Architecture and Data Flow document.

## 4. Security measures (s19), as implemented

Implemented in the engine and covered by automated tests. Each can be demonstrated.

| Measure | How it is implemented |
|---|---|
| **Physical isolation** | One database per client. On-premises, one client per machine. |
| **Access control in the database, not the application** | Every generated table has row-level security enabled and forced. Personal columns are withheld from the general role by column-level grants; the API never receives the masked values, so it cannot over-share them. Per-user row scoping fails closed. |
| **Authentication** | Bearer tokens signed with a deployment secret (PyJWT, HS256); passwords hashed with scrypt, per-user salt, twelve-character minimum; failed-login throttling in the engine and at the reverse proxy; refresh tokens; self-service password reset by single-use link; optional password maximum age. A password change invalidates every outstanding token for the account. |
| **Authority read live** | Roles are resolved from the database on every request, so disabling an account or revoking a role takes effect on the next call, not at token expiry. |
| **One role model** | The same table drives approval authority and personal-information clearance, so a person's authority is described in one place and auditable together. |
| **Append-only audit trail** | Every mutation writes one audit row per affected object in the same transaction as the change. A database trigger refuses UPDATE and DELETE on the audit table, even for the table owner. |
| **Separation of duties** | A gated action requires a second person; the proposer may not approve their own request. This applies to the language model exactly as to a person: the model is only ever the proposer. |
| **Redaction on every path** | Audit snapshots and proposal parameters are redacted for callers without clearance; the ingest reject store redacts personal values at write, keeping keys only. |
| **Logs carry no personal information** | Query parameters are logged as names only; passwords, tokens and secrets never appear. Every request carries a request identifier for incident tracing. |
| **Transport** | TLS at the reverse proxy; strict browser security headers; the engine and the database have no published network ports. |
| **Generated register (s17, s18)** | The record of processing is generated from the same flag the schema generator uses to mask columns, so the inventory cannot drift from what the database enforces. It also reports declared gaps. |
| **Subject access (s23)** | One endpoint returns a record, everything linked to it, every change ever made to any of it, and the source system it arrived from. Answering is itself a privileged, logged operation. |
| **Breach notification (s22)** | Contractual: Progno Labs notifies the fund without undue delay on becoming aware; the fund notifies the Regulator and data subjects. On-premises, the fund is likely to be the first to know; the operator agreement should say how each party informs the other. |

## 5. Risks and mitigations

| # | Risk | Likelihood / impact | Mitigation | Residual, and whose |
|---|---|---|---|---|
| 1 | A staff member sees personal information their role should not (for example, another employee's salary band in a document excerpt returned by the model). | Medium / medium | Row-level security and column masking apply to the model's retrieval exactly as to a person; the model has no read path of its own. | Depends on the Playbook flagging the right properties as personal and the fund assigning roles correctly. Fund, with Progno Labs during set-up. |
| 2 | The model call leaks data outside the firm. | Low / high | The model runs on the firm's own GPU; no vendor model, no API key. Serving software's usage statistics disabled. | The local-model adapter is a defined later phase and must be in place before go-live; the fund verifies the configuration at install. |
| 3 | Over-collection from the directory and calendars (calendar bodies, personal appointments, incidental health information). | Medium / medium | Ingest maps an explicit field list and ignores everything else; the fund's document scope excludes HR personnel files. | The fund decides scope; Progno Labs implements the mapping. |
| 4 | Backups contain unredacted personal information and are lost or copied insecurely. | Medium / high | Backups are custom-format `pg_dump` files on local disk; the off-machine copy is the fund's choice of location. | The fund (or the optional managed service) chooses an encrypted, access-controlled location and includes backups in retention and deletion. |
| 5 | Personal information retained longer than the fund's policy allows. | High / medium | None automated: retention is not enforced by the platform. | The fund sets the retention period per category and runs deletion; a defined later phase for automated enforcement. |
| 6 | A data subject demands deletion (s24) and the audit trail retains before-and-after snapshots. | Medium / medium | Object records can be erased; audit rows deliberately cannot be edited. See §7. | Needs the fund's legal position, written into the operator agreement before data arrives. |
| 7 | An automated decision affects a data subject (s71). | Low / medium | The platform proposes; a person approves. In the fund edition the highest-risk tier can never be automated. Low-risk automatic approval is a fund choice per workflow. | The fund decides which workflows, if any, auto-approve, and whether any of them produce legal or similarly significant effects on a person. |
| 8 | A single machine is compromised or stolen. | Low / high | Database and engine not reachable from the network; disk encryption on the workstation is a fund choice; the penetration test is commissioned against this deployment before go-live. | Physical security, disk encryption and patching are the fund's, or the managed service's. |
| 9 | The engine's database connection is left as the PostgreSQL superuser. | Medium / medium | Documented hardening step: a dedicated user with `BYPASSRLS`. | Progno Labs performs it at install; the fund's reviewer can verify it. |

## 6. Data-subject rights

- **Access (s23):** implemented, privileged and logged.
- **Correction (s24):** through audited actions, so the correction and who made it are on record.
- **Deletion (s24):** object records can be deleted; audit snapshots are retained under the position in §7.
- **Objection (s11(3)):** a policy matter for the fund; the platform does not process for direct marketing.
- **Notification (s18):** the fund's obligation. Employees should be told, in the fund's privacy notice or staff handbook, that questions and approvals are logged and that the platform holds directory data.

## 7. The decision that needs the fund's legal sign-off

A data subject may demand deletion of information that is inaccurate, irrelevant or excessive. The platform can erase the object record, but the audit trail retains before-and-after snapshots, deliberately, because an audit log that can be edited is not an audit log. The usual resolution is that audit records are retained under a separate legal obligation (record-keeping duties under the fund's licence conditions and the Financial Intelligence Centre Act, which the fund's compliance officer will know better than we do) and are not subject to erasure. **That position needs the fund's legal sign-off and should be written into the operator agreement before any data arrives.**

## 8. What remains the fund's obligation

- Naming the **Information Officer** (registered with the Regulator) and the person who signs off on data entering the platform.
- Recording the **lawful basis and retention period** for each category in §2.
- Deciding the **scope** of directory, calendar and document ingestion, and which roles hold personal-information clearance.
- **Notifying employees** and, where applicable, third-party contacts.
- **Physical security, disk encryption, operating-system patching and backup custody** of the workstation, unless contracted to the managed service.
- Responding to **data-subject requests** and **breach notifications** to the Regulator and data subjects.
- Signing the **operator agreement** with the s19 measures and the §7 position.

## 9. What Progno Labs does not have yet, stated plainly

- No independent penetration test yet; it is commissioned against the fund's own deployment before go-live. No SOC 2 or ISO 27001.
- No automated retention enforcement.
- No connectors yet for Microsoft 365, Google Workspace or any OMS; a defined later phase built from this fund's systems.
- The local-model adapter is a defined later phase.
- Progno Labs is a one-engineer company with no deployed clients; the continuity implications are in the Business Continuity Statement.
