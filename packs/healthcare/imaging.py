"""A patient's imaging, as the engine holds it: each study, the chest X-ray
AI's second read, and doctors' readings of the same film, side by side.

What is shown, and why:
  * The AI's flagged findings are those at moderate or high level, the levels
    the Diagnosis service sets per finding from its calibration. They are a
    second-read aid, never a diagnosis.
  * A doctor's reading is the clinical answer: the overall call (normal,
    abnormal, non-diagnostic) and each finding present or uncertain.
  * Where both exist for one image, `comparison` lists findings both name,
    the AI alone, and the doctor alone. It compares; it does not judge.

Reports pair by analysis_ref (one AI analysis and its readings), and group
under their study when there is one; an image read from an outside practice
has no study and is listed under `without_study`.
"""

from psycopg.rows import dict_row

AI, READING = "chest-xray-ai", "chest-xray-reading"
FLAGGED = ("moderate", "high")


def _findings(cur, report):
    rows = cur.execute(
        "SELECT code, value_numeric, value_code, interpretation FROM observation "
        "WHERE source_ref LIKE %s ORDER BY value_numeric DESC NULLS LAST, code",
        (report["source_ref"].replace("%", r"\%").replace("_", r"\_") + "-%",)).fetchall()
    if report["code"] == AI:
        return [{"finding": r["code"], "probability": float(r["value_numeric"]),
                 "level": r["interpretation"]} for r in rows if r["value_numeric"] is not None]
    return [{"finding": r["code"], "status": r["value_code"]} for r in rows]


def _report(cur, r):
    out = {"report_id": str(r["id"]), "at": r["effective_at"].isoformat() if r["effective_at"] else None,
           "outcome": r["outcome"], "conclusion": r["conclusion"], "findings": _findings(cur, r)}
    if r["code"] == AI:
        out["model_version"] = r["method_version"]
    return out


def _read(cur, reports):
    """One image: its AI read, its readings, and how they compare."""
    ai = [_report(cur, r) for r in reports if r["code"] == AI]
    readings = [_report(cur, r) for r in reports if r["code"] == READING]
    image = {"ai": ai[0] if ai else None, "readings": readings}
    scored = image["ai"] and image["ai"]["outcome"] == "scored"
    if scored and readings:
        flagged = {f["finding"] for f in image["ai"]["findings"] if f["level"] in FLAGGED}
        latest = max(readings, key=lambda x: x["at"] or "")
        present = {f["finding"] for f in latest["findings"] if f["status"] == "present"}
        image["comparison"] = {"reading": latest["report_id"], "both": sorted(flagged & present),
                               "ai_only": sorted(flagged - present),
                               "doctor_only": sorted(present - flagged),
                               "doctor_call": latest["outcome"]}
    return image


def patient_imaging(conn, patient_id):
    cur = conn.cursor(row_factory=dict_row)
    studies = cur.execute(
        "SELECT * FROM imaging_study WHERE patient_id::text = %s ORDER BY started_at DESC NULLS LAST",
        (str(patient_id),)).fetchall()
    reports = cur.execute(
        "SELECT * FROM diagnostic_report WHERE patient_id::text = %s AND code IN (%s, %s) "
        "ORDER BY effective_at", (str(patient_id), AI, READING)).fetchall()
    by_image = {}
    for r in reports:
        by_image.setdefault(r["analysis_ref"] or r["source_ref"], []).append(r)

    def study_of(rs):
        sid = next((r["imaging_study_id"] for r in rs if r["imaging_study_id"]), None)
        return str(sid) if sid else None

    def images(study_id):
        return [_read(cur, rs) for rs in by_image.values() if study_of(rs) == study_id]

    return {
        "studies": [{"study_id": str(s["id"]), "accession_number": s["accession_number"],
                     "study_uid": s["study_uid"], "modality": s["modality"],
                     "description": s["description"], "status": s["status"],
                     "started_at": s["started_at"].isoformat() if s["started_at"] else None,
                     "image_count": s["image_count"], "images": images(str(s["id"]))}
                    for s in studies],
        "without_study": images(None),
        "note": "AI findings are a second-read aid at moderate or high level; the doctor's reading is the diagnosis",
    }
