"""The control plane CLI — thin wrappers, but wrappers an operator will trust
at 22:00, so the contract is tested: dry-run by default, refusals with exit
codes, and output that states consequences ("every existing session is now
signed out"), not just success.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import oe_admin  # noqa: E402

DB_URL = os.environ.get(
    "DATABASE_URL", "postgresql://postgres:postgres@127.0.0.1:54322/postgres")


def run(*argv):
    return oe_admin.main(list(argv))


def test_migrate_is_dry_run_by_default(gen, capsys):
    gen.execute("INSERT INTO object_type (api_name, backing_table) "
                "VALUES ('widget','widget')")
    ot = gen.execute("SELECT id FROM object_type WHERE api_name='widget'").fetchone()["id"]
    gen.execute("INSERT INTO property (object_type_id, api_name, data_type) "
                "VALUES (%s,'name','text')", (ot,))

    assert run("migrate", "--url", DB_URL) == 0
    out = capsys.readouterr().out
    assert "--apply" in out
    # and nothing happened
    exists = gen.execute("SELECT 1 FROM information_schema.tables "
                         "WHERE table_name='widget'").fetchone()
    assert exists is None

    assert run("migrate", "--url", DB_URL, "--apply") == 0
    assert gen.execute("SELECT 1 FROM information_schema.tables "
                       "WHERE table_name='widget'").fetchone()


def test_set_password_enforces_strength_with_exit_code(conn, capsys):
    assert run("set-password", "--url", DB_URL, "--user", "alice",
               "--password", "short") == 2
    assert "refused" in capsys.readouterr().err
    assert run("set-password", "--url", DB_URL, "--user", "alice",
               "--password", "orbit-battery-staple-9") == 0
    assert "signed out" in capsys.readouterr().out


def test_role_and_scope_round_trip_shows_in_show_user(conn, gen, capsys):
    gen.execute("INSERT INTO object_type (api_name, backing_table, row_scope_column) "
                "VALUES ('case','gadget','ward_code')")

    run("grant-role", "--url", DB_URL, "--user", "alice", "--role", "approver")
    run("grant-scope", "--url", DB_URL, "--user", "alice",
        "--type", "case", "--value", "W1")
    capsys.readouterr()

    assert run("show-user", "--url", DB_URL, "--user", "alice") == 0
    out = capsys.readouterr().out
    assert "approver" in out
    assert "case = W1" in out

    run("revoke-scope", "--url", DB_URL, "--user", "alice", "--type", "case")
    capsys.readouterr()
    run("show-user", "--url", DB_URL, "--user", "alice")
    assert "sees NOTHING of any scoped type" in capsys.readouterr().out


def test_grant_scope_refuses_an_unknown_type(conn, capsys):
    assert run("grant-scope", "--url", DB_URL, "--user", "alice",
               "--type", "no_such_type", "--value", "*") == 2
    assert "no object type" in capsys.readouterr().err


def test_show_user_names_the_reset_blocker(conn, capsys):
    """The operator diagnosing 'alice cannot reset her password' should see the
    reason in show-user, not in the mail server's logs."""
    conn.execute("INSERT INTO app_user (username) VALUES ('alice') ON CONFLICT DO NOTHING")
    run("show-user", "--url", DB_URL, "--user", "alice")
    assert "cannot self-service reset" in capsys.readouterr().out


def test_migrate_apply_reapplies_the_baseline_fixtures(gen, capsys):
    """The upgrade path must carry fixture-level DDL, not only the generator
    plan — a pre-change tenant upgraded by plan alone 500s on first login.
    Drop a fixtures-owned table; migrate --apply must bring it back."""
    gen.execute("DROP TABLE IF EXISTS row_scope_grant")
    assert run("migrate", "--url", DB_URL, "--apply") == 0
    assert "baseline fixtures applied" in capsys.readouterr().out
    assert gen.execute("SELECT 1 FROM information_schema.tables "
                       "WHERE table_name='row_scope_grant'").fetchone()
