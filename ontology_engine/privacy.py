"""Personal-information handling: the register, redaction, and subject access.

Generic mechanism, not South African law. POPIA's record of processing and
GDPR's Article 30 register want the same facts, and both are derivable from the
registry — which already knows which properties are personal because the schema
generator used that same flag to decide what to mask. Deriving the register from
the registry means it cannot drift from what the database actually enforces,
which is the usual failure of a hand-maintained data inventory.

THE LEAK THIS MODULE CLOSED: `audit_log.before_state` / `after_state` are JSON
snapshots of object rows, and the proposal store holds action parameters. Both
therefore contain the very values that column masking removes from the object
tables — and neither is covered by RLS, because they are fixture tables. A
caller with no PII clearance could read a masked `drug_text` straight out of the
audit trail. Masking that holds on one path and not another is not masking.
"""

from psycopg.rows import dict_row

REDACTED = "[redacted]"

# Health information is SPECIAL personal information under POPIA s26, and
# sensitive under GDPR Article 9. Core cannot know which properties are health
# data — that is a pack's judgement — so the register reports the flag the pack
# set and leaves the classification to the accompanying policy document.
PERSONAL = "personal"


def personal_properties(conn) -> dict:
    """{object_type api_name: {property api_names flagged personal}}."""
    cur = conn.cursor(row_factory=dict_row)
    cur.execute(
        """SELECT o.api_name AS object_type, p.api_name AS property
             FROM property p JOIN object_type o ON o.id = p.object_type_id
            WHERE p.pii_flag""")
    out = {}
    for row in cur.fetchall():
        out.setdefault(row["object_type"], set()).add(row["property"])
    return out


def personal_params(conn) -> dict:
    """{action api_name: {parameter names the pack declared as personal}}.

    Parameters cannot be derived from properties — an action's inputs are not
    necessarily an object's columns — so the pack declares them explicitly,
    exactly as it declares which properties are personal."""
    cur = conn.cursor(row_factory=dict_row)
    cur.execute("SELECT api_name, pii_params FROM action_type")
    return {r["api_name"]: set(r["pii_params"] or []) for r in cur.fetchall()}


def redact(state, personal) -> dict:
    """Replace personal VALUES, keep the keys.

    Keeping the keys matters: "this field changed, and you may not see it" is a
    usable audit trail, while dropping the key entirely reads as though the field
    was never touched — which would make the redaction itself misleading."""
    if not state or not personal:
        return state
    return {k: (REDACTED if k in personal else v) for k, v in state.items()}


# --- the register ------------------------------------------------------------
def personal_data_register(conn) -> dict:
    """What personal information this deployment holds, and where.

    Generated, never hand-maintained: the same `pii_flag` that produces this row
    is what the generator used to withhold the column from the general role, so
    the register and the enforcement cannot disagree.

    Purpose, lawful basis and retention are POLICY, not schema. They are reported
    as declared-or-missing rather than invented, because a register that guesses
    a lawful basis is worse than one that admits it is incomplete.
    """
    cur = conn.cursor(row_factory=dict_row)
    cur.execute(
        """SELECT o.api_name AS object_type, o.backing_table, o.pack_id, o.description,
                  p.api_name AS property, p.data_type, p.indexed
             FROM property p JOIN object_type o ON o.id = p.object_type_id
            WHERE p.pii_flag
            ORDER BY o.api_name, p.api_name""")

    holdings = {}
    for row in cur.fetchall():
        entry = holdings.setdefault(row["object_type"], {
            "object_type": row["object_type"],
            "backing_table": row["backing_table"],
            "pack": row["pack_id"],
            "purpose": row["description"] or None,
            "personal_properties": [],
        })
        entry["personal_properties"].append(
            {"property": row["property"], "data_type": row["data_type"]})

    cur.execute("SELECT api_name, pii_params, side_effect FROM action_type "
                "WHERE pii_params IS NOT NULL AND pii_params <> '[]'::jsonb")
    actions = [{"action": r["api_name"], "personal_parameters": list(r["pii_params"]),
                "purpose": r["side_effect"]} for r in cur.fetchall()]

    cur.execute("SELECT api_name, adapter, description FROM source_system ORDER BY api_name")
    sources = [dict(r) for r in cur.fetchall()]

    return {
        "object_types": list(holdings.values()),
        "actions": actions,
        "sources": sources,
        "governance_stores": [
            {"store": "audit_log",
             "contains": "before/after snapshots of changed objects, so it may hold any "
                         "personal property of the object it references",
             "control": "personal values are redacted for callers without PII clearance"},
            {"store": "proposal",
             "contains": "action parameters as submitted",
             "control": "parameters the pack declared personal are redacted without clearance"},
            {"store": "ingest_reject",
             "contains": "the RAW source record that failed, verbatim",
             "control": "no redaction — see the warning in POPIA.md"},
        ],
        "undeclared": {
            "note": "purpose, lawful basis and retention are policy, not schema; "
                    "any object type below has no declared purpose",
            "object_types_without_purpose": sorted(
                name for name, e in holdings.items() if not e["purpose"]),
        },
    }


