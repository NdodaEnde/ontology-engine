#!/usr/bin/env python
"""Provision a tenant: create its database and runtime login, lay the ontology,
make the first user.

Onboarding client N is configuration, not engineering — this script is the whole
of it. Run it once per client:

    python scripts/provision_tenant.py \
        --admin-url postgresql://postgres:...@localhost:5432/postgres \
        --database clinix \
        --pack packs.healthcare \
        --user luzuko --roles pii_cleared,approver

TENANCY: a new client gets a new DATABASE, never a new row in a shared one.
That is the whole isolation story — there is no query path that could return
client A's data to client B, because the connection points at one database and
that database holds one client.

IDEMPOTENT. Re-running against an existing tenant re-applies the fixtures,
re-loads the pack, and re-runs the generator — all of which are no-ops when
nothing has changed. So this is also the upgrade path for a single tenant.
"""

import argparse
import getpass
import importlib
import os
import pathlib
import sys
import urllib.parse

import psycopg
from psycopg.rows import dict_row

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ontology_engine import auth, runtime_role                    # noqa: E402
from ontology_engine.generator import apply_plan, build_plan      # noqa: E402


def _admin_connect(admin_url):
    # autocommit because CREATE DATABASE cannot run inside a transaction block.
    return psycopg.connect(admin_url, autocommit=True, row_factory=dict_row)


