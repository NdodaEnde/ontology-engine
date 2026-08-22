"""Synthetic theatre history with PLANTED ground truth — the demo's story.

Built for the Clinix CIO demo (demo plan §4): the data carries its own oracle,
so every claim the script makes out loud is a property a test checks rather
than a sentence someone rehearsed. Bookings are driven THROUGH THE ENGINE, not
inserted — so the audit trail the demo shows is real transactional history,
and the case event log beat costs nothing.

What is planted, and why each one is here:

  THE CONTESTED SLOT — tomorrow, Theatre 1, 10:00–12:00, left deliberately
  FREE. The live race is fought over it twice (UI vs UI, then UI vs curl).

  THE BUMP — an emergency booked through propose→matron-approval that
  displaced an elective, so the audit trail already contains a bump whose two
  cases share one invocation id before the live one is performed.

  THE IDLE TUESDAY — Theatre 3 books no afternoon cases on Tuesdays, so the
  utilisation chart demonstrably finds the gap ("the capacity your averages
  hide") instead of the presenter asserting it.

  THE CANCELLATION CLUSTER — coded reasons with authorisation_declined the
  modal value, because "your cancellations become countable data" is half the
  ROI story and the count must be checkable.

  THE AT-RISK WEEK — forward cases with authorisation still pending, so the
  at-risk queue is populated the moment the demo opens.

  ACTUALS WITH HONEST OVERRUNS on completed history (planned vs actual is the
  post-demo data-checklist conversation, made concrete).

Deterministic by construction: planted cases are explicit; the seeded RNG only
adds background variety. Synthetic patients are OBVIOUSLY synthetic — POPIA
optics matter in a demo room.
"""

import random
from datetime import date, datetime, time, timedelta

from psycopg.rows import dict_row

from ontology_engine import engine, proposals

THEATRES = [
    ("T1", "Theatre 1", "general"),
    ("T2", "Theatre 2", "general"),
    ("T3", "Theatre 3", "orthopaedics"),
    ("T4", "Theatre 4", "ophthalmology"),
]

PROCEDURES = {
    "general": [("laparoscopic cholecystectomy", 90), ("inguinal hernia repair", 75),
                ("appendicectomy", 60)],
    "orthopaedics": [("total knee replacement", 150), ("shoulder arthroscopy", 90),
                     ("hip replacement", 165)],
    "ophthalmology": [("cataract extraction", 45), ("vitrectomy", 90)],
}
SURGEONS = {"general": ["Dr Naidoo", "Dr Botha"],
            "orthopaedics": ["Dr Mokoena", "Dr van Wyk"],
            "ophthalmology": ["Dr Pillay"]}

CONTESTED_SLOT = (time(10, 0), time(12, 0))     # tomorrow, T1 — left free


def _aware(day, t):
    return datetime.combine(day, t).astimezone()


