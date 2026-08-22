"""Operating theatre booking — the invariants the Clinix demo may show ONLY
because these tests prove them first (demo plan §3: no green race test, no
demo).

The centrepiece is the double-booking race: every booking locks the THEATRE
row FOR UPDATE, so two schedulers fighting for one slot get exactly one
booking and one refusal that names the conflict and offers the day's free
gaps. Everything else — back-to-back precision, cleaning refusals, the gated
emergency bump under one invocation id, the masked board — is the same engine
demonstrating itself through theatre-shaped declarations.
"""

import datetime
import os
import threading

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.rows import dict_row

from ontology_engine import auth, engine, proposals
from ontology_engine.errors import RevalidationError, ValidationError
from ontology_engine.runtime.app import app

client = TestClient(app)
DB_URL = os.environ.get(
    "DATABASE_URL", "postgresql://postgres:postgres@127.0.0.1:54322/postgres")

TOMORROW = (datetime.date.today() + datetime.timedelta(days=1)).isoformat()


def slot(start_hm, end_hm, day=TOMORROW):
    return f"{day}T{start_hm}:00", f"{day}T{end_hm}:00"


@pytest.fixture
def hospital(gen):
    """The healthcare pack loaded for real — the demo's own path — plus one
    theatre and one patient."""
    from ontology_engine.generator import apply_plan, build_plan
    from packs.healthcare import pack

    pack.load(gen)
    apply_plan(gen, build_plan(gen), allow_backfill=True)
    gen.execute("INSERT INTO theatre (theatre_code, name, discipline, status, active) "
                "VALUES ('T1','Theatre 1','general','open',true)")
    patient = gen.execute(
        "INSERT INTO patient (file_number, full_name) "
        "VALUES ('F1','Jane Dlamini') RETURNING id").fetchone()["id"]
    return gen, str(patient)


def book(conn, patient, case, start_hm, end_hm, theatre="T1", action="book_case",
         actor="clerk", **extra):
    start, end = slot(start_hm, end_hm)
    params = {"case_number": case, "theatre_code": theatre, "patient_id": patient,
              "starts_at": start, "ends_at": end, **extra}
    return engine.execute(conn, action, params, actor)


# ── the centrepiece ──────────────────────────────────────────────────────────
def test_two_schedulers_one_slot_exactly_one_booking(hospital):
    """Two concurrent book_case for the same slot: the theatre-row lock
    serializes them, the loser's revalidation sees the winner's committed case
    and refuses BY NAME — never a second booking, never a deadlock."""
    gen, patient = hospital
    barrier = threading.Barrier(2)
    results = {}

    def scheduler(name, case_number):
        c = psycopg.connect(DB_URL, autocommit=True, row_factory=dict_row)
        try:
            barrier.wait()
            book(c, patient, case_number, "10:00", "12:00", actor=name)
            results[name] = ("booked", case_number)
        except RevalidationError as e:
            results[name] = ("refused", str(e))
        finally:
            c.close()

    t1 = threading.Thread(target=scheduler, args=("clerk.a", "OT-1"))
    t2 = threading.Thread(target=scheduler, args=("clerk.b", "OT-2"))
    t1.start(); t2.start(); t1.join(); t2.join()

    outcomes = sorted(kind for kind, _ in results.values())
    assert outcomes == ["booked", "refused"], results
    (_, refusal), = [v for v in results.values() if v[0] == "refused"]
    (_, winner), = [v for v in results.values() if v[0] == "booked"]
    assert winner in refusal, "the refusal names the case that holds the slot"

    n = gen.execute("SELECT count(*) AS n FROM theatre_case "
                    "WHERE status='scheduled'").fetchone()["n"]
    assert n == 1, "exactly one booking exists"


def test_the_refusal_offers_the_days_free_gaps(hospital):
    gen, patient = hospital
    book(gen, patient, "OT-1", "10:00", "12:00")
    with pytest.raises(RevalidationError) as e:
        book(gen, patient, "OT-2", "11:00", "13:00")
    message = str(e.value)
    assert "OT-1" in message, "the conflict is named"
    assert "free that day" in message, "no arrives with alternatives"


def test_back_to_back_cases_coexist(hospital):
    """[start, end) precision: 08:00–10:00 and 10:00–12:00 both book."""
    gen, patient = hospital
    book(gen, patient, "OT-1", "08:00", "10:00")
    book(gen, patient, "OT-2", "10:00", "12:00")   # must not raise


