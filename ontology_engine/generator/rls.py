"""RLS + column-level PII masking, generated from the registry.

This is the leak-prevention layer, and the rule is simple and declarative:
  * every generated object table has row-level security ENABLED and FORCED;
  * a row read policy admits the two intra-client app roles;
  * column SELECT privileges are granted per role — every column to the
    PII-cleared role (app_pii), only NON-PII columns to the general role
    (app_read). A column flagged pii in the registry is therefore physically
    unreadable by app_read: SELECT raises "permission denied for column".

Like the rest of the generator this is DECLARATIVE: desired grants are compared
to actual grants (introspected), so a re-run with no registry change is a no-op.
"""

from psycopg.rows import dict_row, tuple_row

from .model import Change, Risk

ROLE_READ = "app_read"   # general intra-client role — no PII
ROLE_PII = "app_pii"     # PII-cleared role
ROLES = (ROLE_READ, ROLE_PII)


def policy_name(table: str, scoped: bool = False) -> str:
    """The policy's NAME carries its version: `_read` admits every row to the
    app roles, `_read_scoped` admits only rows the acting user holds a
    row_scope_grant for. Introspection then needs only pg_policies' names to
    know whether the live policy matches the declaration — no parsing of USING
    expressions."""
    return f"{table}_read_scoped" if scoped else f"{table}_read"


def desired_grants(tdef) -> dict:
    """{role: set(columns the role may SELECT)} for a table's desired state."""
    all_cols = set(tdef.columns)
    pii_cols = {n for n, c in tdef.columns.items() if c.pii}
    return {
        ROLE_READ: all_cols - pii_cols,   # everything except PII
        ROLE_PII: all_cols,               # everything
    }


def _enable_change(table) -> Change:
    return Change("enable_rls", table, Risk.SAFE,
                  "enable + force row level security", {})


def _policy_change(tdef) -> Change:
    if tdef.scope_column:
        return Change("create_policy", tdef.name, Risk.SAFE,
                      f"row read policy scoped by {tdef.scope_column} "
                      "(fail closed: no grant, no rows)",
                      {"policy": policy_name(tdef.name, scoped=True),
                       "roles": list(ROLES),
                       "scope_object_type": tdef.api_name,
                       "scope_column": tdef.scope_column})
    return Change("create_policy", tdef.name, Risk.SAFE,
                  "intra-client row read policy for app roles",
                  {"policy": policy_name(tdef.name), "roles": list(ROLES)})


def _drop_policy_change(table, name) -> Change:
    # Dropping the SCOPED policy (to be replaced by the open one) WIDENS every
    # intra-client user's row visibility — a disclosure change, not a schema
    # convenience, so it rides the same gate as destructive changes: a routine
    # migrate refuses it until --allow-destructive says the operator means it.
    # The narrowing direction (open -> scoped) stays SAFE.
    widening = name.endswith("_read_scoped")
    return Change("drop_policy", table,
                  Risk.DESTRUCTIVE if widening else Risk.SAFE,
                  "REMOVE row scoping — widens every user's row visibility"
                  if widening else "replace read policy (scope declaration changed)",
                  {"policy": name})


def _grant_change(table, role, cols) -> Change:
    return Change("grant_select", table, Risk.SAFE,
                  f"column SELECT for {role}",
                  {"role": role, "columns": sorted(cols)})


def _revoke_change(table, role, cols) -> Change:
    return Change("revoke_select", table, Risk.SAFE,
                  f"tighten column access for {role}",
                  {"role": role, "columns": sorted(cols)})


def changes_for_new_table(tdef) -> list:
    """A freshly-created table needs the full RLS set (no introspection — it
    doesn't physically exist yet during planning)."""
    out = [_enable_change(tdef.name), _policy_change(tdef)]
    for role, cols in desired_grants(tdef).items():
        if cols:
            out.append(_grant_change(tdef.name, role, cols))
    return out


# --- introspection of actual RLS state ---------------------------------------
def _rls_forced(conn, table) -> bool:
    cur = conn.cursor(row_factory=tuple_row)
    cur.execute(
        "SELECT c.relrowsecurity, c.relforcerowsecurity "
        "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'public' AND c.relname = %s",
        (table,),
    )
    row = cur.fetchone()
    return bool(row) and row[0] and row[1]


def _existing_policies(conn, table) -> set:
    """Which of this table's OWN policy names exist (either version)."""
    cur = conn.cursor(row_factory=tuple_row)
    cur.execute(
        "SELECT policyname FROM pg_policies "
        "WHERE schemaname='public' AND tablename=%s AND policyname = ANY(%s)",
        (table, [policy_name(table), policy_name(table, scoped=True)]),
    )
    return {row[0] for row in cur.fetchall()}


def _granted_cols(conn, role, table) -> set:
    cur = conn.cursor(row_factory=dict_row)
    cur.execute(
        "SELECT column_name FROM information_schema.column_privileges "
        "WHERE table_schema='public' AND table_name=%s AND grantee=%s AND privilege_type='SELECT'",
        (table, role),
    )
    return {r["column_name"] for r in cur.fetchall()}


def changes_for_existing_table(conn, tdef) -> list:
    """Emit only the RLS deltas needed to reach desired state on a table that
    already exists. Grant diffs are scoped to columns still in the desired set,
    so a column being dropped is left entirely to the drop_column path."""
    out = []
    if not _rls_forced(conn, tdef.name):
        out.append(_enable_change(tdef.name))
    # Declarative policy reconciliation: the wrong-version policy is dropped
    # and the declared one created, so flipping row_scope_column on or off is
    # an ordinary re-run of the generator, not a manual migration.
    want = policy_name(tdef.name, scoped=bool(tdef.scope_column))
    have = _existing_policies(conn, tdef.name)
    for stale in have - {want}:
        out.append(_drop_policy_change(tdef.name, stale))
    if want not in have:
        out.append(_policy_change(tdef))

    desired = desired_grants(tdef)
    desired_cols = set(tdef.columns)
    for role in ROLES:
        want = desired[role]
        have = _granted_cols(conn, role, tdef.name) & desired_cols
        to_grant = want - have
        to_revoke = have - want
        if to_grant:
            out.append(_grant_change(tdef.name, role, to_grant))
        if to_revoke:
            out.append(_revoke_change(tdef.name, role, to_revoke))
    return out
