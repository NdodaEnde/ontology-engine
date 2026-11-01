#!/usr/bin/env python
"""oe-admin — the control plane, as one named tool.

The control plane already existed in pieces: provision_tenant.py creates and
baselines a tenant, generator/fleet.py migrates many in deterministic
halt-on-first-failure order, and auth/row-scope state is managed by SQL nobody
should be typing at 22:00. This gives those pieces one boundary and one name —
a small MULTI-tenant control surface operating many SINGLE-tenant databases,
which is the whole tenancy story: there is no query path between clients,
because there is no shared database.

Every subcommand is a thin wrapper over functions the test suite already
exercises; this file owns argument parsing and printing, nothing else. State
lives in the tenant databases themselves — the control plane holds no data a
tenant's own registry does not.

    oe_admin.py provision      --admin-url ... --database clinix --pack packs.healthcare
    oe_admin.py migrate        --url <tenant dsn> [--apply] [--allow-destructive]
    oe_admin.py migrate-fleet  --targets tenants.txt [--apply]
    oe_admin.py set-password   --url ... --user alice
    oe_admin.py grant-role     --url ... --user alice --role approver
    oe_admin.py revoke-role    --url ... --user alice --role approver
    oe_admin.py link-surgiscan --url ... --user alice --subject <supabase user id>
    oe_admin.py evaluate-rules --url ... [--all]
    oe_admin.py disable-user   --url ... --user alice
    oe_admin.py grant-scope    --url ... --user alice --type case --value W1
    oe_admin.py revoke-scope   --url ... --user alice --type case [--value W1]
    oe_admin.py show-user      --url ... --user alice
    oe_admin.py retention      --url ... --table '*' --days 2190 --reason "HPCSA: 6 years after last contact"
    oe_admin.py prune-history  --url ... [--apply]
"""

import argparse
import getpass
import pathlib
import sys

import psycopg
from psycopg.rows import dict_row

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ontology_engine import auth, sso                               # noqa: E402
from ontology_engine.generator import apply_plan, build_plan        # noqa: E402
from ontology_engine.generator.fleet import apply_fleet             # noqa: E402


def _connect(url):
    return psycopg.connect(url, autocommit=True, row_factory=dict_row)


# ── migrations ───────────────────────────────────────────────────────────────
def _apply_baseline(conn) -> None:
    """Re-apply db/fixtures.sql — idempotent by design, and NOT optional on
    upgrade: fixture-level DDL (new app_user columns, governance views, the
    view registry, row_scope_grant) never appears in the generator's plan,
    which reconciles only registry-declared tables. A tenant upgraded by plan
    alone 500s on its first login. provision_tenant owns the file read; this
    is the same statement it runs."""
    conn.execute((ROOT / "db" / "fixtures.sql").read_text())


def cmd_migrate(args) -> int:
    """One tenant. Dry-run is the DEFAULT: the plan prints, nothing applies
    until --apply — reading the plan first is the whole discipline. --apply
    re-applies the baseline fixtures FIRST (idempotent), then the plan: the
    fixtures carry the platform's own schema, the plan carries the tenant's."""
    with _connect(args.url) as conn:
        if args.apply:
            _apply_baseline(conn)
            print("baseline fixtures applied (idempotent)")
        plan = build_plan(conn)
        if plan.is_noop:
            print("schema already matches the registry — nothing to do")
            return 0
        for c in plan.changes:
            print(f"  {c.risk.value:>15}  {c.kind}  {c.table}")
        if not args.apply:
            print(f"\n{len(plan.changes)} change(s) planned. Re-run with --apply.")
            return 0
        apply_plan(conn, plan, allow_destructive=args.allow_destructive,
                   allow_backfill=True)
        print(f"applied {len(plan.changes)} change(s)")
    return 0