# --- subject access (POPIA s23 / GDPR Art. 15) -------------------------------
def subject_access_report(conn, type_api: str, obj_id: str) -> dict:
    """Everything held about one data subject: the record, what links to it, and
    every change ever made to any of it.

    This is the query a subject-access request reduces to, and it is answerable
    only because the audit trail carries a polymorphic (target_type, target_id)
    reference — the same soft reference that made the audit log generic makes it
    searchable by subject."""
    from .runtime import repository as repo

    cur = conn.cursor(row_factory=dict_row)
    table = repo._object_table(cur, type_api)
    cur.execute(f'SELECT * FROM "{table}" WHERE id::text = %s', (str(obj_id),))
    subject = cur.fetchone()
    if subject is None:
        raise repo.NotFound(f"no {type_api} {obj_id}")

    # Objects that point AT this one, via any declared link.
    cur.execute(
        """SELECT lt.api_name, lt.fk_property, lt.cardinality,
                  t.api_name AS to_type, t.backing_table AS to_table
             FROM link_type lt
             JOIN object_type f ON f.id = lt.from_type
             JOIN object_type t ON t.id = lt.to_type
            WHERE f.api_name = %s AND lt.join_mechanism = 'fk_column'
              AND lt.cardinality = 'one_to_many'""", (type_api,))
    related = {}
    targets = [(type_api, str(obj_id))]
    for link in cur.fetchall():
        cur.execute(
            f'SELECT * FROM "{link["to_table"]}" WHERE "{link["fk_property"]}"::text = %s',
            (str(obj_id),))
        rows = cur.fetchall()
        if rows:
            related[link["api_name"]] = {"type": link["to_type"], "records": rows}
            targets.extend((link["to_type"], str(r["id"])) for r in rows)

    # Every change to the subject OR anything linked to it.
    history = []
    for target_type, target_id in targets:
        cur.execute(
            "SELECT created_at, action_api_name, actor, target_type, target_id, "
            "       before_state, after_state "
            "FROM audit_log WHERE target_type = %s AND target_id = %s "
            "ORDER BY created_at", (target_type, target_id))
        history.extend(cur.fetchall())
    history.sort(key=lambda r: r["created_at"])

    # Where it came from — provenance is part of "what do you hold about me".
    # Paired arrays rather than a row-value IN, which psycopg cannot compose.
    tables = [repo._object_table(cur, t) for t, _ in targets]
    ids = [i for _, i in targets]
    cur.execute(
        "SELECT source_system, feed, target_table, first_seen, last_seen FROM ingest_record "
        "WHERE (target_table, target_id) IN (SELECT * FROM unnest(%s::text[], %s::text[]))",
        (tables, ids))
    provenance = cur.fetchall()

    return {
        "subject": {"type": type_api, "id": str(obj_id), "record": subject},
        "related": related,
        "history": history,
        "provenance": provenance,
    }
