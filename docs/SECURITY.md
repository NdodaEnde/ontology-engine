# Security and threat model

How to reason about security in this codebase. The data protection position is in [POPIA](../POPIA.md) and running it safely is in [OPERATIONS](../OPERATIONS.md).

## What we protect

1. **Personal and health information,** which is special personal information under POPIA.
2. **The audit trail.** If it can be edited, nothing else we claim holds.
3. **The wall between clients.**

## Trust boundaries

- **The database is the boundary, not the API.** Assume Python has a bug: Postgres roles, row-level security and column grants must still hold.
- **The caller is never believed.** Roles are read from the database on every request.
- **An LLM is an untrusted caller.** It gets the same scope, gate and audit as the person using it.
- **Source feeds are untrusted input.** Bad rows are rejected with a reason, and personal values in rejects are redacted.

## Threats and the tests that hold the line

| Threat | Test |
|---|---|
| Someone without clearance sees personal data, by any route | `test_privacy.py`, `test_db_redaction.py`, `test_runtime.py` |
| Someone sees rows outside their scope | `test_row_scope.py` |
| Someone approves their own request | `test_separation_of_duties.py` |
| A change happens without a record, or the record is altered | `test_transaction_atomicity.py`, `test_append_only_audit.py` |
| An approval runs twice, or on stale facts | `test_exactly_once.py`, `test_revalidation.py` |
| A caller claims an identity, or keeps access after it is revoked | `test_auth.py`, `test_sso.py` |

A change that weakens one of these tests is a security change. Say so, and ask.

## Rules for code

- A new path that returns data (view, export, log, metric) needs a redaction test.
- Fail closed: no actor, no grant or a bad declaration returns nothing.
- Logs carry parameter names, never values.
- No outside call while holding a lock.

## Not a concern

- Local and demo credentials (`postgres:postgres`, `demo-password`) protect synthetic data only.
- Missing production settings are warnings in development on purpose. `OE_ENV=production` makes them fatal.
- High availability is out of scope today. See `ARCHITECTURE.md`, section 6.