def cmd_migrate_fleet(args) -> int:
    """Every tenant named in --targets (one DSN per line, # comments allowed),
    deterministic order, halt on first failure — fleet.py's rules, verbatim."""
    lines = pathlib.Path(args.targets).read_text().splitlines()
    targets = [l.strip() for l in lines if l.strip() and not l.strip().startswith("#")]
    if not targets:
        print(f"no targets in {args.targets}", file=sys.stderr)
        return 2
    if not args.apply:
        print(f"{len(targets)} tenant(s); dry-run each in order:")
        for dsn in sorted(targets):
            with _connect(dsn) as conn:
                plan = build_plan(conn)
            print(f"  {dsn.rsplit('/', 1)[-1]:>20}: "
                  f"{'up to date' if plan.is_noop else f'{len(plan.changes)} change(s) pending'}")
        print("\nRe-run with --apply to roll out.")
        return 0
    # Baseline first, per tenant, same discipline as the plan rollout:
    # deterministic order, halt on the first failure, later tenants untouched.
    for dsn in sorted(targets):
        try:
            with _connect(dsn) as conn:
                _apply_baseline(conn)
        except Exception as e:
            print(f"HALTED applying baseline to {dsn.rsplit('/', 1)[-1]}: {e}",
                  file=sys.stderr)
            return 1
    outcome = apply_fleet(targets, allow_destructive=args.allow_destructive,
                          allow_backfill=True)
    for r in outcome.results:
        print(f"  {r.target.rsplit('/', 1)[-1]:>20}: {r.status}"
              + (f" — {r.error}" if r.error else ""))
    if not outcome.ok:
        print(f"\nHALTED at {outcome.failed_target} — later tenants untouched.",
              file=sys.stderr)
        return 1
    return 0


def cmd_sync_due(args) -> int:
    """The scheduler, as a cron line:  */15 * * * *  oe_admin.py sync-due --url ...
    Runs every feed whose declared cadence says it is due, in DERIVED
    dependency order (masters before the feeds that link to them). --dry-run
    prints what would run and why, which is also the trust-building command."""
    from ontology_engine.ingest import schedule
    with _connect(args.url) as conn:
        due = schedule.due_feeds(conn, args.source)
        if not due:
            print("nothing due")
            return 0
        for source, feed, reason in due:
            print(f"  due: {source}/{feed} — {reason}")
        if args.dry_run:
            return 0
        outcome = schedule.run_due(conn, args.source)
        for source, feed in outcome["ran"]:
            print(f"  ran: {source}/{feed}")
        for source, feed, error in outcome["failed"]:
            print(f"  FAILED: {source}/{feed} — {error}", file=sys.stderr)
    return 1 if outcome["failed"] else 0


def cmd_feed_health(args) -> int:
    from ontology_engine.ingest import schedule
    with _connect(args.url) as conn:
        rows = schedule.feed_health(conn, args.source)
    if not rows:
        print("no declared feeds")
        return 0
    worst = 0
    for r in rows:
        age = f"{r['age_seconds']/3600:.1f}h" if r["age_seconds"] is not None else "never"
        flag = "STALE" if r["stale"] else "ok"
        if r["stale"]:
            worst = 1
        print(f"  {flag:>5}  {r['source']}/{r['feed']:<14} {r['latency_class'] or '(manual)':>9}"
              f"  last {age:>7}  rejected {r['rejected_last_run']}")
    return worst        # non-zero when anything is stale: cron-and-alert friendly


# ── people ───────────────────────────────────────────────────────────────────
def cmd_set_password(args) -> int:
    password = args.password or getpass.getpass(f"new password for {args.user}: ")
    with _connect(args.url) as conn:
        try:
            auth.set_password(conn, args.user, password)
        except auth.WeakPassword as e:
            print(f"refused: {e}", file=sys.stderr)
            return 2
    print(f"password set for {args.user!r} — every existing session is now signed out")
    return 0


def cmd_grant_role(args) -> int:
    with _connect(args.url) as conn:
        conn.execute("INSERT INTO app_user (username) VALUES (%s) ON CONFLICT DO NOTHING",
                     (args.user,))
        conn.execute("INSERT INTO user_role (username, role) VALUES (%s,%s) "
                     "ON CONFLICT DO NOTHING", (args.user, args.role))
    print(f"{args.user!r} holds {args.role!r} — in force on their next request")
    return 0


def cmd_revoke_role(args) -> int:
    with _connect(args.url) as conn:
        conn.execute("DELETE FROM user_role WHERE username=%s AND role=%s",
                     (args.user, args.role))
    print(f"{args.user!r} no longer holds {args.role!r} — in force on their next request")
    return 0


def cmd_evaluate_rules(args) -> int:
    """Run the case-finding rules for patients whose records changed since the
    last run (the cron entrypoint, every few minutes), or --all (daily: the
    rules' look-back windows move with the clock)."""
    import packs.healthcare.functions  # noqa: F401  registers record_case_findings
    from packs.healthcare.rules import flags
    with _connect(args.url) as conn:
        results = flags.evaluate_changed(conn, everyone=args.all)
    flagged = sum(1 for rules in results.values() if rules)
    print(f"evaluated {len(results)} patient(s); {flagged} with an open finding")
    return 0


def cmd_retention(args) -> int:
    from ontology_engine import retention
    with _connect(args.url) as conn:
        retention.set_policy(conn, args.table, args.days, args.reason)
    print(f"history of {args.table!r}: superseded versions kept {args.days} days ({args.reason})")
    return 0