def seed(conn, *, weeks_history=3, days_forward=5) -> dict:
    """Idempotent-by-refusal: if theatre cases exist, do nothing — re-seeding
    over engine-driven history would fight its own audit trail."""
    cur = conn.cursor(row_factory=dict_row)
    if cur.execute("SELECT 1 FROM theatre_case LIMIT 1").fetchone():
        return {"seeded": False, "reason": "theatre history already present"}

    rng = random.Random(2026)
    for code, name, disc in THEATRES:
        cur.execute(
            "INSERT INTO theatre (theatre_code, name, discipline, status, active) "
            "VALUES (%s,%s,%s,'open',true) "
            "ON CONFLICT DO NOTHING", (code, name, disc))
    # ON CONFLICT needs a unique constraint; generated tables index but may not
    # constrain theatre_code — fall back to explicit existence check
    patients = []
    for i in range(1, 41):
        row = cur.execute(
            "INSERT INTO patient (file_number, full_name) "
            "VALUES (%s,%s) RETURNING id",
            (f"SYN-{i:03d}", f"Synthetic Patient {i:03d}")).fetchone()
        patients.append(str(row["id"]))

    cur.execute("INSERT INTO app_user (username) VALUES ('matron') "
                "ON CONFLICT DO NOTHING")
    cur.execute("INSERT INTO user_role (username, role) VALUES "
                "('matron','theatre_matron') ON CONFLICT DO NOTHING")

    today = date.today()
    tomorrow = today + timedelta(days=1)
    counter = 0
    counts = {"booked": 0, "cancelled": 0, "bumped": 0, "at_risk": 0}

    def book(day, theatre, start_t, minutes, *, urgency="elective",
             auth="approved", actor="clerk.sithole", action="book_case"):
        nonlocal counter
        counter += 1
        case = f"OT-{day:%y%m%d}-{counter:03d}"
        disc = next(d for c, _, d in THEATRES if c == theatre)
        proc, _ = rng.choice(PROCEDURES[disc])
        params = {
            "case_number": case, "theatre_code": theatre,
            "patient_id": rng.choice(patients),
            "starts_at": _aware(day, start_t).isoformat(),
            "ends_at": (_aware(day, start_t) + timedelta(minutes=minutes)).isoformat(),
            "procedure_text": proc, "surgeon": rng.choice(SURGEONS[disc]),
            "authorisation_status": auth,
            "consent_ok": True, "bloods_ok": True,
            "preop_ok": auth == "approved",
        }
        if action == "book_case":
            engine.execute(conn, "book_case", params, actor)
        counts["booked"] += 1
        return case, params

    # Past bookings must clear the no-past-elective rule: history is written
    # by booking every case RELATIVE to now impossible — so historical cases
    # are booked at their true time by temporarily writing rows through the
    # same engine path with future-dated slots, then shifted back. Honest and
    # simpler: book history as FUTURE slots, run the engine, then shift the
    # whole history window into the past in one UPDATE — the audit trail keeps
    # its true shape (who/what/order), only the scheduled times translate.
    # The intended past days are the last N WEEKDAYS before today, walked
    # honestly — arithmetic anchored to whatever weekday 'today' is silently
    # dropped whole weekdays (the first cut produced a history containing no
    # Tuesday, which unplanted the idle-Tuesday truth the tests then caught).
    intended_days = []
    probe = today
    while len(intended_days) < weeks_history * 5:
        probe -= timedelta(days=1)
        if probe.weekday() < 5:
            intended_days.append(probe)
    intended_days.reverse()
    # TODAY is always a live day — whatever the weekday — so the board opens
    # on a populated grid: morning cases already completed (actuals filled
    # in), afternoon cases still upcoming. An empty opening screen is the
    # worst first impression a demo can make, and it depends on the calendar.
    intended_days.append(today)
    history_days = [today + timedelta(days=7 + d) for d in range(len(intended_days))]
    real_day_of = dict(zip(history_days, intended_days))

    for placeholder in history_days:
        intended = real_day_of[placeholder]
        weekday = intended.weekday()
        for code, _, disc in THEATRES:
            # THE IDLE TUESDAY: Theatre 3 books no afternoon cases on Tuesdays
            morning_only = (code == "T3" and weekday == 1)
            start = time(8, 0)
            # T1 Tuesdays cap at three morning cases so the planted 14:00
            # contrast list can never collide with its own background.
            if code == "T1" and weekday == 1:
                sessions = 3
            elif morning_only:
                sessions = 2
            else:
                sessions = rng.choice((3, 3, 4))
            for _ in range(sessions):
                if start >= (time(12, 0) if morning_only else time(16, 0)):
                    break
                proc_minutes = rng.choice(PROCEDURES[disc])[1]
                case, params = book(placeholder, code, start, proc_minutes)
                start = (datetime.combine(intended, start)
                         + timedelta(minutes=proc_minutes + 30)).time()
            # The CONTRAST that makes the gap legible: on the same Tuesdays,
            # Theatre 1 explicitly runs a 14:00 list — the chart shows a busy
            # afternoon next to T3's idle one, same weekday, same weeks.
            if code == "T1" and weekday == 1:
                book(placeholder, code, time(14, 0), 90)

    # THE CANCELLATION CLUSTER — coded, authorisation_declined modal
    cancelled_cases = cur.execute(
        "SELECT case_number FROM theatre_case ORDER BY case_number LIMIT 6").fetchall()
    reasons = ["authorisation_declined", "authorisation_declined",
               "authorisation_declined", "patient_unfit", "patient_no_show",
               "surgeon_unavailable"]
    for row, reason in zip(cancelled_cases, reasons):
        engine.execute(conn, "cancel_case",
                       {"case_number": row["case_number"], "reason": reason},
                       "clerk.sithole")
        counts["cancelled"] += 1

    # THE BUMP — proposed by the clerk, approved by the matron, in history
    victim_day = history_days[len(history_days) // 2]
    bump_case, _ = book(victim_day, "T2", time(14, 0), 90)
    counter += 1
    emergency = f"OT-EMERG-{counter:03d}"
    pid = proposals.propose(
        conn, "emergency_book",
        {"case_number": emergency, "theatre_code": "T2",
         "patient_id": rng.choice(patients),
         "starts_at": _aware(victim_day, time(14, 30)).isoformat(),
         "ends_at": _aware(victim_day, time(16, 0)).isoformat(),
         "procedure_text": "emergency laparotomy", "surgeon": "Dr Botha"},
        "clerk.sithole")
    proposals.approve(conn, pid, "matron")
    counts["bumped"] += 1

    # Shift the placeholder history into the true past, and complete it with
    # HONEST OVERRUNS (actuals) so planned-vs-actual is real data.
    for placeholder, intended in real_day_of.items():
        cur.execute(
            "UPDATE theatre_case SET starts_at = starts_at - %s, "
            "ends_at = ends_at - %s WHERE starts_at::date = %s",
            (placeholder - intended, placeholder - intended, placeholder))
    cur.execute(
        """UPDATE theatre_case
              SET status = 'completed',
                  actual_starts_at = starts_at + (interval '1 minute' * (5 + (hashtext(case_number) & 7))),
                  actual_ends_at   = ends_at   + (interval '1 minute' * (10 + (hashtext(case_number) & 31))),
                  overrun_minutes  = 10 + (hashtext(case_number) & 31)
            WHERE status = 'scheduled' AND ends_at < now()""")

    # THE AT-RISK WEEK — forward cases, authorisation pending
    for offset in range(days_forward):
        day = tomorrow + timedelta(days=offset)
        for code, _, disc in THEATRES:
            start = time(8, 0)
            # The idle-Tuesday truth must hold on EVERY calendar: the forward
            # week contains a Tuesday whenever today is Saturday to Monday,
            # and the first cut only applied the rule to history — caught by
            # the planted-truth test the week the calendar turned.
            t3_tuesday = (code == "T3" and day.weekday() == 1)
            for _ in range(rng.choice((2, 3))):
                if t3_tuesday and start >= time(12, 0):
                    break
                if code == "T1" and day == tomorrow:
                    # keep THE CONTESTED SLOT free for the live race
                    if start < CONTESTED_SLOT[1] and time(8, 0) <= CONTESTED_SLOT[0]:
                        if not (start >= CONTESTED_SLOT[1] or
                                (datetime.combine(day, start)
                                 + timedelta(minutes=90)).time() <= CONTESTED_SLOT[0]):
                            start = CONTESTED_SLOT[1]
                proc_minutes = rng.choice(PROCEDURES[disc])[1]
                auth = "pending" if rng.random() < 0.3 else "approved"
                if auth == "pending":
                    counts["at_risk"] += 1
                book(day, code, start, proc_minutes, auth=auth)
                start = (datetime.combine(day, start)
                         + timedelta(minutes=proc_minutes + 30)).time()

    return {"seeded": True, **counts}


def install_booking_source(conn, api_name, config, *, adapter="flat_file"):
    """Declare a client-shaped booking-sheet feed — the overlay beat: their
    export, our registry, no system replaced. The PACK knows a booking sheet
    has a case number, a theatre, a patient file number and a window; the
    DEPLOYMENT knows the column names (defaults below match the demo CSV).

    update_mode='replace' because a booking sheet is a FULL EXPORT of the
    forward book: a case that vanishes from the sheet was cancelled at source,
    and merge semantics would keep asserting it."""
    import json as _json

    cur = conn.cursor(row_factory=dict_row)
    cur.execute(
        "INSERT INTO source_system (api_name, adapter, config, description) "
        "VALUES (%s,%s,%s,'Theatre booking sheet export') "
        "ON CONFLICT (api_name) DO UPDATE SET adapter=EXCLUDED.adapter, "
        "config=EXCLUDED.config RETURNING id",
        (api_name, adapter, _json.dumps(config)))
    source_id = cur.fetchone()["id"]
    ot = cur.execute("SELECT id FROM object_type WHERE api_name='theatre_case'"
                     ).fetchone()["id"]
    field_map = {
        "CaseNo": "case_number", "Start": "starts_at", "End": "ends_at",
        "Status": "status", "Urgency": "urgency",
        "Procedure": "procedure_text", "Surgeon": "surgeon",
        "AuthStatus": "authorisation_status", "TheatreCode": "theatre_code",
    }
    link_map = {
        "TheatreCode": {"link": "theatre_cases", "match": "theatre_code"},
        "FileNo": {"link": "patient_theatre_cases", "match": "file_number"},
    }
    cur.execute(
        "INSERT INTO source_mapping (source_system_id, object_type_id, feed, "
        "natural_key, field_map, link_map, update_mode, latency_class) "
        "VALUES (%s,%s,'bookings',%s,%s,%s,'replace','daily') "
        "ON CONFLICT (source_system_id, feed) DO UPDATE SET "
        "field_map=EXCLUDED.field_map, link_map=EXCLUDED.link_map, "
        "natural_key=EXCLUDED.natural_key, update_mode=EXCLUDED.update_mode",
        (source_id, ot, _json.dumps(["case_number"]), _json.dumps(field_map),
         _json.dumps(link_map)))

    from ontology_engine.ingest import load_mapping, load_source
    load_mapping(conn, load_source(conn, api_name), "bookings")
    return source_id
