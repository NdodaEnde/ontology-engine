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
            if name != "id":
                cols.append("  " + _column_clause(col))
        stmts = [f"CREATE TABLE {t} (\n" + ",\n".join(cols) + "\n)"]
        for name, col in tbl.columns.items():
            if name != "id" and col.indexed:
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

    # --- RLS / PII masking ---------------------------------------------------
    if c.kind == "enable_rls":
        return [
            f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY",
            f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY",
        ]
    if c.kind == "create_policy":
        roles = ", ".join(_ident(r) for r in c.detail["roles"])
        return [f"CREATE POLICY {_ident(c.detail['policy'])} ON {t} "
                f"FOR SELECT TO {roles} USING (true)"]
    if c.kind == "grant_select":
        cols = ", ".join(_ident(col) for col in c.detail["columns"])
        return [f"GRANT SELECT ({cols}) ON {t} TO {_ident(c.detail['role'])}"]
    if c.kind == "revoke_select":
        cols = ", ".join(_ident(col) for col in c.detail["columns"])
        return [f"REVOKE SELECT ({cols}) ON {t} FROM {_ident(c.detail['role'])}"]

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
