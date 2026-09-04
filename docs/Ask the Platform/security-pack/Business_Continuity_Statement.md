Progno Labs · Draft v0.1 · September 2026 · for review before release

# Ask the Platform: Business Continuity Statement

**On-premises configuration for a small fund: one GPU workstation in the firm's office.**

This statement says what happens when things fail: the machine, a disk, a bad update, or Progno Labs itself. It does not quote uptime percentages or recovery-time targets, because none have been measured on a client deployment and Progno Labs has no deployed clients today. Where a figure depends on the fund's own choices (backup schedule, off-site copy, spare hardware, who patches), it says so.

## 1. What the platform is, for continuity purposes

An internal knowledge and approvals platform. It is not a trading system, it never commits a trade, and it is not in the path of any regulatory deadline the fund cannot meet by other means. If it is down, staff ask a colleague and approvals happen over e-mail, as they do today. That sets the right expectation for the design: a single machine, restored from backup when it fails, is a proportionate answer for a fifteen-person firm. It is not a high-availability design and does not claim to be.

## 2. What runs, and what would need to be rebuilt

| Component | Form | How it is recovered |
|---|---|---|
| The firm's data: ontology, confirmed rules, documents' extracted content, proposals, audit trail, user accounts | One PostgreSQL 15 database | From the latest backup file. **This is the only thing that cannot be re-downloaded.** |
| The ontology engine | A container image, tagged by commit | Re-pulled or re-loaded from file. |
| PostgreSQL, the reverse proxy | Standard container images | Re-pulled. |
| The language model | Open-weight model files (Apache 2.0 licence on the shortlisted models) served by vLLM | Re-downloaded, or restored from a copy the fund keeps. Tens of gigabytes. |
| Deployment configuration | One environment file: database name, token-signing secret, mail settings, hostname | Must be kept with the backups. **Losing the token-signing secret signs everyone out; losing the database password makes a backup unreadable only if it was encrypted with it.** |
| Connector credentials to Microsoft 365 / Google Workspace and the OMS | Held in the deployment configuration (a defined later phase) | Re-issued by the fund's administrator if lost. |

## 3. Backups

**What exists.** The engine ships a nightly backup script: a custom-format `pg_dump` of the firm's database, written to local disk on the workstation and pruned after fourteen days. Custom format allows selective restore. The script exists; installing its schedule is an install-time step, not automatic.

**What it does not do.** It does not copy the file off the machine. A backup on the same disk as the database protects against a bad migration or an accidental deletion; it does not protect against a stolen, burnt or dead workstation. **An off-machine copy is essential, and where it goes is the fund's decision.** Options, in rough order of simplicity: an encrypted external drive rotated by a named person; a network share in the office; a cloud storage bucket in a South African region under the fund's own account. Backups contain personal information in clear and fall under the same retention and access rules as the live database.

**Whose responsibility.**

| Task | Self-managed by the fund | With the optional managed service |
|---|---|---|
| Install the nightly backup schedule | Progno Labs at install | Progno Labs |
| Choose and provision the off-machine location | The fund | The fund chooses; Progno Labs configures the copy |
| Verify the copy is happening | The fund | Progno Labs, with a monthly report |
| Run the restore drill | The fund, using the shipped script | Progno Labs, on an agreed schedule |
| Keep the deployment configuration file with the backups | The fund | Progno Labs |

The managed service is the "on-premises managed service" line on the concept page: patching, backups, model updates and monitoring of the on-site machine, priced separately. Its precise scope and reporting cadence are agreed in the pilot contract, not asserted here.

**The backup is proven, not assumed.** The engine ships a restore drill script: it restores a dump into a scratch database, compares per-table row counts with the source, and drops the scratch. Exit zero means the backup is real. It was rehearsed on 2026-08-18 against a provisioned test tenant (22 tables, counts identical). The first restore on the fund's machine happens at install, before any real data arrives, and then on a schedule, never for the first time during an incident.

## 4. Recovery scenarios

**A bad change (wrong rule confirmed, accidental deletion).** Usually no restore is needed: every change is a proposal with an audit row and a before-image, so the record of what changed and who approved it is a query. Reverting is an audited action of its own. A full restore to a point in time is available from the nightly file if needed, into a fresh database rather than over the live one.

**A failed update or migration.** Schema migrations are state-based and run as a dry-run first; destructive changes require an explicit flag and a backup taken immediately before. If an update fails, the previous container image is re-started against the unchanged database. If a migration was destructive and must be undone, the pre-migration backup is restored.

