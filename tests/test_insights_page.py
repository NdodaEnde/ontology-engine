"""The Patient insights page: served like the console (it holds no data),
listed under Tools, and every card it draws comes from a declared function."""

import re
import pathlib

from fastapi.testclient import TestClient

import packs.healthcare.api  # noqa: F401  registers /insights
from ontology_engine.runtime import pack_api
from ontology_engine.runtime.app import app

pack_api.include_pack_routers(app)
client = TestClient(app)
PAGE = (pathlib.Path(__file__).parents[1] / "packs" / "healthcare" / "insights_page.html").read_text()


def test_the_page_is_served_without_data_and_listed_under_tools(bearer):
    r = client.get("/insights/")
    assert r.status_code == 200 and "Patient insights" in r.text
    pages = client.get("/console/pages", headers=bearer("alice")).json()["data"]
    assert {"path": "/insights/", "title": "Patient insights"}.items() <= next(
        p for p in pages if p["path"] == "/insights/").items()


def test_every_card_calls_a_declared_function():
    from packs.healthcare import object_functions
    called = set(re.findall(r"fn\('([a-z_]+)'", PAGE))
    assert called == {"patient_cvd_risk", "patient_imaging", "case_findings", "flag_agreement"}
    declared = set(re.findall(r'"([a-z_]+)", function_ref=', pathlib.Path(object_functions.__file__).read_text()))
    assert called <= declared


def test_the_page_never_writes_html_from_data():
    script = re.search(r"<script>(.*)</script>", PAGE, re.S).group(1)
    assert "innerHTML" not in script and "insertAdjacentHTML" not in script
