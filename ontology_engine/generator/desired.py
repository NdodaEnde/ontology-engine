"""Desired state: read the registry (object_type + property + link_type) into
TableDefs and JoinTables.

Every object table carries an implicit managed `id uuid PRIMARY KEY` so the diff
never mistakes it for an out-of-band column to drop.

LINK CONVENTION (locked, because from/to + cardinality + which-side-holds-the-FK
is exactly the thing that's ambiguous in prose):

  join_mechanism = fk_column:
    one_to_one   -> FK column `fk_property` on the FROM table, references TO(id),
                    with a UNIQUE constraint (each TO referenced at most once).
    one_to_many  -> "one FROM, many TO": FK column `fk_property` on the TO table
                    (the many side), references FROM(id), indexed.
    many_to_many -> invalid here; must use join_table.

  join_mechanism = join_table (many-to-many):
    a join table named after the link's api_name, with from_id -> FROM(id) and
    to_id -> TO(id), composite primary key.

FK columns are always uuid and nullable in v1 (a link may be optional), so
adding one is a SAFE change even on a populated table.
"""

from psycopg.rows import dict_row

from .errors import InvalidScopeColumn
from .model import PG_TYPE, ColumnDef, JoinTable, TableDef

ID_COLUMN = ColumnDef(name="id", pg_type="uuid", required=True, indexed=False)


def desired_links(conn) -> list:
    cur = conn.cursor(row_factory=dict_row)
    cur.execute(
        """SELECT lt.api_name, lt.cardinality, lt.join_mechanism, lt.fk_property,
                  fo.backing_table AS from_table, te.backing_table AS to_table
             FROM link_type lt
             JOIN object_type fo ON fo.id = lt.from_type
             JOIN object_type te ON te.id = lt.to_type"""
    )
    return cur.fetchall()


def _fk_column_for(link) -> tuple:
    """Return (table, ColumnDef) for an fk_column link, per the locked convention."""
    col = link["fk_property"]
    if not col:
        raise ValueError(f"link {link['api_name']}: fk_column mechanism requires fk_property")
    card = link["cardinality"]
    if card == "one_to_one":
        table, ref, unique = link["from_table"], link["to_table"], True
    elif card == "one_to_many":
        table, ref, unique = link["to_table"], link["from_table"], False
    else:
        raise ValueError(
            f"link {link['api_name']}: many_to_many requires join_table, not fk_column")
    return table, ColumnDef(
        name=col, pg_type="uuid", required=False, indexed=True,
        is_link_fk=True, ref_table=ref, unique=unique,
    )


def desired_join_tables(conn) -> dict:
    """{join_table_name: JoinTable} for join_table-mechanism links."""
    out = {}
    for link in desired_links(conn):
        if link["join_mechanism"] != "join_table":
            continue
        out[link["api_name"]] = JoinTable(
            name=link["api_name"],
            from_table=link["from_table"],
            to_table=link["to_table"],
        )
    return out


def desired_tables(conn) -> dict:
    """Return {backing_table: TableDef}. Property columns plus any link FK
    columns that live on the table (so they are covered by drop-detection and
    RLS just like any other column)."""
    cur = conn.cursor(row_factory=dict_row)
    cur.execute("SELECT id, api_name, backing_table, row_scope_column FROM object_type")
    tables = {}
    for ot in cur.fetchall():
        t = TableDef(name=ot["backing_table"], api_name=ot["api_name"],
                     scope_column=ot["row_scope_column"])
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

    # fold link FK columns into their owning tables
    for link in desired_links(conn):
        if link["join_mechanism"] != "fk_column":
            continue
        table, col = _fk_column_for(link)
        if table in out:
            out[table].columns[col.name] = col

    # Validate scope declarations against the FULL column set (properties and
    # link FKs alike), so "scope encounters by ward_id" is legal and a typo is
    # one clear sentence at planning time rather than a broken policy at apply.
    for t in out.values():
        if t.scope_column and t.scope_column not in t.columns:
            raise InvalidScopeColumn(
                f"object_type {t.api_name!r} declares row_scope_column "
                f"{t.scope_column!r}, which is not a property or link column "
                f"of {t.name!r}")
    return out
