"""Registry-driven read repository.

Nothing here hardcodes a vertical: table names, columns, and link mechanics all
come from the registry. Each read runs inside a transaction that does
SET LOCAL ROLE to the caller's role, so RLS + column privileges apply, and only
the columns that role may read are ever selected (so the query succeeds AND the
database is the final enforcer).
"""

from psycopg import sql
from psycopg.rows import dict_row

ALLOWED_ROLES = {"app_read", "app_pii"}
DEFAULT_LIMIT = 50
MAX_LIMIT = 200


class NotFound(Exception):
    pass


class BadRequest(Exception):
    pass


class Forbidden(Exception):
    pass


# --- metadata helpers (run as the connection user, before SET LOCAL ROLE) ----
def _object_table(cur, type_api):
    cur.execute("SELECT backing_table FROM object_type WHERE api_name = %s", (type_api,))
    r = cur.fetchone()
    if not r:
        raise NotFound(f"unknown object type: {type_api}")
    return r["backing_table"]


def _all_columns(cur, table):
    cur.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema='public' AND table_name=%s",
        (table,),
    )
    return {r["column_name"] for r in cur.fetchall()}


def _readable_columns(cur, table, role):
    """Columns this role may SELECT — the single source of truth is the grants
    the generator made (so it exactly matches what RLS would allow), ordered by
    physical position for stable output."""
    cur.execute(
        """SELECT cp.column_name
             FROM information_schema.column_privileges cp
             JOIN information_schema.columns c
               ON c.table_schema = cp.table_schema
              AND c.table_name   = cp.table_name
              AND c.column_name  = cp.column_name
            WHERE cp.table_schema='public' AND cp.table_name=%s
              AND cp.grantee=%s AND cp.privilege_type='SELECT'
            ORDER BY c.ordinal_position""",
        (table, role),
    )
    return [r["column_name"] for r in cur.fetchall()]


def _link(cur, lt_api):
    cur.execute(
        """SELECT lt.api_name, lt.cardinality, lt.join_mechanism, lt.fk_property,
                  fo.api_name AS from_api, fo.backing_table AS from_table,
                  te.api_name AS to_api, te.backing_table AS to_table
             FROM link_type lt
             JOIN object_type fo ON fo.id = lt.from_type
             JOIN object_type te ON te.id = lt.to_type
            WHERE lt.api_name = %s""",
        (lt_api,),
    )
    r = cur.fetchone()
    if not r:
        raise NotFound(f"unknown link type: {lt_api}")
    return r


def _set_role(cur, role, actor=None):
    """Adopt the caller's identity for this transaction: the ROLE decides
    columns (PII masking) and the app.actor GUC decides ROWS on scoped types —
    a table whose object_type declares row_scope_column admits only rows the
    acting user holds a row_scope_grant for. set_config(..., true) is
    transaction-local, so the pooled connection returns with no identity, and
    an actor left unset fails CLOSED on scoped types (NULL matches no grant)."""
    if actor is not None:
        cur.execute("SELECT set_config('app.actor', %s, true)", (str(actor),))
    cur.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(role)))


def _clamp_limit(limit):
    if limit is None:
        return DEFAULT_LIMIT
    return max(1, min(int(limit), MAX_LIMIT))


def _cols_sql(cols):
    return sql.SQL(", ").join(sql.Identifier(c) for c in cols)


def _require_role(role):
    if role not in ALLOWED_ROLES:
        raise Forbidden(f"unknown role: {role}")


# --- public API --------------------------------------------------------------
def list_types(conn):
    """The ontology's shape: every object type with its properties and links.

    Registry metadata, not object data, so no role scoping — knowing that a
    `sa_id` property EXISTS is not the same as being able to read one, and a
    client needs the shape to render anything at all. `pii` is reported so a UI
    can say "masked for your role" instead of silently omitting a column, which
    reads as missing data rather than as a policy doing its job."""
    cur = conn.cursor(row_factory=dict_row)
    cur.execute(
        "SELECT id, api_name, backing_table, title_property, pack_id, description "
        "FROM object_type ORDER BY api_name")
    types = {t["id"]: {**t, "properties": [], "links": []} for t in cur.fetchall()}

    cur.execute(
        "SELECT object_type_id, api_name, data_type, required, indexed, pii_flag "
        "FROM property ORDER BY api_name")
    for p in cur.fetchall():
        owner = types.get(p.pop("object_type_id"))
        if owner:
            owner["properties"].append({**p, "pii": p.pop("pii_flag")})

    cur.execute(
        """SELECT lt.api_name, lt.cardinality, lt.join_mechanism,
                  lt.from_type, lt.to_type,
                  f.api_name AS from_name, t.api_name AS to_name
             FROM link_type lt
             JOIN object_type f ON f.id = lt.from_type
             JOIN object_type t ON t.id = lt.to_type
            ORDER BY lt.api_name""")
    for link in cur.fetchall():
        # A link is traversable from EITHER end, so it appears on both types
        # with the direction that end would travel.
        for end, other in (("from_type", "to_name"), ("to_type", "from_name")):
            owner = types.get(link[end])
            if owner:
                owner["links"].append({
                    "api_name": link["api_name"],
                    "cardinality": link["cardinality"],
                    "direction": "outbound" if end == "from_type" else "inbound",
                    "other_type": link[other],
                })

    for t in types.values():
        t.pop("id")
    return list(types.values())


