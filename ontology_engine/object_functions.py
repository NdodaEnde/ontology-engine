"""Functions on objects: declared, READ-ONLY computations over the ontology.

Actions change the world through the governed write path. Generic queries read
rows. Between them sits what people and models actually ask for: "what do the
case-finding rules say about this patient?", "what happens to this ward with
four more beds?". Those are computations over objects, and they deserve the
same treatment actions get: declared in the registry (function_type), with a
parameter schema, callable the same way by the console, an LLM tool and
SurgiScan's API client. (Palantir calls the idea Functions on Objects.)

Three guarantees, enforced here rather than trusted to each function:

  * READ ONLY. Every call runs in a transaction set READ ONLY: a function that
    tries to write fails in the database, whatever its code says.
  * AS THE CALLER. The transaction adopts the caller's database role and row
    scope (app.actor) before the function runs, so it sees what the caller may
    see, masked the same way, and nothing else.
  * THE OBJECT FIRST. A function that applies to a type is refused, as "not
    found", unless the caller can see that object.

A function whose result is personal (it reads masked columns) declares
requires_pii, and only the PII-cleared role may call it.

A pack provides the implementation with @register_object_function(name) and
declares the row with declare_function(cur, ...), as it does for actions.
"""

import json
from dataclasses import dataclass

from psycopg import sql
from psycopg.rows import dict_row

from .runtime.repository import BadRequest, Forbidden, NotFound
from .validate import validate_params

_IMPLS: dict = {}


@dataclass
class Call:
    """What a function implementation is given: a connection already inside the
    read-only, role-scoped transaction, and who is asking."""
    conn: object
    role: str
    actor: str


def register_object_function(name: str):
    def deco(fn):
        _IMPLS[name] = fn
        return fn
    return deco


def declare_function(cur, api_name, *, function_ref, params_schema, description,
                     applies_to_type=None, requires_pii=False):
    clash = cur.execute("SELECT 1 FROM action_type WHERE api_name = %s",
                        (api_name,)).fetchone()
    if clash:
        raise ValueError(f"{api_name!r} is already an action; a function needs its own name")
    cur.execute(
        "INSERT INTO function_type (api_name, applies_to_type, params_schema, function_ref, "
        "description, requires_pii) VALUES (%s,%s,%s,%s,%s,%s) "
        "ON CONFLICT (api_name) DO UPDATE SET applies_to_type=EXCLUDED.applies_to_type, "
        "params_schema=EXCLUDED.params_schema, function_ref=EXCLUDED.function_ref, "
        "description=EXCLUDED.description, requires_pii=EXCLUDED.requires_pii",
        (api_name, applies_to_type, json.dumps(params_schema), function_ref,
         description, requires_pii))


def list_functions(conn):
    return conn.cursor(row_factory=dict_row).execute(
        "SELECT api_name, applies_to_type, params_schema, description, requires_pii "
        "FROM function_type ORDER BY api_name").fetchall()


def load_function(conn, api_name):
    row = conn.cursor(row_factory=dict_row).execute(
        "SELECT * FROM function_type WHERE api_name = %s", (api_name,)).fetchone()
    if row is None:
        raise NotFound(f"no function {api_name!r}")
    return row


def call(conn, role, actor, api_name, object_id=None, params=None):
    fn = load_function(conn, api_name)
    params = params or {}
    validate_params(params, fn["params_schema"])
    if fn["requires_pii"] and role != "app_pii":
        raise Forbidden(f"{api_name} returns personal information and needs the pii_cleared role")
    impl = _IMPLS.get(fn["function_ref"])
    if impl is None:
        raise NotFound(f"function {api_name!r} is declared but not loaded in this process")
    if fn["applies_to_type"] and object_id is None:
        raise BadRequest(f"{api_name} applies to a {fn['applies_to_type']}: give its id")

    with conn.transaction():
        cur = conn.cursor(row_factory=dict_row)
        cur.execute("SET TRANSACTION READ ONLY")
        table = None
        if fn["applies_to_type"]:
            row = cur.execute("SELECT backing_table FROM object_type WHERE api_name = %s",
                              (fn["applies_to_type"],)).fetchone()
            table = row["backing_table"] if row else None
        cur.execute("SELECT set_config('app.actor', %s, true)", (str(actor),))
        cur.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(role)))
        if table is not None:
            seen = cur.execute(
                sql.SQL("SELECT EXISTS (SELECT 1 FROM {} WHERE id::text = %s) AS seen").format(
                    sql.Identifier(table)), (str(object_id),)).fetchone()["seen"]
            if not seen:
                raise NotFound(f"{fn['applies_to_type']} {object_id} not found")
        return impl(Call(conn, role, actor), object_id, params)
