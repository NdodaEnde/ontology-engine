"""The intelligence demo's stage builds from nothing and holds what the demo
guide shows: a ward history ending today, Thandi's risk with a what-if and a
year of earlier points, and her chest X-ray ranked, not flagged. Run as the
presenter runs it, in a database of its own."""

import datetime as dt
import os
import pathlib
import subprocess
import sys
import urllib.parse

import psycopg
import pytest
from psycopg.rows import dict_row

from packs.healthcare import imaging, patient_risk

from .conftest import DB_URL

ROOT = pathlib.Path(__file__).parents[1]
DEMO_DB = "oe_test_intelligence_demo"


@pytest.fixture(scope="module")
def stage():
    env = {**os.environ, "DATABASE_URL": DB_URL, "OE_DEMO_DB": DEMO_DB}
    run = subprocess.run([sys.executable, str(ROOT / "scripts" / "intelligence_demo_seed.py")],
                         env=env, capture_output=True, text=True)
    assert run.returncode == 0, run.stderr[-2000:]
    url = urllib.parse.urlunsplit(urllib.parse.urlsplit(DB_URL)._replace(path=f"/{DEMO_DB}"))
    conn = psycopg.connect(url, autocommit=True, row_factory=dict_row)
    yield conn, run.stdout
    conn.close()
    with psycopg.connect(DB_URL, autocommit=True) as admin:
        admin.execute(f'DROP DATABASE IF EXISTS "{DEMO_DB}" WITH (FORCE)')


def _thandi(conn):
    return str(conn.execute("SELECT id FROM patient WHERE source_ref IS NOT NULL").fetchone()["id"])


def test_the_wards_have_a_history_that_ends_today(stage):
    conn, _ = stage
    row = conn.execute(
        "SELECT count(*) AS n, max(admitted_at) AS latest, "
        "       count(*) FILTER (WHERE discharged_at IS NULL) AS in_beds FROM encounter").fetchone()
    assert row["n"] > 500 and row["in_beds"] > 0
    assert dt.datetime.now(dt.timezone.utc) - row["latest"] < dt.timedelta(days=2)
    # The patient list fits the one page the picker loads, so Thandi is found by typing.
    assert conn.execute("SELECT count(*) AS n FROM patient").fetchone()["n"] <= 200


def test_thandis_risk_has_a_what_if_and_a_past(stage):
    conn, _ = stage
    out = patient_risk.assess(conn, _thandi(conn), now=dt.datetime.now(dt.timezone.utc),
                              what_if={"smoker": False, "sbp": 130}, history=True)
    assert out["used"]["sbp"]["value"] == 153 and out["used"]["bmi"]["value"] == 33.4
    assert out["what_if"]["risk"]["percent"] < out["risk"]["percent"]
    assert len(out["history"]) >= 3


def test_her_xray_is_ranked_across_all_14_and_never_flagged(stage):
    conn, printed = stage
    [study] = imaging.patient_imaging(conn, _thandi(conn))["studies"]
    [image] = study["images"]
    assert len(image["ai"]["findings"]) == 14
    assert all(f["times_usual"] is not None and "level" not in f for f in image["ai"]["findings"])
    assert image["comparison"]["in_ai_top"] == {"n": 5, "any": True}
    assert image["comparison"]["not_looked_for_by_ai"] == ["tb_active"]
    assert "demo" in printed and "clinician" in printed
