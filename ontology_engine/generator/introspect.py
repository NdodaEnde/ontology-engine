"""Actual state: read a tenant DB's real schema via information_schema / pg_*.

Scoped to the generator's own tables (those recorded in generated_table). The
generator never reads or touches fixtures or hand-made tables."""

from psycopg.rows import dict_row, tuple_row

from .model import normalize_actual_type


def known_tables(conn, kind: str = "object") -> dict:
    """{backing_table: object_type_api_name} the generator has created before,
    for the given kind ('object' or 'join')."""
    cur = conn.cursor(row_factory=dict_row)
    cur.execute(
        "SELECT backing_table, object_type_api_name FROM generated_table WHERE kind = %s",
        (kind,),
    )
    return {r["backing_table"]: r["object_type_api_name"] for r in cur.fetchall()}


def actual_columns(conn, table: str) -> dict:
    """{column_name: {"pg_type":..., "required": bool}} for a physical table."""
    cur = conn.cursor(row_factory=dict_row)
    cur.execute(
        """SELECT column_name, data_type, is_nullable
             FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = %s""",
        (table,),
    )
    return {
        r["column_name"]: {
            "pg_type": normalize_actual_type(r["data_type"]),
            "required": r["is_nullable"] == "NO",
        }
        for r in cur.fetchall()
    }


def index_exists(conn, name: str) -> bool:
    cur = conn.cursor(row_factory=tuple_row)
    cur.execute(
        "SELECT 1 FROM pg_indexes WHERE schemaname = 'public' AND indexname = %s",
        (name,),
    )
    return cur.fetchone() is not None


def row_count(conn, table: str) -> int:
    """Used to decide whether adding a NOT NULL column is safe (empty) or needs a
    backfill (populated). Row-factory-agnostic (callers may use dict_row)."""
    cur = conn.cursor(row_factory=tuple_row)
    cur.execute(f'SELECT count(*) FROM "{table}"')
    return cur.fetchone()[0]
