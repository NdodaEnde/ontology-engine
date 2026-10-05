# COIDA tracing pack

Beneficiary tracing for the Compensation Fund. The Fund holds money owed to injured workers and to the dependants of deceased workers that it cannot pay, because it cannot find the people. Most are not missing: they are spread across the Fund's records under identities that drifted over time.

This pack links those fragments into one person, ranks unpaid claims by amount owed and how traceable the beneficiary is, and records every tracing attempt as evidence for the Auditor-General.

## What is built

| Piece | Status | Where |
|---|---|---|
| Synthetic Fund data with planted ground truth | Built, tested | `synthetic.py`, `names.py`, `tests/test_coida_tracing_synthetic.py` |
| Resolution engine | Not started | |
| Object types, links and actions | Not started | |
| Ranked worklist and person view | Not started | |
| Case evidence export | Not started | |

## Synthetic data

```bash
.venv/bin/python -m packs.coida_tracing.synthetic --out /path/to/dir --claims 4000
```

Writes `claims.csv`, `dependants.csv` and `payments.csv` (what the engine reads), `ground_truth.csv` and `persons.csv` (the oracle, never read by the engine) and `manifest.json`.

The default run gives about 4,200 claims, 5,000 people and 7,500 records across the three sources. An exact ID lookup links about two thirds of the record pairs that truly belong to one person. That figure depends on how much mess the generator plants, so it describes the demo, not the Fund. The real baseline only comes from a pilot on Fund data.

Planted fragmentation: missing, mistyped and reissued ID numbers, renewed passports, married and double-barrelled surnames, real South African spelling variants, short names and initials, swapped name order, missing or swapped birth dates, and phone numbers, bank accounts and addresses that changed after the claim.

Names are drawn within language groups (Nguni, Sotho-Tswana, Tsonga-Venda, Afrikaans, Indian) and for migrant workers from Mozambique, Lesotho and Zimbabwe. Employers and claim numbers (`SYN-…`) are clearly fictional.

## Design

### Two stages

The engine's ingest is deliberately exact: one object per source key, ambiguous links rejected. That is right for ingest and stays unchanged. Resolution is a separate batch stage that reads ingested source records and proposes which belong to the same person.

### Objects

| Object | What it is |
|---|---|
| SourceRecord | One row from one Fund system as received. Never edited |
| Person | A resolved individual |
| MatchCandidate | A proposed link between a source record and a person: score, reasons, engine version, status. An object, because links in this engine cannot carry properties |
| Claim | A COIDA claim with its amount owed |
| ContactPoint | Phone, address or bank account, with source and dates |
| TraceCase | The work item for one unpaid claim |
| TraceAttempt | One attempt to reach someone: channel, outcome, date, official |

### Actions

Each goes through the engine's action gate: approval where set, proposer and approver different, row locks, audit in the same transaction.

| Action | Effect |
|---|---|
| ConfirmMatch / RejectMatch | An official accepts or rejects a MatchCandidate. A rejected pair is never proposed again |
| MergePersons / SplitPerson | Reversible. A merge keeps both persons and records the link; nothing is deleted |
| LogTraceAttempt | Records a contact attempt and its outcome |
| MarkTraced / ReferForPayment | Closes a case with its evidence and hands it to the Fund's payment process |

### Resolution engine

1. Standardise: SA ID checksum, date of birth and sex from the ID, name normalisation, phones to one format.
2. Deterministic rules: same valid ID; an invalid ID one digit away from a valid one with the same birth date and a close name.
3. Probabilistic linkage with Splink (Fellegi-Sunter) on DuckDB for the rest, with blocking so it scales.
4. Clustering above a threshold; a middle band goes to an official.
5. Trace confidence per person from the freshest contact and how many sources agree.

Design reference, not code: `/Users/luzuko/City Power COJ Electrification/app/resolution/`. Do not copy its merge, which deletes rows, or its audit hash chain, which is not safe under concurrent writes.

## Constraints

- The Fund is the only customer. Beneficiaries are never charged.
- No external data the Fund has not authorised. Tax records are confidential by law.
- Beneficiary data includes health information under POPIA: pseudonymise for a pilot, minimise fields, keep it in South Africa.
- Kept separate from COIDAflow, which acts for employers in their dealings with the Fund. Declare the relationship when pitching.
- Client material says "ontology-based platform", never Palantir or Foundry.
