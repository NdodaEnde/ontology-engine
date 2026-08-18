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
    return {r["api_name"]: set(r["pii_params"]) for r in cur.fetchall()}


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
                "WHERE pii_params <> '[]'::jsonb")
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
             "contains": "before/after snapshots of changed objects and action parameters, "
                         "so it may hold any personal property or personal parameter",
             "control": "enforced by the database: callers without PII clearance hold "
                        "SELECT only on audit_log_redacted, which redacts personal values "
                        "using the same registry flags column masking enforces"},
            {"store": "proposal",
             "contains": "action parameters as submitted",
             "control": "enforced by the database: callers without PII clearance hold "
                        "SELECT only on proposal_redacted"},
            {"store": "ingest_reject",
             "contains": "the source record that failed, with every key and only "
                         "the values the registry declares safe",
             "control": "redacted at write: fields mapped to non-personal properties "
                        "and declared reject_keep fields survive verbatim; every other "
                        "value is withheld before it is stored"},
        ],
        "undeclared": {
            "note": "purpose, lawful basis and retention are policy, not schema; "
                    "any object type below has no declared purpose",
            "object_types_without_purpose": sorted(
                name for name, e in holdings.items() if not e["purpose"]),
        },
    }


# --- subject access (POPIA s23 / GDPR Art. 15) -------------------------------
def _all_pages(fetch_page) -> list:
    """Drain a paged read completely. A subject-access response is a legal
    disclosure — a page cap that silently truncates it would be an incomplete
    answer presented as complete, which is worse than an error."""
    from .runtime.repository import MAX_LIMIT

    rows, offset = [], 0
    while True:
        page = fetch_page(MAX_LIMIT, offset)
        rows.extend(page)
        if len(page) < MAX_LIMIT:
            return rows
        offset += MAX_LIMIT


def subject_access_report(conn, type_api: str, obj_id: str, actor=None) -> dict:
    """Everything held about one data subject: the record, every object linked
    to it through ANY declared link — every shape, both directions — and every
    change ever made to any of it.

    Deliberately built on the same repository reads every other caller uses
    (as the PII-cleared role: the endpoint already requires that clearance).
    A hand-rolled variant here would silently diverge from the enforced paths
    as they evolve — and this is the one report where silent divergence becomes
    a legally incomplete disclosure."""
    from .auth import PII_DB_ROLE
    from .runtime import repository as repo

    # Row scoping and a legal disclosure cannot silently mix: rows RLS hides
    # from this actor would simply be MISSING from a report presented as
    # complete — an incomplete legal disclosure wearing a complete one's
    # clothes. The guard covers exactly the types this report can traverse —
    # the subject's own type and everything a link can reach from it — not
    # every scoped type in the registry: scoping a telemetry table must not
    # 403 patient subject-access requests it could never touch.
    cur = conn.cursor(row_factory=dict_row)
    reachable = {type_api} | {
        l["other_type"]
        for t_ in repo.list_types(conn) if t_["api_name"] == type_api
        for l in t_["links"]}
    cur.execute("SELECT api_name FROM object_type "
                "WHERE row_scope_column IS NOT NULL AND api_name = ANY(%s)",
                (list(reachable),))
    scoped = [r["api_name"] for r in cur.fetchall()]
    if scoped:
        cur.execute(
            "SELECT object_type FROM row_scope_grant "
            "WHERE username = %s AND scope_value = '*'", (str(actor or ""),))
        universal = {r["object_type"] for r in cur.fetchall()}
        blocked = sorted(set(scoped) - universal)
        if blocked:
            raise repo.Forbidden(
                f"subject access must be answered by an actor holding the '*' "
                f"row-scope grant on every scoped type; {actor!r} lacks it on: "
                f"{', '.join(blocked)}")

    subject = repo.get_object(conn, PII_DB_ROLE, type_api, obj_id, actor=actor)

    # Every link that touches this type, both directions, all three shapes —
    # the same enumeration the console uses to render traversals.
    my_links = next(
        (t["links"] for t in repo.list_types(conn) if t["api_name"] == type_api), [])

    related, targets = {}, [(type_api, str(obj_id))]
    for link in my_links:
        rows = _all_pages(lambda limit, offset, _l=link: repo.traverse_link(
            conn, PII_DB_ROLE, type_api, obj_id, _l["api_name"], limit, offset,
            actor=actor))
        if rows:
            related[link["api_name"]] = {
                "type": link["other_type"], "direction": link["direction"],
                "records": rows}
            targets.extend((link["other_type"], str(r["id"])) for r in rows)

    cur = conn.cursor(row_factory=dict_row)

    # Every change to the subject OR anything linked to it, one query, ordered
    # in the database. Paired arrays because psycopg cannot compose a row-value IN.
    type_names = [t for t, _ in targets]
    ids = [i for _, i in targets]
    cur.execute(
        "SELECT created_at, action_api_name, actor, target_type, target_id, "
        "       before_state, after_state "
        "  FROM audit_log "
        " WHERE (target_type, target_id) IN (SELECT * FROM unnest(%s::text[], %s::text[])) "
        " ORDER BY created_at, id",
        (type_names, ids))
    history = cur.fetchall()

    # Where it came from — provenance is part of "what do you hold about me".
    # ingest_record references the BACKING TABLE; build the map once from the
    # registry rather than one lookup per related row.
    cur.execute("SELECT api_name, backing_table FROM object_type")
    table_of = {r["api_name"]: r["backing_table"] for r in cur.fetchall()}
    cur.execute(
        "SELECT source_system, feed, target_table, first_seen, last_seen FROM ingest_record "
        "WHERE (target_table, target_id) IN (SELECT * FROM unnest(%s::text[], %s::text[]))",
        ([table_of.get(t, t) for t in type_names], ids))
    provenance = cur.fetchall()

    return {
        "subject": {"type": type_api, "id": str(obj_id), "record": subject},
        "related": related,
        "history": history,
        "provenance": provenance,
    }
