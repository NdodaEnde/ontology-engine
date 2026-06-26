"""Diff desired vs actual and CLASSIFY every change by risk.

The classification is the load-bearing safety mechanism — it decides what may
apply unattended and what must be approved by a human before it touches a
client's data.

  SAFE            additive and reversible-ish: create table, add nullable
                  column, add/drop index, drop NOT NULL, add NOT NULL to an
                  EMPTY table.
  NEEDS_BACKFILL  requires existing data to be filled first: add NOT NULL
                  column to a POPULATED table, set NOT NULL on an existing
                  column.
  DESTRUCTIVE     loses data or structure: drop column, drop table, change a
                  column's type.
"""

from . import rls
from .desired import desired_tables
from .introspect import actual_columns, index_exists, known_tables, row_count
from .model import Change, Risk


def diff(conn) -> list:
    """Return the ordered list of Changes to bring this DB to the desired state.
    Empty list == already in desired state (no-op)."""
    desired = desired_tables(conn)
    known = known_tables(conn)
    changes = []

    # --- table creates / drops -------------------------------------------------
    for backing_table, t in sorted(desired.items()):
        if backing_table not in known:
            changes.append(Change(
                kind="create_table", table=backing_table, risk=Risk.SAFE,
                reason="new object type in registry",
                detail={"table": t},
            ))
            # a fresh table needs its full RLS set, derived from desired
            changes.extend(rls.changes_for_new_table(t))

    for backing_table in sorted(set(known) - set(desired)):
        changes.append(Change(
            kind="drop_table", table=backing_table, risk=Risk.DESTRUCTIVE,
            reason="object type removed from registry — dropping the table loses all its rows",
            detail={},
        ))

    # --- column-level diff for tables present in both --------------------------
    for backing_table in sorted(set(desired) & set(known)):
        t = desired[backing_table]
        actual = actual_columns(conn, backing_table)
        populated = row_count(conn, backing_table) > 0

        # columns to add
        for col_name, col in t.columns.items():
            if col_name in actual:
                continue
            if col.required and populated:
                risk, reason = Risk.NEEDS_BACKFILL, (
                    "new required column on a populated table — existing rows need values first")
            else:
                risk, reason = Risk.SAFE, "new column"
            changes.append(Change(
                kind="add_column", table=backing_table, risk=risk, reason=reason,
                detail={"column": col, "populated": populated},
            ))

        # columns to drop (anything physical not in the desired set)
        for col_name in actual:
            if col_name not in t.columns:
                changes.append(Change(
                    kind="drop_column", table=backing_table, risk=Risk.DESTRUCTIVE,
                    reason="column removed from registry — dropping it loses that data",
                    detail={"column": col_name},
                ))

        # columns in both: type / nullability changes
        for col_name, col in t.columns.items():
            if col_name not in actual:
                continue
            a = actual[col_name]
            if a["pg_type"] != col.pg_type:
                changes.append(Change(
                    kind="alter_type", table=backing_table, risk=Risk.DESTRUCTIVE,
                    reason=f"type change {a['pg_type']} -> {col.pg_type} may lose or fail to cast data",
                    detail={"column": col, "from": a["pg_type"], "to": col.pg_type},
                ))
            if col.required and not a["required"]:
                risk, reason = (
                    (Risk.NEEDS_BACKFILL, "setting NOT NULL on a populated column — nulls must be filled first")
                    if populated else (Risk.SAFE, "setting NOT NULL on an empty table")
                )
                changes.append(Change(
                    kind="set_not_null", table=backing_table, risk=risk, reason=reason,
                    detail={"column": col_name},
                ))
            if (not col.required) and a["required"]:
                changes.append(Change(
                    kind="drop_not_null", table=backing_table, risk=Risk.SAFE,
                    reason="relaxing NOT NULL", detail={"column": col_name},
                ))

        # indexes
        for col_name, col in t.columns.items():
            idx = t.index_name(col_name)
            have = index_exists(conn, idx)
            if col.indexed and not have:
                changes.append(Change(
                    kind="add_index", table=backing_table, risk=Risk.SAFE,
                    reason="property marked indexed", detail={"column": col_name, "index": idx},
                ))
            if (not col.indexed) and have:
                changes.append(Change(
                    kind="drop_index", table=backing_table, risk=Risk.SAFE,
                    reason="property no longer indexed", detail={"column": col_name, "index": idx},
                ))

        # RLS / PII column-grant reconciliation for this existing table
        changes.extend(rls.changes_for_existing_table(conn, t))

    return changes