def _day_bounds(day: str):
    """[start, end) of a calendar day in DEPLOYMENT-LOCAL time, as aware
    datetimes — the generated columns are timestamptz, and a theatre's 'today'
    is the hospital's day, not UTC's."""
    import datetime as _dt
    try:
        d = _dt.date.fromisoformat(day)
    except ValueError as e:
        raise BadRequest(f"day must be YYYY-MM-DD, not {day!r}") from e
    start = _dt.datetime.combine(d, _dt.time.min).astimezone()
    return start, start + _dt.timedelta(days=1)


def list_objects(conn, role, type_api, filters=None, limit=None, offset=0, actor=None,
                 order_by=None, order_desc=False, day_column=None, day=None):
    _require_role(role)
    filters = filters or {}
    if (day_column is None) != (day is None):
        raise BadRequest("day_column and day must be supplied together")
    with conn.transaction():
        cur = conn.cursor(row_factory=dict_row)
        table = _object_table(cur, type_api)
        readable = _readable_columns(cur, table, role)
        allcols = _all_columns(cur, table)
        if day_column is not None:
            if day_column not in allcols:
                raise BadRequest(f"unknown day_column: {day_column}")
            if day_column not in readable:
                raise Forbidden(f"cannot filter on a column you cannot read: {day_column}")
        # Declared view ordering must drive the SQL, not re-sort one fetched
        # page in the browser — a >200-row timeline otherwise shows an
        # arbitrary id-ordered slice presented as "the latest". Same rule as
        # filters: order only by a column you can read.
        if order_by is not None:
            if order_by not in allcols:
                raise BadRequest(f"unknown order_by column: {order_by}")
            if order_by not in readable:
                raise Forbidden(f"cannot order by a column you cannot read: {order_by}")

        for k in filters:
            if k not in allcols:
                raise BadRequest(f"unknown filter column: {k}")
            if k not in readable:
                raise Forbidden(f"cannot filter on a column you cannot read: {k}")

        q = sql.SQL("SELECT {cols} FROM {tbl}").format(
            cols=_cols_sql(readable), tbl=sql.Identifier(table))
        params = []
        conds = [sql.SQL("{}::text = %s").format(sql.Identifier(k)) for k in filters]
        params.extend(str(v) for v in filters.values())
        if day_column is not None:
            lo, hi = _day_bounds(day)
            conds.append(sql.SQL("{} >= %s AND {} < %s").format(
                sql.Identifier(day_column), sql.Identifier(day_column)))
            params.extend([lo, hi])
        if conds:
            q = q + sql.SQL(" WHERE ") + sql.SQL(" AND ").join(conds)
        if order_by is not None:
            direction = sql.SQL("DESC") if order_desc else sql.SQL("ASC")
            q = q + sql.SQL(" ORDER BY {} {}, {} LIMIT %s OFFSET %s").format(
                sql.Identifier(order_by), direction, sql.Identifier("id"))
        else:
            q = q + sql.SQL(" ORDER BY {} LIMIT %s OFFSET %s").format(sql.Identifier("id"))
        params.extend([_clamp_limit(limit), max(0, int(offset))])

        _set_role(cur, role, actor)
        cur.execute(q, params)
        return cur.fetchall()


AGGS = ("count", "sum")
BUCKETS = ("day", "week", "month")


