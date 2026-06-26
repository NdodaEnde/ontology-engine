"""Invariant 6: deterministic lock ordering prevents deadlocks; lock_timeout
turns contention into a clean retryable error rather than a hang."""

import threading

import psycopg
from psycopg.rows import dict_row

from ontology_engine import engine
from ontology_engine.errors import LockTimeout
from tests.conftest import DB_URL


def test_crossed_order_does_not_deadlock(conn, make_po):
    a = make_po("POA", 10)
    b = make_po("POB", 20)

    barrier = threading.Barrier(2)
    results = {}

    def worker(name, first, second):
        c = psycopg.connect(DB_URL, autocommit=True, row_factory=dict_row)
        try:
            barrier.wait()
            for _ in range(25):
                engine.execute(
                    c, "touch_two",
                    {"first_id": str(first), "second_id": str(second)}, "alice",
                )
            results[name] = "ok"
        except Exception as e:  # noqa: BLE001
            results[name] = f"err:{type(e).__name__}"
        finally:
            c.close()

    # The two workers request the same two rows in OPPOSITE order. Without the
    # engine's deterministic lock ordering this deadlocks; with it, it serializes.
    t1 = threading.Thread(target=worker, args=("t1", a["id"], b["id"]))
    t2 = threading.Thread(target=worker, args=("t2", b["id"], a["id"]))
    t1.start(); t2.start(); t1.join(); t2.join()

    assert results == {"t1": "ok", "t2": "ok"}, results

    amounts = {
        r["po_number"]: r["total_amount"]
        for r in conn.execute(
            "SELECT po_number, total_amount FROM purchase_order"
        ).fetchall()
    }
    assert amounts["POA"] == 10 + 50   # 25 bumps from each of 2 workers
    assert amounts["POB"] == 20 + 50


def test_lock_timeout_surfaces_cleanly(conn, make_po):
    po = make_po()

    # A separate transaction holds the row lock and never lets go (until we
    # roll it back at the end).
    holder = psycopg.connect(DB_URL, autocommit=False, row_factory=dict_row)
    try:
        holder.execute("SELECT * FROM purchase_order WHERE id = %s FOR UPDATE", (po["id"],))

        raised = False
        try:
            engine.execute(
                conn, "set_po_status",
                {"po_id": str(po["id"]), "new_status": "reconciled"}, "bob",
                lock_timeout_ms=300,
            )
        except LockTimeout:
            raised = True
        assert raised, "expected a clean LockTimeout, not a hang"

        # The PO is unchanged; the contended action simply failed and is retryable.
        assert conn.execute(
            "SELECT status FROM purchase_order WHERE id = %s", (po["id"],)
        ).fetchone()["status"] == "open"
    finally:
        holder.rollback()
        holder.close()