def test_a_cancelled_case_frees_its_slot(hospital):
    gen, patient = hospital
    book(gen, patient, "OT-1", "10:00", "12:00")
    engine.execute(gen, "cancel_case",
                   {"case_number": "OT-1", "reason": "patient_unfit"}, "clerk")
    book(gen, patient, "OT-2", "10:00", "12:00")   # slot is free again
    with pytest.raises(RevalidationError, match="cancelled"):
        engine.execute(gen, "cancel_case",
                       {"case_number": "OT-1", "reason": "admin_error"}, "clerk")


def test_an_uncoded_reason_is_refused_by_the_schema(hospital):
    gen, patient = hospital
    book(gen, patient, "OT-1", "10:00", "12:00")
    with pytest.raises(ValidationError):
        engine.execute(gen, "cancel_case",
                       {"case_number": "OT-1", "reason": "dog ate it"}, "clerk")


def test_reschedule_revalidates_at_the_new_time(hospital):
    gen, patient = hospital
    book(gen, patient, "OT-1", "08:00", "10:00")
    book(gen, patient, "OT-2", "10:00", "12:00")
    start, end = slot("11:00", "13:00")
    with pytest.raises(RevalidationError, match="OT-2"):
        engine.execute(gen, "reschedule_case",
                       {"case_number": "OT-1", "starts_at": start, "ends_at": end,
                        "delay_reason": "previous_case_overran"}, "clerk")
    start, end = slot("13:00", "15:00")
    engine.execute(gen, "reschedule_case",
                   {"case_number": "OT-1", "starts_at": start, "ends_at": end,
                    "delay_reason": "previous_case_overran"}, "clerk")
    row = gen.execute("SELECT delay_reason FROM theatre_case "
                      "WHERE case_number='OT-1'").fetchone()
    assert row["delay_reason"] == "previous_case_overran", "the delay is data"


def test_a_cleaning_theatre_refuses_bookings(hospital):
    """The twin mirrors the room: lock it for cleaning and booking
    revalidation refuses; reopen and the same booking lands."""
    gen, patient = hospital
    engine.execute(gen, "lock_for_cleaning", {"theatre_code": "T1"}, "sister")
    with pytest.raises(RevalidationError, match="cleaning"):
        book(gen, patient, "OT-1", "10:00", "12:00")
    engine.execute(gen, "reopen_theatre", {"theatre_code": "T1"}, "sister")
    book(gen, patient, "OT-1", "10:00", "12:00")


# ── the emergency bump: the whole governance store in one beat ───────────────
def test_emergency_bump_is_gated_and_displaces_under_one_invocation(hospital):
    gen, patient = hospital
    gen.execute("INSERT INTO app_user (username) VALUES ('matron') "
                "ON CONFLICT DO NOTHING")
    gen.execute("INSERT INTO user_role (username, role) VALUES "
                "('matron','theatre_matron') ON CONFLICT DO NOTHING")
    book(gen, patient, "OT-ELECTIVE", "10:00", "12:00")

    start, end = slot("10:30", "12:30")
    pid = proposals.propose(
        gen, "emergency_book",
        {"case_number": "OT-EMERG", "theatre_code": "T1", "patient_id": patient,
         "starts_at": start, "ends_at": end}, "clerk")

    # NOTHING has moved yet — the elective still holds its slot
    row = gen.execute("SELECT status FROM theatre_case "
                      "WHERE case_number='OT-ELECTIVE'").fetchone()
    assert row["status"] == "scheduled"

    invocation = proposals.approve(gen, pid, "matron")

    cases = {r["case_number"]: r for r in
             gen.execute("SELECT * FROM theatre_case").fetchall()}
    assert cases["OT-ELECTIVE"]["status"] == "cancelled"
    assert cases["OT-ELECTIVE"]["cancellation_reason"] == "emergency_bump"
    assert cases["OT-EMERG"]["status"] == "scheduled"
    assert cases["OT-EMERG"]["urgency"] == "emergency"

    # one invocation id ties the bump to what bumped it
    audit = gen.execute(
        "SELECT DISTINCT target_id FROM audit_log WHERE invocation_id = %s",
        (invocation,)).fetchall()
    assert {r["target_id"] for r in audit} == {"OT-ELECTIVE", "OT-EMERG"}


