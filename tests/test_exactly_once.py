"""Invariant 2: a double-click cannot run an approved action twice.

Two concurrent approvals of the same proposal: exactly one executes, the other
loses the atomic status-transition race and raises AlreadyDecided."""

import threading

import psycopg
from psycopg.rows import dict_row

from ontology_engine import proposals
from ontology_engine.errors import AlreadyDecided
from tests.conftest import DB_URL


def test_concurrent_approval_runs_exactly_once(conn, make_po):
    po = make_po()
    pid = proposals.propose(
        conn, "set_po_status",
        {"po_id": str(po["id"]), "new_status": "reconciled"}, "alice",
    )

    barrier = threading.Barrier(2)
    results = {}

    def worker(name):
        c = psycopg.connect(DB_URL, autocommit=True, row_factory=dict_row)
        try:
            barrier.wait()
            inv = proposals.approve(c, pid, "bob")
            results[name] = ("ok", inv)
        except Exception as e:  # noqa: BLE001
            results[name] = ("err", type(e).__name__)
        finally:
            c.close()

    t1 = threading.Thread(target=worker, args=("t1",))
    t2 = threading.Thread(target=worker, args=("t2",))
    t1.start(); t2.start(); t1.join(); t2.join()

    oks = [v for v in results.values() if v[0] == "ok"]
    errs = [v for v in results.values() if v[0] == "err"]
    assert len(oks) == 1, results
    assert len(errs) == 1 and errs[0][1] == "AlreadyDecided", results

    # The action ran exactly once: one audit row FOR THE ACTION (create_po's
    # setup row is separate), and exactly one row under the winning invocation.
    assert conn.execute(
        "SELECT count(*) AS n FROM audit_log WHERE action_api_name = 'set_po_status'"
    ).fetchone()["n"] == 1
    assert conn.execute(
        "SELECT count(*) AS n FROM audit_log WHERE invocation_id = %s", (oks[0][1],)
    ).fetchone()["n"] == 1
    assert conn.execute(
        "SELECT status FROM purchase_order WHERE id = %s", (po["id"],)
    ).fetchone()["status"] == "reconciled"
    pr = conn.execute(
        "SELECT status, resulting_invocation_id FROM proposal WHERE id = %s", (pid,)
    ).fetchone()
    assert pr["status"] == "approved"
    assert pr["resulting_invocation_id"] == oks[0][1]