def aggregate(conn, role, type_api, group_by, agg="count", value=None,
              filters=None, bucket=None, actor=None, limit=None):
    """Grouped aggregation for declared charts, AS the caller.

    The whole point of running this in the database under SET LOCAL ROLE (and
    app.actor) rather than aggregating rows client-side: a chart must count
    only the rows its viewer may see — row scoping applies — and grouping by a
    column the role cannot read must be a Postgres REFUSAL, not a leak of
    per-value counts. An aggregate over a masked column is still a disclosure:
    'how many of each diagnosis' reveals the diagnoses."""
    _require_role(role)
    if agg not in AGGS:
        raise BadRequest(f"agg must be one of {AGGS}")
    if agg == "sum" and not value:
        raise BadRequest("agg=sum needs value=<column>")
    if bucket is not None and bucket not in BUCKETS:
        raise BadRequest(f"bucket must be one of {BUCKETS}")
    filters = filters or {}

    with conn.transaction():
        cur = conn.cursor(row_factory=dict_row)
        table = _object_table(cur, type_api)
        readable = set(_readable_columns(cur, table, role))
        allcols = set(_all_columns(cur, table))
        for col, what in ((group_by, "group_by"), (value, "value"),
                          *((f, "filter") for f in filters)):
            if col is None:
                continue
            if col not in allcols:
                raise BadRequest(f"unknown {what} column: {col}")
            if col not in readable:
                raise Forbidden(f"cannot aggregate on a column you cannot read: {col}")

        dim = (sql.SQL("date_trunc(%s, {})::date").format(sql.Identifier(group_by))
               if bucket else sql.SQL("{}").format(sql.Identifier(group_by)))
        measure = (sql.SQL("sum({})").format(sql.Identifier(value))
                   if agg == "sum" else sql.SQL("count(*)"))
        q = sql.SQL("SELECT {dim} AS key, {measure} AS value FROM {tbl}").format(
            dim=dim, measure=measure, tbl=sql.Identifier(table))
        params = [bucket] if bucket else []
        if filters:
            conds = [sql.SQL("{}::text = %s").format(sql.Identifier(k)) for k in filters]
            q = q + sql.SQL(" WHERE ") + sql.SQL(" AND ").join(conds)
            params.extend(str(v) for v in filters.values())
        # A truncated TIME series must keep the NEWEST buckets — the shipped
        # admission_volume chart silently showed the oldest 50 days and hid
        # the recent fortnight. Bucketed queries window newest-first and are
        # re-sorted ascending for the caller; categorical stays ascending.
        # Aggregates default to MAX_LIMIT: cardinality is already bounded by
        # the grouping, and 50 was a row-listing default, not a chart's.
        n = _clamp_limit(limit if limit is not None else MAX_LIMIT)
        q = q + (sql.SQL(" GROUP BY 1 ORDER BY 1 DESC LIMIT %s") if bucket
                 else sql.SQL(" GROUP BY 1 ORDER BY 1 LIMIT %s"))
        params.append(n)

        _set_role(cur, role, actor)
        cur.execute(q, params)
        rows = cur.fetchall()
        return list(reversed(rows)) if bucket else rows


def get_object(conn, role, type_api, obj_id, actor=None):
    _require_role(role)
    with conn.transaction():
        cur = conn.cursor(row_factory=dict_row)
        table = _object_table(cur, type_api)
        readable = _readable_columns(cur, table, role)
        q = sql.SQL("SELECT {cols} FROM {tbl} WHERE {id}::text = %s").format(
            cols=_cols_sql(readable), tbl=sql.Identifier(table), id=sql.Identifier("id"))
        _set_role(cur, role, actor)
        cur.execute(q, (str(obj_id),))
        row = cur.fetchone()
        if not row:
            raise NotFound(f"{type_api} {obj_id} not found")
        return row


# ── history (step 4b) ────────────────────────────────────────────────────────
def _history_view(role):
    """Masked for the general role, cleared for app_pii; both row-scoped, and
    neither app role can read object_history itself (db/fixtures.sql)."""
    return "object_history_cleared" if role == "app_pii" else "object_history_redacted"


def _version(row, readable):
    """A stored version, projected to the columns this role may read: the
    view already redacted what it may not, and projecting keeps the shape the
    same as a current read (a masked column is absent, not '[redacted]')."""
    return {"valid_from": row["valid_from"], "valid_to": row["valid_to"],
            "record": {c: row["state"].get(c) for c in readable}}