def cmd_prune_history(args) -> int:
    """Dry run unless --apply: what retention would remove, per table."""
    import getpass
    from ontology_engine import retention
    with _connect(args.url) as conn:
        result = retention.prune(conn, actor=f"oe_admin:{getpass.getuser()}", apply=args.apply)
    if not result:
        print("no retention policy: nothing is pruned (set one with `retention`)")
    for table, r in result.items():
        done = f", removed {r['removed']}" if "removed" in r else ""
        print(f"{table}: {r['removable']} version(s) closed before {r['cutoff'][:10]}{done}")
    return 0


def cmd_link_surgiscan(args) -> int:
    with _connect(args.url) as conn:
        sso.link_subject(conn, args.user, args.subject)
    print(f"{args.user!r} can sign in with SurgiScan account {args.subject} — "
          "with the roles granted here, not SurgiScan's")
    return 0


def cmd_disable_user(args) -> int:
    with _connect(args.url) as conn:
        conn.execute("UPDATE app_user SET disabled = %s WHERE username = %s",
                     (not args.enable, args.user))
    state = "enabled" if args.enable else "disabled — every request from them now fails"
    print(f"{args.user!r} {state}")
    return 0


# ── row scope ────────────────────────────────────────────────────────────────
def cmd_grant_scope(args) -> int:
    with _connect(args.url) as conn:
        known = conn.execute(
            "SELECT row_scope_column FROM object_type WHERE api_name=%s",
            (args.type,)).fetchone()
        if known is None:
            print(f"no object type {args.type!r} in this tenant's registry",
                  file=sys.stderr)
            return 2
        if known["row_scope_column"] is None:
            print(f"note: {args.type!r} is not row-scoped — the grant is stored "
                  "and does nothing until row_scope_column is declared")
        conn.execute(
            "INSERT INTO row_scope_grant (username, object_type, scope_value) "
            "VALUES (%s,%s,%s) ON CONFLICT DO NOTHING",
            (args.user, args.type, args.value))
    print(f"{args.user!r} may see {args.type!r} rows where scope = {args.value!r}")
    return 0


def cmd_revoke_scope(args) -> int:
    with _connect(args.url) as conn:
        if args.value:
            conn.execute("DELETE FROM row_scope_grant WHERE username=%s AND "
                         "object_type=%s AND scope_value=%s",
                         (args.user, args.type, args.value))
        else:
            conn.execute("DELETE FROM row_scope_grant WHERE username=%s AND "
                         "object_type=%s", (args.user, args.type))
    print(f"revoked — {args.user!r} on {args.type!r}"
          + (f" value {args.value!r}" if args.value else " (all values)"))
    return 0


def cmd_show_user(args) -> int:
    """Everything the platform believes about one person's authority, in one
    place — because authority documented in one place is the point."""
    with _connect(args.url) as conn:
        user = conn.execute(
            "SELECT username, disabled, email, password_changed_at, "
            "       password_hash IS NOT NULL AS can_log_in "
            "FROM app_user WHERE username=%s", (args.user,)).fetchone()
        if user is None:
            print(f"no user {args.user!r}", file=sys.stderr)
            return 2
        roles = [r["role"] for r in conn.execute(
            "SELECT role FROM user_role WHERE username=%s ORDER BY role",
            (args.user,)).fetchall()]
        scopes = conn.execute(
            "SELECT object_type, scope_value FROM row_scope_grant "
            "WHERE username=%s ORDER BY object_type, scope_value",
            (args.user,)).fetchall()
    print(f"user       : {user['username']}"
          + ("  [DISABLED]" if user["disabled"] else ""))
    print(f"login      : {'yes' if user['can_log_in'] else 'no password set'}"
          + (f", changed {user['password_changed_at']:%Y-%m-%d}" if user["password_changed_at"] else ""))
    print(f"email      : {user['email'] or '(none — cannot self-service reset)'}")
    print(f"roles      : {', '.join(roles) or '(none)'}")
    print(f"db role    : {auth.db_role_for(roles)}")
    if scopes:
        for s in scopes:
            print(f"row scope  : {s['object_type']} = {s['scope_value']}")
    else:
        print("row scope  : (no grants — sees NOTHING of any scoped type)")
    return 0


