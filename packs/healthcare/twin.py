"""The operational twin (step 5): the hospital's wards and theatres as the
engine knows them, played forward.

  GET  /twin/occupancy        census, length of stay and arrival shape per ward,
                              reconstructed from the engine's encounters
  POST /twin/whatif           a ward with N beds, more or fewer arrivals,
                              shorter or longer stays: baseline vs scenario
  POST /twin/theatre-plan     which waiting cases go into which sessions

Ward stays come from encounters and their history (object_history, step 4b):
an encounter's ward_id changing between versions is a transfer, timed by that
version's ADT message (event_at, MSH-7), so a year of history loaded in one
afternoon still lands on the right days. Admission and discharge use their own
recorded times. The arithmetic is occupancy.py's, unchanged.

Reads run as the CALLER (their database role and row scope), so a ward
manager scoped to two wards models those two wards and no others.
"""

import datetime as dt
import pathlib

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from psycopg import sql
from psycopg.rows import dict_row

from ontology_engine.runtime import db
from ontology_engine.runtime.pack_api import current_claims, register_page, register_router

from . import occupancy as occ
from . import theatre_plan

router = APIRouter(prefix="/twin", tags=["operational twin"])
register_router(router)
register_page("/twin/", "Operational twin",
              "Ward what-if and theatre-list planning")

PAGE = pathlib.Path(__file__).parent / "twin_page.html"


@router.get("/", include_in_schema=False)
def page():
    """Unauthenticated like the console: the page holds no data and uses the
    console's session for every call it makes."""
    return FileResponse(PAGE, media_type="text/html")


def _naive_utc(value):
    if value is None:
        return None
    if isinstance(value, str):
        value = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if value.tzinfo is not None:
        value = value.astimezone(dt.timezone.utc).replace(tzinfo=None)
    return value


def events_from_engine(conn, role, actor) -> list:
    """ADT events rebuilt from encounters and their versions, read as the caller."""
    with conn.transaction():
        cur = conn.cursor(row_factory=dict_row)
        cur.execute("SELECT set_config('app.actor', %s, true)", (str(actor),))
        cur.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(role)))
        wards = {str(r["id"]): r["ward_code"] for r in cur.execute(
            "SELECT id, ward_code FROM ward").fetchall()}
        encounters = cur.execute(
            "SELECT id, admitted_at, discharged_at, admission_type, discipline "
            "FROM encounter WHERE admitted_at IS NOT NULL").fetchall()
        view = "object_history_cleared" if role == "app_pii" else "object_history_redacted"
        versions = cur.execute(sql.SQL(
            "SELECT object_id, valid_from, state ->> 'ward_id' AS ward_id, "
            "       state ->> 'discharged_at' AS discharged_at, state ->> 'event_at' AS event_at "
            "  FROM {} WHERE table_name = 'encounter' ORDER BY object_id, valid_from").format(
                sql.Identifier(view))).fetchall()

    by_encounter = {}
    for v in versions:
        by_encounter.setdefault(v["object_id"], []).append(v)

    events = []
    for e in encounters:
        eid = str(e["id"])
        history = by_encounter.get(eid, [])
        admitted = _naive_utc(e["admitted_at"])
        first_seen = _naive_utc(history[0]["valid_from"]) if history else admitted
        ward = None
        for i, v in enumerate(history):
            code = wards.get(v["ward_id"]) if v["ward_id"] else None
            if code is None or code == ward:
                continue
            if ward is None:
                events.append(occ.AdtEvent(eid, occ.ADMIT, admitted, first_seen, code,
                                           e["admission_type"], e["discipline"]))
            else:
                # The message's own time; when the engine learned it only if
                # the feed sent none.
                at = _naive_utc(v["event_at"] or v["valid_from"])
                events.append(occ.AdtEvent(eid, occ.TRANSFER, at, _naive_utc(v["valid_from"]), code))
            ward = code
        if ward is not None and e["discharged_at"]:
            left = _naive_utc(e["discharged_at"])
            recorded = next((_naive_utc(v["valid_from"]) for v in history if v["discharged_at"]), left)
            events.append(occ.AdtEvent(eid, occ.DISCHARGE, left, recorded))
    return events


def _stays(claims, window_end, policy):
    with db.connection() as conn:
        events = events_from_engine(conn, claims.db_role, claims.username)
    return occ.stays_from_events(events, policy=policy, window_end=window_end)


def _window(start, end):
    try:
        start, end = _naive_utc(start), _naive_utc(end)
    except ValueError:
        raise HTTPException(400, "start and end must be ISO 8601 times")
    if start >= end:
        raise HTTPException(400, "start must be before end")
    return start, end


