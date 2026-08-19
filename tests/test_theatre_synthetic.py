"""The demo's story data — every planted truth is asserted, so the script's
claims are properties, not rehearsed sentences (demo plan §4).
"""

import datetime

import pytest

from ontology_engine.ingest import sync
from packs.healthcare import theatre_synthetic

TOMORROW = datetime.date.today() + datetime.timedelta(days=1)


@pytest.fixture
def story(gen):
    from ontology_engine.generator import apply_plan, build_plan
    from packs.healthcare import pack
    pack.load(gen)
    apply_plan(gen, build_plan(gen), allow_backfill=True)
    outcome = theatre_synthetic.seed(gen)
    assert outcome["seeded"] is True
    return gen, outcome


def test_seed_refuses_to_run_twice(story):
    gen, _ = story
    again = theatre_synthetic.seed(gen)
    assert again["seeded"] is False, \
        "re-seeding over engine-driven history would fight its own audit trail"


def test_the_contested_slot_is_free(story):
    """Tomorrow, T1, 10:00–12:00 — the live race's battleground must be open."""
    gen, _ = story
    lo, hi = (theatre_synthetic._aware(TOMORROW, t)
              for t in theatre_synthetic.CONTESTED_SLOT)
    n = gen.execute(
        "SELECT count(*) AS n FROM theatre_case "
        "WHERE theatre_code='T1' AND status IN ('scheduled','in_progress') "
        "AND starts_at < %s AND ends_at > %s", (hi, lo)).fetchone()["n"]
    assert n == 0


def test_the_idle_tuesday_is_findable(story):
    """Theatre 3 books nothing on Tuesday afternoons — the chart's gap is a
    property of the data, not a slide."""
    gen, _ = story
    # timestamptz comes back aware; the plant is in DEPLOYMENT-LOCAL time, so
    # the assertion converts the same way — extract(hour) in the DB session's
    # zone (UTC) would look two hours west of the truth.
    rows = gen.execute(
        "SELECT theatre_code, starts_at, status FROM theatre_case "
        "WHERE status <> 'cancelled'").fetchall()
    local = [(r["theatre_code"], r["starts_at"].astimezone(), r["status"])
             for r in rows]
    t3_tue_pm = [1 for code, s, _ in local
                 if code == "T3" and s.weekday() == 1 and s.hour >= 12]
    assert not t3_tue_pm, "T3 Tuesday afternoons are idle by construction"
    t1_tue_pm = [1 for code, s, status in local
                 if code == "T1" and s.weekday() == 1 and s.hour >= 12
                 and status == "completed"]
    assert t1_tue_pm, "T1 runs the same Tuesday afternoons — the gap is T3's alone"


def test_the_bump_is_already_in_the_audit_trail(story):
    """One invocation id ties the historical bump's two cases together —
    the beat is shown from real transactional history, not narrated."""
    gen, _ = story
    bumped = gen.execute(
        "SELECT case_number FROM theatre_case "
        "WHERE cancellation_reason='emergency_bump'").fetchall()
    assert len(bumped) == 1
    rows = gen.execute(
        """SELECT DISTINCT target_id FROM audit_log
            WHERE invocation_id = (
                SELECT invocation_id FROM audit_log
                 WHERE target_id = %s AND action_api_name='emergency_book')""",
        (bumped[0]["case_number"],)).fetchall()
    assert len(rows) == 2, "the bump and what it bumped share one invocation"


def test_the_cancellation_cluster_is_countable(story):
    gen, _ = story
    rows = gen.execute(
        "SELECT cancellation_reason, count(*) AS n FROM theatre_case "
        "WHERE status='cancelled' AND cancellation_reason <> 'emergency_bump' "
        "GROUP BY 1 ORDER BY n DESC").fetchall()
    assert rows[0]["cancellation_reason"] == "authorisation_declined", \
        "the modal cancellation reason is the authorisation story"
    assert sum(r["n"] for r in rows) == 6


def test_the_at_risk_queue_is_populated(story):
    gen, outcome = story
    n = gen.execute(
        "SELECT count(*) AS n FROM theatre_case "
        "WHERE status='scheduled' AND authorisation_status='pending'").fetchone()["n"]
    assert n == outcome["at_risk"] and n >= 3


def test_history_carries_honest_actuals(story):
    """Completed cases have actuals that OVERRAN the plan — planned-vs-actual
    is real data, and the post-demo checklist conversation has something to
    point at."""
    gen, _ = story
    row = gen.execute(
        """SELECT count(*) AS n,
                  count(*) FILTER (WHERE actual_ends_at > ends_at) AS overran
             FROM theatre_case WHERE status='completed'""").fetchone()
    assert row["n"] > 20
    assert row["overran"] == row["n"], "every completed case carries its overrun"


def test_their_shaped_booking_sheet_ingests_idempotently(story, tmp_path):
    """The overlay beat: a client-shaped CSV syncs through the declared
    mapping, links resolve by code and file number, and a re-run converges."""
    gen, _ = story
    path = tmp_path / "bookings.csv"
    day = TOMORROW.isoformat()
    path.write_text(
        "CaseNo,TheatreCode,FileNo,Start,End,Status,Urgency,Procedure,Surgeon,AuthStatus\n"
        f"SHEET-001,T2,SYN-001,{day}T18:00:00,{day}T19:00:00,scheduled,elective,hernia repair,Dr Naidoo,approved\n"
        f"SHEET-002,T4,SYN-002,{day}T18:00:00,{day}T18:45:00,scheduled,elective,cataract extraction,Dr Pillay,pending\n")
    theatre_synthetic.install_booking_source(gen, "clinix_sheet", {"path": str(path)})

    first = sync(gen, "clinix_sheet", "bookings")["counts"]
    assert first["inserted"] == 2 and first["rejected"] == 0

    second = sync(gen, "clinix_sheet", "bookings")["counts"]
    assert second["inserted"] == 0 and second["unchanged"] == 2

    row = gen.execute("SELECT theatre_id, patient_id FROM theatre_case "
                      "WHERE case_number='SHEET-001'").fetchone()
    assert row["theatre_id"] is not None and row["patient_id"] is not None, \
        "links resolved by theatre code and patient file number"