def test_an_emergency_cannot_displace_a_case_in_progress(hospital):
    gen, patient = hospital
    book(gen, patient, "OT-LIVE", "10:00", "12:00")
    gen.execute("UPDATE theatre_case SET status='in_progress' "
                "WHERE case_number='OT-LIVE'")
    start, end = slot("10:30", "12:30")
    pid = proposals.propose(
        gen, "emergency_book",
        {"case_number": "OT-EMERG", "theatre_code": "T1", "patient_id": patient,
         "starts_at": start, "ends_at": end}, "clerk")
    gen.execute("INSERT INTO app_user (username) VALUES ('matron') "
                "ON CONFLICT DO NOTHING")
    gen.execute("INSERT INTO user_role (username, role) VALUES "
                "('matron','theatre_matron') ON CONFLICT DO NOTHING")
    with pytest.raises(RevalidationError, match="OT-LIVE"):
        proposals.approve(gen, pid, "matron")


# ── the board works masked ───────────────────────────────────────────────────
def test_the_board_works_masked(hospital, bearer):
    """An app_read clerk sees the whole operational board — times, status,
    urgency, readiness — and cannot see procedure or surgeon. POPIA on a
    screen, enforced by the database."""
    gen, patient = hospital
    book(gen, patient, "OT-1", "10:00", "12:00",
         procedure_text="laparoscopic cholecystectomy", surgeon="Dr Naidoo")

    rows = client.get("/objects/theatre_case",
                      headers=bearer("alice")).json()["data"]
    (case,) = rows
    assert case["case_number"] == "OT-1" and case["status"] == "scheduled"
    assert "procedure_text" not in case and "surgeon" not in case

    cleared = client.get("/objects/theatre_case",
                         headers=bearer("dr.x", auth.PII_ROLE)).json()["data"]
    assert cleared[0]["surgeon"] == "Dr Naidoo"


def test_the_pack_ships_the_theatre_screens(hospital, bearer):
    from ontology_engine import views
    gen, _ = hospital
    declared = {v["api_name"] for v in views.list_views(gen)}
    assert {"theatre_board", "at_risk_cases", "theatre_schedule",
            "theatre_analytics"} <= declared
    board = views.get_view(gen, "theatre_board")
    assert board["layout"] == "board"
    assert board["panels"][0]["group_by"] == "theatre_code"
    assert all(not c["pii"] for c in board["panels"][0]["columns"]), \
        "the board is operational by construction"


def test_at_risk_means_authorisation_pending(hospital, bearer):
    gen, patient = hospital
    book(gen, patient, "OT-OK", "08:00", "09:00", authorisation_status="approved")
    book(gen, patient, "OT-RISK", "10:00", "11:00")     # defaults to pending
    rows = client.get(
        "/objects/theatre_case?authorisation_status=pending&status=scheduled",
        headers=bearer("alice")).json()["data"]
    assert [r["case_number"] for r in rows] == ["OT-RISK"]


# ── the UI's server needs (theatre-ui-spec) ──────────────────────────────────
def test_the_day_filter_is_the_hospitals_day(hospital, bearer):
    """'Today' on the board is deployment-local midnight to midnight — not
    UTC's — and the column must be readable, like every other filter."""
    gen, patient = hospital
    book(gen, patient, "OT-TOM", "08:00", "09:00")
    day_after = (datetime.date.today() + datetime.timedelta(days=2)).isoformat()
    s, e = slot("08:00", "09:00", day=day_after)
    engine.execute(gen, "book_case",
                   {"case_number": "OT-LATER", "theatre_code": "T1", "patient_id": patient,
                    "starts_at": s, "ends_at": e}, "clerk")

    rows = client.get(f"/objects/theatre_case?day_column=starts_at&day={TOMORROW}",
                      headers=bearer("alice")).json()["data"]
    assert [r["case_number"] for r in rows] == ["OT-TOM"]
    assert client.get("/objects/theatre_case?day=2026-01-01",
                      headers=bearer("alice")).status_code == 400
    assert client.get("/objects/theatre_case?day_column=starts_at&day=nope",
                      headers=bearer("alice")).status_code == 400


def test_config_names_the_deployment(monkeypatch):
    monkeypatch.setenv("OE_CONSOLE_TITLE", "Clinix Theatre Operations Hub")
    assert client.get("/config").json()["data"]["title"] == "Clinix Theatre Operations Hub"


def test_analytics_ships_cancellations_and_overruns(hospital):
    from ontology_engine import views
    gen, _ = hospital
    panels = views.get_view(gen, "theatre_analytics")["panels"]
    dims = {p["chart"]["dimension"]: p["chart"] for p in panels}
    assert dims["cancellation_reason"]["agg"] == "count"
    assert dims["theatre_code"]["agg"] in ("count", "sum")
    assert any(p["chart"].get("value") == "overrun_minutes" for p in panels)
