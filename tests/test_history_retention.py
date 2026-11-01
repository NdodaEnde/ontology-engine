"""History retention: superseded versions leave only by policy, only when
closed before the cutoff, and every run is on record."""

import datetime as dt

import psycopg
import pytest

from ontology_engine import retention
from ontology_engine.generator import apply_plan, build_plan
from packs.healthcare import pack

NOW = dt.datetime.now(dt.timezone.utc)


@pytest.fixture
def ward_history(gen):
    pack.load(gen)
    apply_plan(gen, build_plan(gen))
    gen.execute("DELETE FROM history_retention")
    wid = gen.execute("INSERT INTO ward (ward_code, name) VALUES ('W9', 'old name') RETURNING id").fetchone()["id"]
    gen.execute("UPDATE ward SET name = 'new name' WHERE id = %s", (wid,))      # closes version 1
    # Age the closed version, as if superseded ten years ago (direct, test-only:
    # the guard forbids it, so it is done with the trigger off).
    gen.execute("ALTER TABLE object_history DISABLE TRIGGER object_history_no_rewrite")
    gen.execute("UPDATE object_history SET valid_from = now() - interval '11 years', "
                "valid_to = now() - interval '10 years' WHERE table_name = 'ward' AND object_id = %s "
                "AND valid_to IS NOT NULL", (str(wid),))
    gen.execute("ALTER TABLE object_history ENABLE TRIGGER object_history_no_rewrite")
    yield gen, str(wid)
    gen.execute("DELETE FROM history_retention")


def _versions(conn, wid):
    return conn.execute("SELECT count(*) AS n FROM object_history WHERE table_name = 'ward' AND object_id = %s",
                        (wid,)).fetchone()["n"]


def test_without_a_policy_nothing_is_pruned(ward_history):
    conn, wid = ward_history
    assert retention.prune(conn, actor="test", apply=True) == {}
    assert _versions(conn, wid) == 2


def test_a_policy_removes_only_closed_versions_past_it_and_logs_the_run(ward_history):
    conn, wid = ward_history
    retention.set_policy(conn, "*", 6 * 365, "HPCSA: six years after last contact")
    dry = retention.prune(conn, actor="test")
    assert dry["ward"]["removable"] >= 1 and _versions(conn, wid) == 2      # a dry run removes nothing
    done = retention.prune(conn, actor="test", apply=True)
    assert done["ward"]["removed"] >= 1
    assert _versions(conn, wid) == 1                                        # the current state stays
    assert conn.execute("SELECT state->>'name' AS n FROM object_history WHERE object_id = %s",
                        (wid,)).fetchone()["n"] == "new name"
    assert conn.execute("SELECT rows_removed FROM history_prune_log WHERE table_name = 'ward' "
                        "ORDER BY id DESC LIMIT 1").fetchone()["rows_removed"] == done["ward"]["removed"]


def test_the_database_refuses_an_open_or_recent_version_even_in_a_prune_run(ward_history):
    conn, wid = ward_history
    with pytest.raises(psycopg.errors.RaiseException, match="append-only"):
        with conn.transaction():
            conn.execute("SELECT set_config('app.history_prune_before', %s, true)", (NOW.isoformat(),))
            conn.execute("DELETE FROM object_history WHERE object_id = %s AND valid_to IS NULL", (wid,))
    with pytest.raises(psycopg.errors.RaiseException, match="append-only"):
        with conn.transaction():
            conn.execute("DELETE FROM object_history WHERE object_id = %s", (wid,))   # no prune run at all
