"""Step 5, end to end: ADT through the pipeline into encounters and their
history, back out as ward stays, and the /twin routes on top."""

import pytest
from fastapi.testclient import TestClient

import packs.healthcare.api  # noqa: F401  registers /twin
from ontology_engine.generator import apply_plan, build_plan
from ontology_engine.ingest.push import push
from ontology_engine.runtime import pack_api
from ontology_engine.runtime.app import app
from packs.healthcare import occupancy as occ
from packs.healthcare import pack, twin
from packs.healthcare.adt_synthetic import generate

from .test_healthcare_adt import ADMIT, DISCHARGE, TRANSFER

pack_api.include_pack_routers(app)
client = TestClient(app)


@pytest.fixture
def hospital(gen):
    pack.load(gen)
    apply_plan(gen, build_plan(gen))
    gen.execute("TRUNCATE source_mapping, source_system CASCADE")
    for code in ("WARD3", "ICU"):
        gen.execute("INSERT INTO ward (ward_code) VALUES (%s)", (code,))
    pack.install_adt_source(gen, "his", {})
    for message in (ADMIT, TRANSFER, DISCHARGE):     # 11 Mar admit, 13 Mar transfer, 18 Mar out
        push(gen, "his", message)
    yield gen
    gen.execute("TRUNCATE source_mapping, source_system CASCADE")


def test_a_transfer_is_rebuilt_from_history_on_its_own_day(hospital):
    events = twin.events_from_engine(hospital, "app_read", "alice")
    stays, _ = occ.stays_from_events(events)
    by_ward = {s.ward: (s.entered_at, s.left_at) for s in stays}
    assert set(by_ward) == {"WARD3", "ICU"}                       # counted in both wards
    assert by_ward["WARD3"][1] == by_ward["ICU"][0]               # one bed at a time
    assert by_ward["ICU"][0].isoformat().startswith("2024-03-13")  # the message's day, not today


def test_the_occupancy_route_reports_the_ward(hospital, bearer):
    r = client.get("/twin/occupancy", params={"ward": "ICU", "start": "2024-03-12",
                                              "end": "2024-03-19", "beds": 8},
                   headers=bearer("alice"))
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["census"]["95"] == 1 and data["policy"] == "censor"
    assert data["occupancy"]["95"] == pytest.approx(100 / 8)        # percent


def test_whatif_compares_baseline_and_scenario(bearer, monkeypatch):
    events, _ = generate()
    stays = occ.stays_from_events(events)[0]
    monkeypatch.setattr(twin, "events_from_engine", lambda *a, **k: events)
    r = client.post("/twin/whatif", json={
        "ward": "MED1", "beds": 4, "train_start": "2025-01-06", "train_end": "2025-09-01",
        "horizon_start": "2025-09-01", "horizon_end": "2025-09-29", "runs": 60,
        "scenario": {"beds": 12}}, headers=bearer("alice"))
    assert r.status_code == 200, r.text
    d = r.json()["data"]
    assert d["scenario"]["refused_arrivals"]["50"] < d["baseline"]["refused_arrivals"]["50"]


def test_whatif_refuses_a_year_long_horizon(bearer):
    r = client.post("/twin/whatif", json={
        "ward": "MED1", "beds": 4, "train_start": "2025-01-06", "train_end": "2025-09-01",
        "horizon_start": "2025-09-01", "horizon_end": "2026-09-01"}, headers=bearer("alice"))
    assert r.status_code == 400


def test_the_theatre_plan_route_proposes_and_books_nothing(hospital, bearer):
    body = {"turnover_minutes": 20,
            "sessions": [{"id": "S1", "theatre_code": "T1", "starts_at": "2026-11-03T08:00",
                          "ends_at": "2026-11-03T12:00"}],
            "cases": [{"id": "A", "minutes": 120, "urgency": 1, "waited_days": 3},
                      {"id": "B", "minutes": 150, "urgency": 2, "waited_days": 90}]}
    r = client.post("/twin/theatre-plan", json=body, headers=bearer("alice"))
    assert r.status_code == 200, r.text
    plan = r.json()["data"]
    assert [c["case"] for c in plan["lists"][0]["cases"]] == ["A"]
    assert hospital.execute("SELECT count(*) AS n FROM theatre_case").fetchone()["n"] == 0


def test_a_plan_without_turnover_is_refused(bearer):
    r = client.post("/twin/theatre-plan", json={"sessions": [], "cases": []}, headers=bearer("alice"))
    assert r.status_code == 400


def test_the_twin_needs_a_signed_in_caller():
    assert client.get("/twin/occupancy", params={"ward": "ICU", "start": "2024-03-12",
                                                 "end": "2024-03-19"}).status_code == 401


# ── the page ─────────────────────────────────────────────────────────────────
def test_the_twin_page_loads_without_data(bearer):
    r = client.get("/twin/")
    assert r.status_code == 200 and "Operational twin" in r.text
    assert "innerHTML" not in r.text                 # data is only ever set as text


def test_the_console_lists_pack_pages_behind_sign_in(bearer):
    assert client.get("/console/pages").status_code == 401
    pages = client.get("/console/pages", headers=bearer("alice")).json()["data"]
    assert {"path": "/twin/", "title": "Operational twin",
            "description": "Ward what-if and theatre-list planning"} in pages


def test_whatif_returns_the_hourly_series_the_chart_draws(bearer, monkeypatch):
    events, _ = generate()
    stays = occ.stays_from_events(events)[0]
    monkeypatch.setattr(twin, "events_from_engine", lambda *a, **k: events)
    r = client.post("/twin/whatif", json={
        "ward": "MED1", "beds": 6, "train_start": "2025-01-06", "train_end": "2025-09-01",
        "horizon_start": "2025-09-01", "horizon_end": "2025-09-08", "runs": 20}, headers=bearer("alice"))
    series = r.json()["data"]["scenario"]["median_occupancy_by_hour"]
    assert len(series) == 7 * 24


def test_the_patients_in_the_ward_now_start_the_forecast(bearer, monkeypatch):
    """Regression: the stays were rebuilt with CENSOR, which closed every
    open stay at the forecast's start, so current patients vanished and the
    ward always began empty."""
    events, _ = generate()
    start = "2025-09-01"

    def run(extra):
        evs = events + extra
        monkeypatch.setattr(twin, "events_from_engine", lambda *a, **k: evs)
        r = client.post("/twin/whatif", json={
            "ward": "MED1", "beds": 20, "train_start": "2025-01-06", "train_end": start,
            "horizon_start": start, "horizon_end": "2025-09-03", "runs": 20}, headers=bearer("alice"))
        return r.json()["data"]["baseline"]["median_occupancy_by_hour"][0]

    from datetime import datetime
    still_here = [occ.AdtEvent("NOW-1", occ.ADMIT, datetime(2025, 8, 31, 9), datetime(2025, 8, 31, 9), "MED1")]
    assert run(still_here) - run([]) == pytest.approx(100 / 20)