def get_object_as_of(conn, role, type_api, obj_id, as_of, actor=None):
    """The object as the engine knew it at `as_of` (transaction time)."""
    _require_role(role)
    with conn.transaction():
        cur = conn.cursor(row_factory=dict_row)
        table = _object_table(cur, type_api)
        readable = _readable_columns(cur, table, role)
        _set_role(cur, role, actor)
        cur.execute(
            sql.SQL("SELECT state, valid_from, valid_to FROM {} "
                    "WHERE table_name = %s AND object_id = %s AND valid_from <= %s "
                    "AND (valid_to IS NULL OR valid_to > %s) "
                    "ORDER BY valid_from DESC LIMIT 1").format(
                sql.Identifier(_history_view(role))),
            (table, str(obj_id), as_of, as_of))
        row = cur.fetchone()
        if not row:
            raise NotFound(f"{type_api} {obj_id} did not exist at {as_of.isoformat()}")
        return _version(row, readable)


def object_history(conn, role, type_api, obj_id, actor=None, limit=None, offset=0):
    """Every version of one object, newest first."""
    _require_role(role)
    with conn.transaction():
        cur = conn.cursor(row_factory=dict_row)
        table = _object_table(cur, type_api)
        readable = _readable_columns(cur, table, role)
        _set_role(cur, role, actor)
        cur.execute(
            sql.SQL("SELECT state, valid_from, valid_to FROM {} "
                    "WHERE table_name = %s AND object_id = %s "
                    "ORDER BY valid_from DESC, id DESC LIMIT %s OFFSET %s").format(
                sql.Identifier(_history_view(role))),
            (table, str(obj_id), _clamp_limit(limit), max(0, int(offset))))
        rows = cur.fetchall()
        if not rows:
            raise NotFound(f"no history for {type_api} {obj_id}")
        return [_version(r, readable) for r in rows]


def _traversal(link, direction, obj_id):
    """Return (target_table, where_clause, param) for a link traversal.
    `direction` is 'forward' (URL type is from_type) or 'reverse'."""
    fk = link["fk_property"]
    ft, tt = link["from_table"], link["to_table"]
    mech, card = link["join_mechanism"], link["cardinality"]
    p = str(obj_id)

    if mech == "fk_column":
        if card == "one_to_many":          # FK on TO -> FROM
            if direction == "forward":     # FROM instance -> its TO rows
                return tt, sql.SQL("{}::text = %s").format(sql.Identifier(fk)), p
            return ft, sql.SQL("{id} = (SELECT {fk} FROM {tt} WHERE {id}::text = %s)").format(
                id=sql.Identifier("id"), fk=sql.Identifier(fk), tt=sql.Identifier(tt)), p
        if card == "one_to_one":           # FK on FROM -> TO
            if direction == "forward":     # FROM instance -> its single TO row
                return tt, sql.SQL("{id} = (SELECT {fk} FROM {ft} WHERE {id}::text = %s)").format(
                    id=sql.Identifier("id"), fk=sql.Identifier(fk), ft=sql.Identifier(ft)), p
            return ft, sql.SQL("{}::text = %s").format(sql.Identifier(fk)), p

    if mech == "join_table":
        jt = link["api_name"]
        if direction == "forward":         # FROM instance -> TO rows
            return tt, sql.SQL("{id} IN (SELECT to_id FROM {jt} WHERE from_id::text = %s)").format(
                id=sql.Identifier("id"), jt=sql.Identifier(jt)), p
        return ft, sql.SQL("{id} IN (SELECT from_id FROM {jt} WHERE to_id::text = %s)").format(
            id=sql.Identifier("id"), jt=sql.Identifier(jt)), p

    raise BadRequest(f"unsupported link mechanism: {mech}")


def traverse_link(conn, role, type_api, obj_id, lt_api, limit=None, offset=0, actor=None):
    _require_role(role)
    with conn.transaction():
        cur = conn.cursor(row_factory=dict_row)
        link = _link(cur, lt_api)
        if type_api == link["from_api"]:
            direction = "forward"
        elif type_api == link["to_api"]:
            direction = "reverse"
        else:
            raise NotFound(f"link {lt_api} does not involve {type_api}")

        target_table, where, param = _traversal(link, direction, obj_id)
        readable = _readable_columns(cur, target_table, role)
        q = (sql.SQL("SELECT {cols} FROM {tbl} WHERE ").format(
                cols=_cols_sql(readable), tbl=sql.Identifier(target_table))
             + where
             + sql.SQL(" ORDER BY {} LIMIT %s OFFSET %s").format(sql.Identifier("id")))

        _set_role(cur, role, actor)
        cur.execute(q, [param, _clamp_limit(limit), max(0, int(offset))])
        return cur.fetchall()
