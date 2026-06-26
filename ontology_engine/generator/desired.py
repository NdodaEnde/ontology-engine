"""Desired state: read the registry (object_type + property) into TableDefs.

Every object table carries an implicit managed `id uuid PRIMARY KEY` so the
diff never mistakes it for an out-of-band column to drop."""

from psycopg.rows import dict_row

from .model import PG_TYPE, ColumnDef, TableDef

ID_COLUMN = ColumnDef(name="id", pg_type="uuid", required=True, indexed=False)


def desired_tables(conn) -> dict:
    """Return {backing_table: TableDef} describing what the registry wants."""
    cur = conn.cursor(row_factory=dict_row)
    cur.execute("SELECT id, api_name, backing_table FROM object_type")
    tables = {}
    for ot in cur.fetchall():
        t = TableDef(name=ot["backing_table"], api_name=ot["api_name"])
        t.columns[ID_COLUMN.name] = ID_COLUMN
        tables[ot["backing_table"]] = (ot["id"], t)

    cur.execute(
        "SELECT object_type_id, api_name, data_type, required, indexed, pii_flag FROM property"
    )
    by_ot = {}
    for p in cur.fetchall():
        by_ot.setdefault(p["object_type_id"], []).append(p)

    out = {}
    for backing_table, (ot_id, t) in tables.items():
        for p in by_ot.get(ot_id, []):
            t.columns[p["api_name"]] = ColumnDef(
                name=p["api_name"],
                pg_type=PG_TYPE[p["data_type"]],
                required=p["required"],
                indexed=p["indexed"],
                pii=p["pii_flag"],
            )
        out[backing_table] = t
    return out
