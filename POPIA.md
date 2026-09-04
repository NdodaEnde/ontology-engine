# POPIA position

For a client's Information Officer, CIO or infosec reviewer. It states what the
platform does, what it does not do, and which obligations remain the client's.

**Not legal advice.** The technical controls below are implemented and tested;
the contractual and policy items need your own legal sign-off.

## Who is who

Under POPIA (Act 4 of 2013):

| Role | Who | Meaning |
|---|---|---|
| **Responsible party** | **The client** (e.g. the hospital) | Determines why and how personal information is processed. Owns the lawful basis, the retention policy, and the relationship with the data subject. |
| **Operator** | **Progno Labs** | Processes on the responsible party's behalf and on their instruction only (s21). |
| **Data subject** | The patient | |

The client remains the responsible party throughout. We never determine the
purpose of processing, and we do not process for our own purposes — no
analytics across clients, no model training on client data, no secondary use.

**s21 requires a written operator agreement** obliging us to maintain the s19
security measures described here. That contract is a prerequisite to any data
transfer, not a formality to follow it.

## What is processed, and how it is classified

Health information is **special personal information** (s26), processed under
the s32 exemption for healthcare institutions and the professionals working
within them.

The register is **generated**, not hand-maintained:

```
GET /privacy/register
```

It reads the same `pii_flag` that the schema generator used to decide which
columns to withhold, so the inventory cannot drift from what the database
actually enforces. A hand-kept register that disagrees with production is the
normal failure mode; this one cannot.

It also reports what has **not** been declared — object types with no stated
purpose appear under `undeclared`, because a register that invents a lawful
basis is worse than one that admits a gap.

### A property worth knowing for capacity work

For bed-occupancy and theatre analysis, **nothing on `ward`, `bed` or
`encounter` is personally identifying** except `discharge_disposition`.
Admission times, ward, bed and discipline are operational facts; identity sits
behind `patient`, whose identifying columns are masked.

An analyst can therefore compute occupancy, length of stay and turn-aways across
the whole hospital **without being able to see whose admissions they are** — and
that is enforced by Postgres, not by a policy asking them not to look. For a
first engagement, a pseudonymised extract makes this stronger still: we do not
need names to answer a capacity question.

## The eight conditions

| Condition | How it is met | Where |
|---|---|---|
| **Accountability** (s8) | Client is responsible party; operator duties in contract | contract |
| **Processing limitation** (s9–12) | Only the fields a declared purpose needs; ingest maps an explicit field list and ignores everything else | `source_mapping.field_map` |
| **Purpose specification** (s13–14) | Purpose declared per object type; **retention is a client policy decision** — see gaps | `/privacy/register` |
| **Further processing** (s15) | No secondary use. Database-per-client makes cross-client processing structurally impossible, not merely prohibited | tenancy model |
| **Information quality** (s16) | Coercion validates against declared types; anything unreadable is rejected with a reason, never silently nulled | `ingest_reject` |
| **Openness** (s17–18) | Generated register; notification to data subjects is the client's obligation | `/privacy/register` |
| **Security safeguards** (s19–22) | Below | |
| **Data subject participation** (s23–25) | Subject access implemented; correction via audited actions — see gaps on deletion | `/privacy/subject/{type}/{id}` |

## Security safeguards (s19)

Implemented and covered by tests:

- **Physical tenant isolation.** One database per client. There is no
  `client_id` column anywhere, so cross-client access is not a query away — it
  is a different database.
- **Authentication.** Bearer tokens; scrypt-hashed passwords with per-user
  salt; failed-login throttling by username and address.
- **Authority read live.** Roles are resolved from the database on *every*
  request, so revoking access or disabling an account takes effect on the next
  call, not at token expiry.
- **Column-level masking.** Personal columns are withheld from the general role
  by Postgres grants and row-level security. The API cannot over-share, because
  it never receives the values.
- **Redaction on every path.** The audit trail and the approval store hold
  snapshots and parameters, so they redact personal values for callers without
  clearance. *(This was a real gap, found while preparing this document and
  closed — see `test_privacy.py`.)*
- **Complete audit trail.** Every mutation writes an append-only audit row in
  the same transaction as the change. A database trigger blocks UPDATE and
  DELETE on it, so the record cannot be revised even by the table owner.
- **Separation of duties.** A gated action requires a second person; the
  proposer may not approve their own request.
- **Logs carry no personal information.** Query parameters are logged as names
  only, so `?sa_id=…` records `sa_id` and never the value.
- **Breach notification (s22)** is contractual: we notify the client without
  undue delay; the client notifies the Regulator and data subjects.

## Subject access (s23)

```
GET /privacy/subject/{type}/{id}
```

Returns the record, everything linked to it, every change ever made to any of
it, and which source system it arrived from. Answerable at all because the audit
trail carries a polymorphic subject reference.

Answering a request is itself privileged — it returns unredacted personal
information by definition — so it requires PII clearance and is logged like any
other access.

## Gaps, stated plainly

An honest list is more useful to a reviewer than a clean one.

1. **Deletion (s24) conflicts with the append-only audit log, and this needs a
   decision.** A data subject may demand deletion of inaccurate or irrelevant
   information. We can erase the object record, but the audit trail retains
   before/after snapshots — deliberately, because an audit log that can be
   edited is not an audit log. The usual resolution is that audit records are
   retained under a separate legal obligation and are not subject to erasure.
   **That position needs your legal sign-off, and it should be written into the
   operator agreement before any data arrives.**
2. ~~`ingest_reject` stores raw source records verbatim~~ — **closed
   2026-08-18: the reject store redacts at write.** A stored payload keeps
   every KEY (so "did the client rename the column?" is still answerable) and
   keeps a VALUE only when the registry says it is safe: the field maps to a
   non-personal property, or the mapping's `reject_keep` explicitly declares it
   (e.g. an HL7 message control id, kept for traceability — and a `reject_keep`
   entry naming a personal field is refused at load). Reject *reasons* are
   covered too: a coercion failure on a personal field withholds the value from
   the message. The raw value is never stored, so there is nothing to purge.
   Residual: the natural_key column is withheld when a natural-key property is
   personal; link-resolution reasons quote match values, which are master-data
   codes — a deployment must not anchor a link on a personal identifier.
3. **No automated retention enforcement.** Retention periods are policy and are
   not yet applied by the platform. Nothing expires on its own.
4. **Backups are unredacted copies.** They contain personal information and are
   subject to the same retention and deletion policy as the live database. A
   deletion process that ignores backups is not complete.
5. **No data-protection impact assessment.** Where a client requires one, it is
   the responsible party's document; we supply the technical annex.
6. **Transborder flows (s72).** Data stays in South Africa when deployed in
   `af-south-1`. Any other region requires an s72 analysis.
7. **Password reset, minimum length (12, `OE_MIN_PASSWORD_LENGTH`), optional
   maximum age (`OE_PASSWORD_MAX_AGE_DAYS`) and refresh tokens are built.**
   Reset links go out by e-mail (`notify.py`), so the mail service is a data
   flow to declare. Still open: MFA.

## What we ask a client to bring

- The named **Information Officer** and the person who signs off data leaving
  their estate.
- The **lawful basis and retention period** for each category of information in
  scope — we cannot determine these.
- Whether the first extract can be **pseudonymised**. For capacity work it can,
  and it removes most of this conversation.