def create_database(admin_url: str, name: str) -> bool:
    with _admin_connect(admin_url) as conn:
        exists = conn.execute(
            "SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone()
        if exists:
            print(f"   database {name!r} already exists — continuing (idempotent)")
            return False
        # The name is an identifier, not a value, so it cannot be parameterised.
        # Restrict the charset rather than interpolating whatever was passed.
        if not name.replace("_", "").isalnum():
            raise SystemExit(f"refusing unsafe database name: {name!r}")
        conn.execute(f'CREATE DATABASE "{name}"')
        print(f"   created database {name!r}")
        return True


def tenant_url(admin_url: str, database: str) -> str:
    """Swap the database in a DSN, PRESERVING everything else.

    A naive rpartition('/') drops query parameters — and ?sslmode=require
    silently vanishing is not a cosmetic bug: against a managed server it either
    fails after CREATE DATABASE already succeeded (half-provisioned tenant) or
    downgrades the connection to plaintext. It also mangles path-less URLs."""
    parts = urllib.parse.urlsplit(admin_url)
    if not parts.netloc:
        raise SystemExit(f"cannot parse admin url {admin_url!r}")
    return urllib.parse.urlunsplit(parts._replace(path=f"/{database}"))


def apply_baseline(conn) -> None:
    """The per-tenant version anchor: registry + governance + RLS roles."""
    conn.execute((ROOT / "db" / "fixtures.sql").read_text())
    print("   baseline fixtures applied")


def load_pack(conn, module_name: str) -> None:
    """A pack declares; it never migrates. The generator does that next."""
    pack = importlib.import_module(f"{module_name}.pack")
    importlib.import_module(f"{module_name}.functions")   # register domain functions
    pack.load(conn)
    print(f"   pack {module_name!r} loaded into the registry")


def generate_schema(conn, allow_destructive: bool) -> None:
    plan = build_plan(conn)
    if plan.is_noop:
        print("   schema already matches the registry — nothing to apply")
        return
    for change in plan.changes:
        print(f"     {change.risk.value:>15}  {change.kind} {change.table}")
    apply_plan(conn, plan, allow_destructive=allow_destructive, allow_backfill=True)
    print(f"   applied {len(plan.changes)} schema change(s)")


def create_user(conn, username: str, password: str, roles) -> None:
    auth.set_password(conn, username, password)
    for role in roles:
        conn.execute(
            "INSERT INTO user_role (username, role) VALUES (%s,%s) ON CONFLICT DO NOTHING",
            (username, role))
    print(f"   user {username!r} with roles {sorted(roles) or ['(none)']}")


def runtime_url(admin_url: str, database: str, role: str, password: str) -> str:
    """The URL the runtime connects with: the tenant's own login, never the
    admin's. Host, port and query (?sslmode=require) are kept from the admin URL."""
    parts = urllib.parse.urlsplit(tenant_url(admin_url, database))
    host = parts.hostname or ""
    if ":" in host:                      # IPv6 literal
        host = f"[{host}]"
    port = f":{parts.port}" if parts.port else ""
    userinfo = f"{urllib.parse.quote(role, safe='')}:{urllib.parse.quote(password, safe='')}"
    return urllib.parse.urlunsplit(parts._replace(netloc=f"{userinfo}@{host}{port}"))


def provision_runtime_login(admin_url: str, database: str, password: str) -> str:
    """Create or refresh the tenant's runtime login and lock the database to it."""
    name = runtime_role.role_name(database)
    with _admin_connect(admin_url) as admin:
        created = runtime_role.ensure_role(admin, name, password)
        runtime_role.restrict_connect(admin, database, name)
    print(f"   runtime login {name!r} {'created' if created else 'updated'}; "
          f"only it and the admin may connect to {database!r}")
    return name


def _runtime_modules(packs) -> list:
    """Every module the RUNTIME must import for a pack to be whole.

    `.functions` registers the domain functions; `.api`, where a pack has one,
    registers its HTTP routes. Naming only `.functions` — as this hint used to —
    produces a deployment whose actions work and whose pack routes silently 404.
    For the supply-chain pack that means no closure link, which is the entire
    path by which a pharmacist reports what they did.
    """
    modules = []
    for pack in packs:
        modules.append(f"{pack}.functions")
        try:
            importlib.import_module(f"{pack}.api")
        except ModuleNotFoundError:
            continue                      # most packs have no HTTP surface
        modules.append(f"{pack}.api")
    return modules


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--admin-url", required=True,
                   help="connection to the SERVER (any database); used to CREATE DATABASE")
    p.add_argument("--database", required=True, help="the new tenant's database name")
    p.add_argument("--pack", action="append", default=[],
                   help="pack module, e.g. packs.healthcare (repeatable)")
    p.add_argument("--user", help="first application user to create")
    p.add_argument("--roles", default="",
                   help="comma-separated roles for that user, e.g. pii_cleared,approver")
    p.add_argument("--allow-destructive", action="store_true",
                   help="permit dropping columns/tables — NEVER on a populated tenant "
                        "without a fresh backup")
    args = p.parse_args()

    password = None
    if args.user:
        password = getpass.getpass(f"password for {args.user}: ")
        if len(password) < 12:
            raise SystemExit("refusing a password under 12 characters")

    # Re-running provisioning re-sets this password, so it must be the one the
    # running deployment already holds — never one generated afresh here.
    runtime_password = (os.environ.get("OE_RUNTIME_PASSWORD")
                        or getpass.getpass("password for the runtime database login: "))
    if len(runtime_password) < 24:
        raise SystemExit("refusing a runtime login password under 24 characters")

    print(f"\nProvisioning tenant {args.database!r}")
    create_database(args.admin_url, args.database)
    runtime_login = provision_runtime_login(args.admin_url, args.database, runtime_password)

    with psycopg.connect(tenant_url(args.admin_url, args.database),
                         autocommit=True, row_factory=dict_row) as conn:
        apply_baseline(conn)
        for pack in args.pack:
            load_pack(conn, pack)
        generate_schema(conn, args.allow_destructive)
        runtime_role.grant(conn, runtime_login)
        print(f"   runtime login {runtime_login!r} granted DML, no DDL; "
              f"{', '.join(runtime_role.APPEND_ONLY)} insert-only")
        if args.user:
            create_user(conn, args.user, password, [r for r in args.roles.split(",") if r])

    masked_url = runtime_url(args.admin_url, args.database, runtime_login, "RUNTIME_PASSWORD")
    print(f"\n✅ tenant {args.database!r} ready")
    print("   point a runtime at it with (the runtime login, never the admin's):")
    print(f"     DATABASE_URL={masked_url}")
    print(f"     OE_PACKS={','.join(_runtime_modules(args.pack)) or '<none>'}")
    print("   then verify:  GET /health/detail  (packs + functions + pool)\n")


if __name__ == "__main__":
    main()