**A disk or hardware failure, or theft.** The machine is replaced or repaired; the operating system, Docker, the container images and the model files are reinstalled; the deployment configuration is restored; the latest off-machine backup is restored; connector credentials are re-issued if needed. **What is lost: everything since the last backup that reached the off-machine copy.** With a nightly schedule that is at most a day of questions, proposals and approvals. **How long it takes** is dominated by hardware, not software: obtaining a replacement GPU workstation in South Africa may take days to weeks, and the fund should decide whether that is acceptable or whether it wants a cheaper standby machine that can run the engine and database without the model (the platform still answers from the ontology; drafting and extraction wait for the GPU). Progno Labs will not quote a recovery time until it has rehearsed this on the fund's own hardware.

**The GPU fails but the disk survives.** The engine, the database and the console keep running; everything that needs the model (drafting, policy extraction, free-text answers) is unavailable until the card is replaced. Nothing is lost.

**An outage of Microsoft 365, Google Workspace or the OMS.** The platform keeps answering from what it has already read; feeds resume when the service returns. The engine reports a feed that has outlived its declared cadence as stale rather than serving it silently.

## 5. If Progno Labs ceases trading

This is the question every buyer of a young company should ask, and the honest answer is better than any assurance about longevity.

- **The fund already has everything.** The data is in a standard PostgreSQL database on the fund's own machine. Nothing is in a proprietary format: the ontology is rows in ordinary metadata tables, the firm's records are ordinary tables, and the audit trail is an ordinary table with an append-only trigger. Any SQL client can read all of it.
- **The software keeps running.** The engine is Python and PostgreSQL in Docker containers on hardware the fund owns. It performs no licence check, does not phone home and does not expire. The model is open-weight under a permissive licence and runs without any vendor.
- **Full export on exit.** The pilot terms are a thirty-day exit with a full data export, delivered as a `pg_dump` the fund can restore anywhere, plus the deployment configuration. That is the same file the nightly backup produces, so the export is not a special procedure.
- **Source code.** Escrow of the engine's source, released on insolvency or cessation of support, can be written into the pilot contract if the fund wants it. It is an offer to agree, not an arrangement that exists today.

## 6. Key-person risk, stated honestly

**Progno Labs is a one-engineer company today.** The person who built the engine is the person who would install it, support it and update it. If he is unavailable, there is no second engineer on standby. The mitigations are the ones a small vendor can actually deliver, and the fund should weigh them rather than take them on trust:

- **Standard technology.** Python, PostgreSQL, Docker, vLLM. Any competent contractor can operate the stack from the runbook; none of it is exotic.
- **A written operations runbook** covering configuration, deployment, backup, restore, migration, user administration and incident triage, shipped with the software.
- **No proprietary formats and no lock-in**, as in §5.
- **Source escrow**, if contracted.
- **A defined support arrangement in the pilot contract** with a named response expectation the fund and Progno Labs agree on. Progno Labs will not print a response time here that it has not yet had to meet.

## 7. Patching and updates

Three things get updated, on three different cadences, and who does each is a contract choice.

| What | How | Cadence | Who, self-managed | Who, managed service |
|---|---|---|---|---|
| **Operating system and Docker** | Vendor updates | The fund's own policy; monthly is typical | The fund | Progno Labs |
| **The ontology engine** | A new container image tagged by commit; migrations dry-run first, backup before any destructive change; the previous image is the rollback | When there is a fix or a feature the fund wants; agreed, not pushed | Progno Labs, by arrangement with the fund | Progno Labs, on an agreed window |
| **The language model** | New weights placed behind the same model interface; benchmarked on the fund's own documents (confirmation-list length and error count) before the swap | Rarely and deliberately: the open-weight landscape moves monthly, but the fund does not need to. A model change is a proposal the fund approves, not a background update | Progno Labs, with the fund's approval | Same |

Two things to know about updates:

- **Rotating the token-signing secret signs everyone out.** There is no rollover window yet, so it is done in a quiet period and users log in again.
- **Updates require an internet connection or a file transfer.** They are inbound only and carry no firm data. For an air-gapped machine, images and weights can be brought in by file using standard Docker tooling; Progno Labs has not yet performed an air-gapped install and would rehearse it on a test machine first.

## 8. What is not in place, so nobody finds it later

- No high availability, no standby machine, no failover. One box.
- No measured uptime, RPO or RTO figures. They will be measured on the fund's deployment, not asserted before it.
- No automatic off-machine backup copy; it is configured at install, to a location the fund chooses.
- No independent penetration test yet (commissioned against this deployment before go-live); no SOC 2; no ISO 27001.
- No second engineer.
- No automated retention enforcement; deleting data on schedule is a procedure the fund runs, or a defined later phase.
