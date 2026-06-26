"""Plan + apply for a SINGLE tenant database.

apply_plan is atomic: the entire delta runs in one transaction (Postgres DDL is
transactional), so a failure rolls the tenant back whole — never half-migrated.
The dangerous risk classes are gated before any SQL runs."""

import hashlib
from dataclasses import dataclass

from psycopg.rows import dict_row

from .diff import diff
from .emit import emit_plan_sql, plan_statements
from .errors import BackfillRequired, DestructiveChangeBlocked
from .model import Risk, max_risk


@dataclass
class Plan:
    changes: list
    sql: str            # combined, annotated, human-reviewable migration text
    statements: list    # individual executable statements (no comments)
    risk_max: Risk

    @property
    def is_noop(self) -> bool:
        return not self.changes

    def has(self, risk: Risk) -> bool:
        return any(c.risk == risk for c in self.changes)


def build_plan(conn) -> Plan:
    changes = diff(conn)
    return Plan(
        changes=changes,
        sql=emit_plan_sql(changes),
        statements=plan_statements(changes),
        risk_max=max_risk([c.risk for c in changes]),
    )


def apply_plan(conn, plan: Plan, *, allow_destructive=False, allow_backfill=False) -> Plan:
    """Apply a plan to one tenant. Returns the plan. Raises (and applies NOTHING)
    if a gated change is present without approval."""
    if plan.is_noop:
        return plan

    # Gate BEFORE touching anything.
    if plan.has(Risk.DESTRUCTIVE) and not allow_destructive:
        raise DestructiveChangeBlocked(
            "plan contains destructive changes; pass allow_destructive=True to approve:\n"
            + plan.sql
        )
    if plan.has(Risk.NEEDS_BACKFILL) and not allow_backfill:
        raise BackfillRequired(
            "plan needs a backfill; pass allow_backfill=True to approve:\n" + plan.sql
        )

    version = hashlib.sha256(plan.sql.encode()).hexdigest()[:12]
    with conn.transaction():
        cur = conn.cursor(row_factory=dict_row)
        # 1. the DDL delta — one statement per execute (psycopg3 extended protocol)
        for stmt in plan.statements:
            cur.execute(stmt)
        # 2. keep generated_table in step with creates/drops (same transaction)
        for c in plan.changes:
            if c.kind == "create_table":
                cur.execute(
                    "INSERT INTO generated_table (backing_table, object_type_api_name, kind) "
                    "VALUES (%s, %s, 'object') ON CONFLICT (backing_table) DO NOTHING",
                    (c.table, c.detail["table"].api_name),
                )
            elif c.kind == "create_join_table":
                cur.execute(
                    "INSERT INTO generated_table (backing_table, object_type_api_name, kind) "
                    "VALUES (%s, %s, 'join') ON CONFLICT (backing_table) DO NOTHING",
                    (c.table, c.detail["join"].name),
                )
            elif c.kind in ("drop_table", "drop_join_table"):
                cur.execute("DELETE FROM generated_table WHERE backing_table = %s", (c.table,))
        # 3. migration history (audit trail of applied DDL)
        cur.execute(
            "INSERT INTO schema_migration (version, sql_text, risk_max) VALUES (%s, %s, %s) "
            "ON CONFLICT (version) DO NOTHING",
            (version, plan.sql, plan.risk_max.value),
        )
    return plan
