"""Patient insights: one screen over the healthcare pack's patient functions.

The heart-attack-and-stroke risk (patient_cvd_risk), imaging with the AI and
the doctor side by side (patient_imaging), what the case-finding rules find
now (case_findings), and the practice-wide shadow comparison of flags
(flag_agreement). The page calls the same /functions endpoints a client or
the LLM bridge does, with the console's session, so the same role, row scope
and masking apply: a caller without PII clearance sees the comparison counts
and a clear refusal for each personal card, nothing more.
"""

import pathlib

from fastapi import APIRouter
from fastapi.responses import FileResponse

from ontology_engine.runtime.pack_api import register_page, register_router

router = APIRouter(prefix="/insights", tags=["patient insights"])
register_router(router)
register_page("/insights/", "Patient insights",
              "Heart risk with what-if, imaging AI and doctor, case findings, flag agreement")

PAGE = pathlib.Path(__file__).parent / "insights_page.html"


@router.get("/", include_in_schema=False)
def page():
    """Unauthenticated like the console: the page holds no data and uses the
    console's session for every call it makes."""
    return FileResponse(PAGE, media_type="text/html")
