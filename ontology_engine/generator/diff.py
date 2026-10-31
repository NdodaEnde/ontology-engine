"""Diff desired vs actual and CLASSIFY every change by risk.

The classification is the load-bearing safety mechanism — it decides what may
apply unattended and what must be approved by a human before it touches a
client's data.

  SAFE            additive and reversible-ish: create table, add nullable
                  column, add/drop index, drop NOT NULL, add NOT NULL to an
                  EMPTY table, add a (nullable) link FK column, create a join
                  table, all RLS/grant changes.
  NEEDS_BACKFILL  requires existing data to be filled first: add NOT NULL
                  column to a POPULATED table, set NOT NULL on an existing
                  column.
  DESTRUCTIVE     loses data or structure: drop column, drop table, drop join
                  table, change a column's type.

ORDERING matters and is enforced here by phases:
  1. STRUCTURAL — table creates, column changes, link FK columns, join tables.
     Every referenced table/column physically exists by the end of this phase.
  2. RLS — enable/policy/grants, computed over the FINAL desired column set, so
     a GRANT never names a column that hasn't been created yet.
"""

from . import history, rls
from .desired import desired_join_tables, desired_tables
from .introspect import actual_columns, index_exists, known_tables, row_count
from .model import Change, Risk


def diff(conn) -> list:
    """Return the ordered list of Changes to bring this DB to the desired state.
    Empty list == already in desired state (no-op)."""
    desired = desired_tables(conn)
    known = known_tables(conn, "object")

    structural = []   # phase 1
    rls_changes = []  # phase 2

    # --- table creates / drops -------------------------------------------------
    for backing_table, t in sorted(desired.items()):
        if backing_table not in known:
            structural.append(Change(
                kind="create_table", table=backing_table, risk=Risk.SAFE,
                reason="new object type in registry", detail={"table": t},
            ))

    for backing_table in sorted(set(known) - set(desired)):
        structural.append(Change(
            kind="drop_table", table=backing_table, risk=Risk.DESTRUCTIVE,
            reason="object type removed from registry — dropping the table loses all its rows",
            detail={},
        ))

    # --- column-level diff for tables present in both --------------------------
    for backing_table in sorted(set(desired) & set(known)):
        t = desired[backing_table]
        actual = actual_columns(conn, backing_table)
        populated = row_count(conn, backing_table) > 0

        # adds (link FK columns are handled in the link phase, not here)
        for col_name, col in t.columns.items():
            if col_name in actual or col.is_link_fk:
                continue
            if col.required and populated:
                risk, reason = Risk.NEEDS_BACKFILL, (
                    "new required column on a populated table — existing rows need values first")
            else:
                risk, reason = Risk.SAFE, "new column"
            structural.append(Change(
                kind="add_column", table=backing_table, risk=risk, reason=reason,
                detail={"column": col, "populated": populated},
            ))

        # drops (covers removed properties AND removed link FK columns)
        for col_name in actual:
            if col_name not in t.columns:
                structural.append(Change(
                    kind="drop_column", table=backing_table, risk=Risk.DESTRUCTIVE,
                    reason="column removed from registry — dropping it loses that data",
                    detail={"column": col_name},
                ))

        # type / nullability for ordinary columns in both
        for col_name, col in t.columns.items():
            if col_name not in actual or col.is_link_fk:
                continue
            a = actual[col_name]
            if a["pg_type"] != col.pg_type:
                structural.append(Change(
                    kind="alter_type", table=backing_table, risk=Risk.DESTRUCTIVE,
                    reason=f"type change {a['pg_type']} -> {col.pg_type} may lose or fail to cast data",
                    detail={"column": col, "from": a["pg_type"], "to": col.pg_type},
                ))
            if col.required and not a["required"]:
                risk, reason = (
                    (Risk.NEEDS_BACKFILL, "setting NOT NULL on a populated column — nulls must be filled first")
                    if populated else (Risk.SAFE, "setting NOT NULL on an empty table")
                )
                structural.append(Change(
                    kind="set_not_null", table=backing_table, risk=risk, reason=reason,
                    detail={"column": col_name},
                ))
            if (not col.required) and a["required"]:
                structural.append(Change(
                    kind="drop_not_null", table=backing_table, risk=Risk.SAFE,
                    reason="relaxing NOT NULL", detail={"column": col_name},
                ))

        # indexes for ordinary columns
        for col_name, col in t.columns.items():
            if col.is_link_fk:
                continue
            idx = t.index_name(col_name)
            have = index_exists(conn, idx)
            if col.indexed and not have:
                structural.append(Change(
                    kind="add_index", table=backing_table, risk=Risk.SAFE,
                    reason="property marked indexed", detail={"column": col_name, "index": idx},
                ))
            if (not col.indexed) and have:
                structural.append(Change(
                    kind="drop_index", table=backing_table, risk=Risk.SAFE,
                    reason="property no longer indexed", detail={"column": col_name, "index": idx},
                ))

    # --- link reconciliation (runs after every object table exists) ------------
    # FK columns: a new table has none yet; an existing one may be missing some.
    for backing_table, t in sorted(desired.items()):
        for col_name, col in t.columns.items():
            if not col.is_link_fk:
                continue
            exists = backing_table in known and col_name in actual_columns(conn, backing_table)
            if not exists:
                structural.append(Change(
                    kind="add_fk_column", table=backing_table, risk=Risk.SAFE,
                    reason=f"link FK column referencing {col.ref_table}",
                    detail={"column": col, "ref_table": col.ref_table,
                            "unique": col.unique, "index": t.index_name(col_name)},
                ))

    # join tables
    desired_jt = desired_join_tables(conn)
    known_jt = known_tables(conn, "join")
    for name, jt in sorted(desired_jt.items()):
        if name not in known_jt:
            structural.append(Change(
                kind="create_join_table", table=name, risk=Risk.SAFE,
                reason="many-to-many link join table", detail={"join": jt},
            ))
    for name in sorted(set(known_jt) - set(desired_jt)):
        structural.append(Change(
            kind="drop_join_table", table=name, risk=Risk.DESTRUCTIVE,
            reason="link removed from registry — dropping the join table loses its relationships",
            detail={},
        ))

    # --- RLS phase (over the FINAL desired column set) -------------------------
    for backing_table, t in sorted(desired.items()):
        if backing_table not in known:
            rls_changes.extend(rls.changes_for_new_table(t))
        else:
            rls_changes.extend(rls.changes_for_existing_table(conn, t))

    # --- history phase: every generated table keeps its versions -------------
    history_changes = []
    for backing_table, t in sorted(desired.items()):
        if backing_table not in known:
            history_changes.extend(history.changes_for_new_table(t))
        else:
            history_changes.extend(history.changes_for_existing_table(conn, t))

    return structural + rls_changes + history_changes
