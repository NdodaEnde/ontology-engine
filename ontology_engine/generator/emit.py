"""Render Changes to INSPECTABLE SQL — plain, readable DDL a human can review
before it touches a client's database. No opaque ORM magic.

Two outputs from the same changes:
  * change_statements(c) -> individual executable statements (psycopg3 runs one
    statement per execute()).
  * emit_plan_sql(changes) -> the combined, annotated migration text (each
    statement preceded by a comment carrying its risk class and reason), for
    human review and the migration history log.
"""

from .model import Change


def _ident(name: str) -> str:
    """Standard SQL identifier quoting — the output is plain inspectable DDL."""
    return '"' + name.replace('"', '""') + '"'


def _column_clause(col) -> str:
    notnull = " NOT NULL" if col.required else ""
    return f"{_ident(col.name)} {col.pg_type}{notnull}"


def change_statements(c: Change) -> list:
    """One change -> the list of executable SQL statements it expands to."""
    t = _ident(c.table)

    if c.kind == "create_table":
        tbl = c.detail["table"]
        cols = [f"  {_ident('id')} uuid PRIMARY KEY DEFAULT gen_random_uuid()"]
        for name, col in tbl.columns.items():
            # link FK columns are added later (after referenced tables exist)
            if name != "id" and not col.is_link_fk:
                cols.append("  " + _column_clause(col))
        stmts = [f"CREATE TABLE {t} (\n" + ",\n".join(cols) + "\n)"]
        for name, col in tbl.columns.items():
            if name != "id" and not col.is_link_fk and col.indexed:
                stmts.append(f"CREATE INDEX {_ident(tbl.index_name(name))} ON {t} ({_ident(name)})")
        return stmts

    if c.kind == "drop_table":
        return [f"DROP TABLE {t}"]
    if c.kind == "add_column":
        return [f"ALTER TABLE {t} ADD COLUMN {_column_clause(c.detail['column'])}"]
    if c.kind == "drop_column":
        return [f"ALTER TABLE {t} DROP COLUMN {_ident(c.detail['column'])}"]
    if c.kind == "alter_type":
        col = c.detail["column"]
        name = _ident(col.name)
        return [f"ALTER TABLE {t} ALTER COLUMN {name} TYPE {col.pg_type} USING {name}::{col.pg_type}"]
    if c.kind == "set_not_null":
        return [f"ALTER TABLE {t} ALTER COLUMN {_ident(c.detail['column'])} SET NOT NULL"]
    if c.kind == "drop_not_null":
        return [f"ALTER TABLE {t} ALTER COLUMN {_ident(c.detail['column'])} DROP NOT NULL"]
    if c.kind == "add_index":
        return [f"CREATE INDEX {_ident(c.detail['index'])} ON {t} ({_ident(c.detail['column'])})"]
    if c.kind == "drop_index":
        return [f"DROP INDEX IF EXISTS {_ident(c.detail['index'])}"]

    # --- links ---------------------------------------------------------------
    if c.kind == "add_fk_column":
        col = c.detail["column"]
        ref = _ident(c.detail["ref_table"])
        stmts = [f'ALTER TABLE {t} ADD COLUMN {_ident(col.name)} uuid REFERENCES {ref} ("id")']
        if c.detail["unique"]:
            stmts.append(f'ALTER TABLE {t} ADD CONSTRAINT {_ident(col.name + "_uniq")} '
                         f'UNIQUE ({_ident(col.name)})')
        else:
            stmts.append(f'CREATE INDEX {_ident(c.detail["index"])} ON {t} ({_ident(col.name)})')
        return stmts
    if c.kind == "create_join_table":
        jt = c.detail["join"]
        name = _ident(jt.name)
        return [
            f"CREATE TABLE {name} (\n"
            f'  "from_id" uuid NOT NULL REFERENCES {_ident(jt.from_table)} ("id") ON DELETE CASCADE,\n'
            f'  "to_id" uuid NOT NULL REFERENCES {_ident(jt.to_table)} ("id") ON DELETE CASCADE,\n'
            f'  PRIMARY KEY ("from_id", "to_id")\n)',
            # join tables hold only ids (no PII): readable by both app roles,
            # behind RLS, so link traversal works under a scoped role.
            f"ALTER TABLE {name} ENABLE ROW LEVEL SECURITY",
            f"ALTER TABLE {name} FORCE ROW LEVEL SECURITY",
            f'CREATE POLICY {_ident(jt.name + "_read")} ON {name} '
            f'FOR SELECT TO "app_read", "app_pii" USING (true)',
            f'GRANT SELECT ("from_id", "to_id") ON {name} TO "app_read"',
            f'GRANT SELECT ("from_id", "to_id") ON {name} TO "app_pii"',
        ]
    if c.kind == "drop_join_table":
        return [f"DROP TABLE {t}"]

    # --- RLS / PII masking ---------------------------------------------------
    if c.kind == "enable_rls":
        return [
            f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY",
            f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY",
        ]
    if c.kind == "create_policy":
        roles = ", ".join(_ident(r) for r in c.detail["roles"])
        if c.detail.get("scope_column"):
            # Fail closed twice over: no app.actor set -> NULL matches no
            # grant; actor set but no grant -> no rows. '*' is the declared
            # everything-grant. The engine's own connection is not an app role
            # and is untouched by this policy.
            ot = c.detail["scope_object_type"].replace("'", "''")
            col = _ident(c.detail["scope_column"])
            return [f"CREATE POLICY {_ident(c.detail['policy'])} ON {t} "
                    f"FOR SELECT TO {roles} USING (EXISTS ("
                    f"SELECT 1 FROM row_scope_grant g "
                    f"WHERE g.username = current_setting('app.actor', true) "
                    f"AND g.object_type = '{ot}' "
                    f"AND (g.scope_value = '*' OR g.scope_value = {col}::text)))"]
        return [f"CREATE POLICY {_ident(c.detail['policy'])} ON {t} "
                f"FOR SELECT TO {roles} USING (true)"]
    if c.kind == "drop_policy":
        return [f"DROP POLICY {_ident(c.detail['policy'])} ON {t}"]
    if c.kind == "grant_select":
        cols = ", ".join(_ident(col) for col in c.detail["columns"])
        return [f"GRANT SELECT ({cols}) ON {t} TO {_ident(c.detail['role'])}"]
    if c.kind == "revoke_select":
        cols = ", ".join(_ident(col) for col in c.detail["columns"])
        return [f"REVOKE SELECT ({cols}) ON {t} FROM {_ident(c.detail['role'])}"]

    # --- history (generator/history.py) -------------------------------------
    if c.kind == "capture_history":
        name = c.table.replace("'", "''")
        return [
            f"CREATE TRIGGER object_history_capture AFTER INSERT OR UPDATE OR DELETE "
            f"ON {t} FOR EACH ROW EXECUTE FUNCTION object_history_capture()",
            # rows already there become their first version, valid from now
            f"INSERT INTO object_history (table_name, object_id, valid_from, state) "
            f"SELECT '{name}', x.id::text, now(), to_jsonb(x) FROM {t} x "
            f"WHERE NOT EXISTS (SELECT 1 FROM object_history h WHERE h.table_name = '{name}' "
            f"AND h.object_id = x.id::text AND h.valid_to IS NULL)",
        ]

    raise ValueError(f"unknown change kind: {c.kind}")


def plan_statements(changes) -> list:
    """All executable statements for a plan, in order."""
    out = []
    for c in changes:
        out.extend(change_statements(c))
    return out


def emit_plan_sql(changes) -> str:
    """The combined, human-reviewable migration body: an annotated block per change."""
    blocks = []
    for c in changes:
        blocks.append(f"-- [{c.risk.value}] {c.table}: {c.reason}")
        for stmt in change_statements(c):
            blocks.append(stmt + ";")
        blocks.append("")
    return "\n".join(blocks).strip() + ("\n" if blocks else "")
