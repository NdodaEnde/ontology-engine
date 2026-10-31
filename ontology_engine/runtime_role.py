"""The runtime's own database login: what the API and ingest jobs connect as.

Until now every deployment connected as the database superuser, and it worked
for the wrong reason. Generated tables FORCE row-level security and their only
policies admit the app read roles, so the engine's own locks and writes
succeeded only because a superuser ignores RLS (OUTSTANDING.md, 2026-08-18). A
superuser can also disable audit_log's trigger, TRUNCATE it (a statement no
row trigger sees), drop tables, and connect to every other client's database.

Each tenant therefore gets its own runtime login with the least it needs:

  * LOGIN, and not SUPERUSER, CREATEDB or CREATEROLE;
  * BYPASSRLS, so the engine's own reads, locks and writes see every row. A
    caller's read still runs under SET LOCAL ROLE app_read / app_pii, and RLS
    applies to it, because the bypass belongs to the role IN EFFECT, not to the
    connection that switched to it;
  * DML on the tenant's tables, never DDL. Schema changes run as the admin,
    through the generator, at provisioning time;
  * INSERT and SELECT on the append-only tables, so append-only is enforced by
    privilege as well as by trigger;
  * CONNECT on its own database only. PUBLIC's default CONNECT is revoked, so
    one tenant's credentials cannot open another tenant's database.
"""

from psycopg import sql
from psycopg.rows import tuple_row

# Tables whose rows are never changed once written. The trigger in
# db/fixtures.sql stops UPDATE and DELETE even for the owner; only the missing
# privilege stops TRUNCATE.
APPEND_ONLY = ("audit_log",)

# The RLS read roles the runtime switches into for a caller's read.
READ_ROLES = ("app_read", "app_pii")

DML = "SELECT, INSERT, UPDATE, DELETE"


def role_name(database: str) -> str:
    """One runtime login per tenant, named after its database."""
    return f"{database}_runtime"


def ensure_role(admin_conn, name: str, password: str) -> bool:
    """Create the login, or bring an existing one back to the declared
    attributes and password. Roles are server-wide, so this runs on any
    database of the server. Returns True when the role was created.

    ALTER on every run is deliberate: an attribute someone granted by hand
    (CREATEDB "just for a migration") is taken away again on the next
    provisioning run instead of surviving it."""
    cur = admin_conn.cursor(row_factory=tuple_row)
    exists = cur.execute(
        "SELECT 1 FROM pg_roles WHERE rolname = %s", (name,)).fetchone()
    verb = sql.SQL("ALTER") if exists else sql.SQL("CREATE")
    # A password cannot be a bind parameter in CREATE/ALTER ROLE; Literal
    # quotes it safely instead.
    cur.execute(sql.SQL(
        "{} ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION "
        "BYPASSRLS PASSWORD {}").format(
            verb, sql.Identifier(name), sql.Literal(password)))
    return not exists


def restrict_connect(admin_conn, database: str, name: str) -> None:
    """Only the tenant's own runtime login (and the admin) may connect."""
    db = sql.Identifier(database)
    admin_conn.execute(sql.SQL("REVOKE CONNECT ON DATABASE {} FROM PUBLIC").format(db))
    admin_conn.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
        db, sql.Identifier(name)))


def grant(conn, name: str) -> None:
    """Grant the runtime what it needs inside the tenant's database. Run as the
    admin, after the fixtures and the generator, on every provisioning run:
    every statement is idempotent.

    The default privileges cover tables the generator creates LATER as the
    same admin, so a new object type is usable by the runtime without a second
    step that someone forgets."""
    role = sql.Identifier(name)
    conn.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(role))
    conn.execute(sql.SQL(
        f"GRANT {DML} ON ALL TABLES IN SCHEMA public TO {{}}").format(role))
    conn.execute(sql.SQL(
        "GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA public TO {}").format(role))
    conn.execute(sql.SQL(
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT {DML} ON TABLES TO {{}}").format(role))
    conn.execute(sql.SQL(
        "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
        "GRANT USAGE, SELECT, UPDATE ON SEQUENCES TO {}").format(role))
    for table in APPEND_ONLY:
        conn.execute(sql.SQL("REVOKE UPDATE, DELETE, TRUNCATE ON {} FROM {}").format(
            sql.Identifier(table), role))
    conn.execute(sql.SQL("GRANT {} TO {}").format(
        sql.SQL(", ").join(sql.Identifier(r) for r in READ_ROLES), role))


def problems(conn) -> list:
    """What is wrong with the login this connection uses, worst first.

    A superuser login is the thing this module exists to remove. A login
    without BYPASSRLS fails differently: every action dies at its first
    SELECT ... FOR UPDATE on a generated table, which looks like a bug in the
    action rather than in the deployment."""
    cur = conn.cursor(row_factory=tuple_row)
    row = cur.execute(
        "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user"
    ).fetchone()
    if row is None:                      # pragma: no cover — current_user always exists
        return ["cannot read the connecting role's attributes"]
    superuser, bypassrls = row
    if superuser:
        return ["the runtime connects as a database superuser: it ignores RLS, can "
                "truncate audit_log and can open every client's database. Connect "
                "as the tenant's runtime login (scripts/provision_tenant.py creates it)"]
    if not bypassrls:
        return ["the runtime's database login lacks BYPASSRLS: every action will fail "
                "at its first locking read of a generated table"]
    return []