@router.get("/occupancy")
def occupancy(ward: str, start: str, end: str, beds: int = Query(default=None),
              policy: str = Query(default=occ.CENSOR),
              claims=Depends(current_claims)):
    """One ward over a window: hourly census, its percentiles (the peaks a
    monthly mean hides), length of stay and when patients arrive. `policy` is
    what an encounter that never closed counts as; the report states it."""
    if policy not in (occ.EXCLUDE, occ.CENSOR, occ.CARRY):
        raise HTTPException(400, "policy must be exclude, censor or carry")
    start, end = _window(start, end)
    stays, unclosed = _stays(claims, end, policy)
    census = occ.ward_series(occ.census_series(stays, start, end), ward)
    out = {"ward": ward, "start": start.isoformat(), "end": end.isoformat(),
           "policy": policy,
           "unclosed": {"encounters": unclosed.total_encounters, "unclosed": unclosed.unclosed,
                        "share": round(unclosed.share, 3)},
           "census": occ.percentiles(census), "census_by_hour": census,
           "length_of_stay_hours": occ.summarise(occ.los_hours(stays, until=end, ward=ward)),
           "arrivals": occ.arrival_pattern(stays, ward=ward)}
    if beds:
        out["occupancy"] = occ.percentiles(occ.occupancy_series(
            occ.census_series(stays, start, end), ward, beds) or [])
    return {"data": out}


@router.post("/whatif")
def whatif(body: dict = Body(...), claims=Depends(current_claims)):
    """Baseline (the ward as it is) against a scenario (more beds, more
    arrivals, shorter stays), trained on the same history and run with the
    same seed, so the difference is the lever and not the dice.

    body: ward, beds, train_start, train_end, horizon_start, horizon_end,
          scenario: {beds?, arrival_factor?, los_factor?}, runs?, seed?"""
    try:
        ward, beds = body["ward"], int(body["beds"])
        train = _window(body["train_start"], body["train_end"])
        horizon = _window(body["horizon_start"], body["horizon_end"])
    except KeyError as e:
        raise HTTPException(400, f"{e.args[0]} is required")
    if (horizon[1] - horizon[0]) > dt.timedelta(days=90):
        raise HTTPException(400, "a horizon of at most 90 days")
    with db.connection() as conn:
        events = events_from_engine(conn, claims.db_role, claims.username)
    result = compare(events, ward=ward, beds=beds, scenario=body.get("scenario") or {},
                     train=train, horizon=horizon,
                     runs=min(int(body.get("runs", 200)), 1000), seed=int(body.get("seed", 7)))
    if "error" in result["baseline"]:
        raise HTTPException(422, result["baseline"]["error"])
    return {"data": result}


def compare(events, *, ward, beds, scenario, train, horizon, runs=200, seed=7):
    """Baseline against scenario, as the route and the ward_whatif function
    both give it."""
    # CARRY, not CENSOR: censoring closes every open stay at the window's end,
    # which here is the moment the forecast starts, so the patients in the
    # ward NOW would vanish and every run would begin from an empty ward.
    # Left open, simulate() samples how much longer each of them stays.
    stays, _ = occ.stays_from_events(events, policy=occ.CARRY, window_end=horizon[0])
    common = dict(ward=ward, train_start=train[0], train_end=train[1],
                  horizon_start=horizon[0], horizon_end=horizon[1], runs=runs, seed=seed)
    base = occ.simulate(stays, beds=beds, **common)
    alt = occ.simulate(stays, beds=int(scenario.get("beds", beds)),
                       arrival_factor=float(scenario.get("arrival_factor", 1.0)),
                       los_factor=float(scenario.get("los_factor", 1.0)), **common)
    return {"baseline": base, "scenario": alt}


@router.post("/theatre-plan")
def theatre_plan_route(body: dict = Body(...), claims=Depends(current_claims)):
    """Propose which waiting cases go into which sessions. Books nothing:
    accepted cases are booked through book_case, the governed action.

    body: turnover_minutes, sessions [{id, theatre_code, starts_at, ends_at,
          surgeon?}], cases [{id, minutes, urgency, waited_days, surgeon?}]"""
    try:
        sessions = [theatre_plan.Session(s["id"], s["theatre_code"],
                                         _naive_utc(s["starts_at"]), _naive_utc(s["ends_at"]),
                                         s.get("surgeon")) for s in body["sessions"]]
        cases = [theatre_plan.WaitingCase(c["id"], int(c["minutes"]), int(c["urgency"]),
                                          int(c.get("waited_days", 0)), c.get("surgeon"))
                 for c in body["cases"]]
        turnover = int(body["turnover_minutes"])
    except (KeyError, TypeError, ValueError) as e:
        raise HTTPException(400, f"invalid plan request: {e}")
    if len(cases) > 500 or len(sessions) > 200:
        raise HTTPException(400, "at most 500 cases and 200 sessions per plan")
    return {"data": theatre_plan.plan(sessions, cases, turnover_minutes=turnover)}