def cmd_provision(args) -> int:
    """Delegates to provision_tenant.py, which remains the one provisioning
    path — two implementations of CREATE DATABASE is one too many."""
    import provision_tenant  # noqa: F401  (same directory)
    argv = ["--admin-url", args.admin_url, "--database", args.database]
    for pack in args.pack or []:
        argv += ["--pack", pack]
    if args.user:
        argv += ["--user", args.user, "--roles", args.roles]
    sys.argv = ["provision_tenant.py"] + argv
    provision_tenant.main()
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="oe-admin", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command", required=True)

    def with_url(sp):
        sp.add_argument("--url", required=True, help="tenant database DSN")
        return sp

    sp = sub.add_parser("provision", help="create + baseline a tenant database")
    sp.add_argument("--admin-url", required=True)
    sp.add_argument("--database", required=True)
    sp.add_argument("--pack", action="append")
    sp.add_argument("--user")
    sp.add_argument("--roles", default="")
    sp.set_defaults(fn=cmd_provision)

    sp = with_url(sub.add_parser("migrate", help="plan (default) or apply one tenant's schema delta"))
    sp.add_argument("--apply", action="store_true")
    sp.add_argument("--allow-destructive", action="store_true")
    sp.set_defaults(fn=cmd_migrate)

    sp = sub.add_parser("migrate-fleet", help="roll the registry out to every tenant, halt on first failure")
    sp.add_argument("--targets", required=True, help="file of tenant DSNs, one per line")
    sp.add_argument("--apply", action="store_true")
    sp.add_argument("--allow-destructive", action="store_true")
    sp.set_defaults(fn=cmd_migrate_fleet)

    sp = with_url(sub.add_parser("sync-due", help="run every due feed in derived order (the cron entrypoint)"))
    sp.add_argument("--source", help="limit to one source system")
    sp.add_argument("--dry-run", action="store_true")
    sp.set_defaults(fn=cmd_sync_due)

    sp = with_url(sub.add_parser("feed-health", help="feeds vs their declared cadence; exit 1 if any is stale"))
    sp.add_argument("--source")
    sp.set_defaults(fn=cmd_feed_health)

    sp = with_url(sub.add_parser("set-password", help="set a password (signs out every session)"))
    sp.add_argument("--user", required=True)
    sp.add_argument("--password", help="omit to be prompted")
    sp.set_defaults(fn=cmd_set_password)

    for name, fn in (("grant-role", cmd_grant_role), ("revoke-role", cmd_revoke_role)):
        sp = with_url(sub.add_parser(name))
        sp.add_argument("--user", required=True)
        sp.add_argument("--role", required=True)
        sp.set_defaults(fn=fn)

    sp = with_url(sub.add_parser("evaluate-rules",
                                 help="run case-finding for changed patients (cron)"))
    sp.add_argument("--all", action="store_true", help="every patient, not only changed ones")
    sp.set_defaults(fn=cmd_evaluate_rules)

    sp = with_url(sub.add_parser("retention", help="how long superseded history is kept, per table"))
    sp.add_argument("--table", required=True, help="a backing table, or '*' for every other table")
    sp.add_argument("--days", type=int, required=True)
    sp.add_argument("--reason", required=True, help="the legal or policy basis, recorded with it")
    sp.set_defaults(fn=cmd_retention)

    sp = with_url(sub.add_parser("prune-history", help="remove history past retention (dry run by default)"))
    sp.add_argument("--apply", action="store_true", help="remove, not just report")
    sp.set_defaults(fn=cmd_prune_history)

    sp = with_url(sub.add_parser("link-surgiscan",
                                 help="let a SurgiScan account sign in as this engine user"))
    sp.add_argument("--user", required=True)
    sp.add_argument("--subject", required=True, help="the SurgiScan (Supabase) user id")
    sp.set_defaults(fn=cmd_link_surgiscan)

    sp = with_url(sub.add_parser("disable-user", help="account off; immediate"))
    sp.add_argument("--user", required=True)
    sp.add_argument("--enable", action="store_true", help="re-enable instead")
    sp.set_defaults(fn=cmd_disable_user)

    sp = with_url(sub.add_parser("grant-scope", help="let a user see rows of a scoped type"))
    sp.add_argument("--user", required=True)
    sp.add_argument("--type", required=True)
    sp.add_argument("--value", required=True, help="scope value, or '*' for all rows")
    sp.set_defaults(fn=cmd_grant_scope)

    sp = with_url(sub.add_parser("revoke-scope"))
    sp.add_argument("--user", required=True)
    sp.add_argument("--type", required=True)
    sp.add_argument("--value", help="omit to revoke every value for the type")
    sp.set_defaults(fn=cmd_revoke_scope)

    sp = with_url(sub.add_parser("show-user", help="one person's whole authority, in one place"))
    sp.add_argument("--user", required=True)
    sp.set_defaults(fn=cmd_show_user)

    args = p.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
