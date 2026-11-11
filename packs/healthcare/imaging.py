"""A patient's imaging, as the engine holds it: each study, the chest X-ray
AI's second read, and doctors' readings of the same film, side by side.

The AI RANKS; it does not flag. Its own evaluation on 25,596 held-out NIH
films (diagnosis-service docs/ALERT_ANALYSIS_RESULTS.md) found that no
cut-off works as an alert: the "moderate" level fires on 95% of normal films,
"high" on 53%, and the best per-film score tells normal from abnormal with an
AUC of only about 0.70. What it does do is put a true finding among its top
five on 93% of abnormal films. So nothing here says "the AI found X" or
"the AI missed X":

  * `ai.findings` is all 14 findings with chance and, where the model's
    usual rate is on record, how many times the usual rate that is. The order
    is SurgiScan's imaging screen's: furthest above the usual rate first.
  * A doctor's reading is the diagnosis: the overall call and each finding
    present or uncertain.
  * `comparison` asks the one question the evidence supports: where did the
    AI rank what the doctor found? And it names what the doctor found that
    the AI never looks for (TB, silicosis, fractures, misplaced lines), which
    is not a miss but a limit of the model.

Reports pair by analysis_ref (one AI analysis and its readings), and group
under their study when there is one; an image read from an outside practice
has no study and is listed under `without_study`.
"""

from psycopg.rows import dict_row

AI, READING = "chest-xray-ai", "chest-xray-reading"
TOP = 5        # the list length the ranking was evaluated at


def _observations(cur, report):
    return cur.execute(
        "SELECT source_ref, code, value_numeric, value_code, reference_high FROM observation "
        "WHERE source_ref LIKE %s",
        (report["source_ref"].replace("%", r"\%").replace("_", r"\_") + "-%",)).fetchall()


def _ai_findings(cur, report):
    out = []
    for r in _observations(cur, report):
        if r["value_numeric"] is None:
            continue
        p = float(r["value_numeric"])
        usual = float(r["reference_high"]) if r["reference_high"] else None
        out.append({"finding": r["code"], "probability": p, "usual_rate": usual,
                    "times_usual": round(p / usual, 1) if usual else None})
    out.sort(key=lambda f: (-(f["times_usual"] if f["times_usual"] is not None else -1), -f["probability"]))
    for rank, f in enumerate(out, 1):
        f["rank"] = rank
    return out


def _reading_findings(cur, report):
    return [{"finding": r["code"], "status": r["value_code"]}
            for r in sorted(_observations(cur, report), key=lambda r: r["code"] or "")]


def _report(cur, r):
    out = {"report_id": str(r["id"]), "at": r["effective_at"].isoformat() if r["effective_at"] else None,
           "outcome": r["outcome"], "conclusion": r["conclusion"]}
    if r["code"] == AI:
        out["model_version"] = r["method_version"]
        out["findings"] = _ai_findings(cur, r) if r["outcome"] == "scored" else []
    else:
        out["findings"] = _reading_findings(cur, r)
    return out


def _read(cur, reports):
    """One image: its AI read, its readings, and where the AI ranked what the doctor found."""
    ai = [_report(cur, r) for r in reports if r["code"] == AI]
    readings = [_report(cur, r) for r in reports if r["code"] == READING]
    image = {"ai": ai[0] if ai else None, "readings": readings}
    scored = image["ai"] and image["ai"]["outcome"] == "scored"
    if scored and readings:
        by_finding = {f["finding"]: f for f in image["ai"]["findings"]}
        latest = max(readings, key=lambda x: x["at"] or "")
        present = [f for f in latest["findings"] if f["status"] == "present"]
        ranked = sorted(({"finding": f["finding"], **{k: by_finding[f["finding"]][k]
                                                     for k in ("rank", "probability", "times_usual")}}
                         for f in present if f["finding"] in by_finding), key=lambda f: f["rank"])
        image["comparison"] = {
            "reading": latest["report_id"], "doctor_call": latest["outcome"],
            "doctor_found": ranked, "of": len(image["ai"]["findings"]),
            "in_ai_top": {"n": TOP, "any": any(f["rank"] <= TOP for f in ranked)} if ranked else None,
            "not_looked_for_by_ai": sorted(f["finding"] for f in present if f["finding"] not in by_finding)}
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
        "note": ("The AI ranks 14 findings; it flags nothing and cannot rule out disease. "
                 "The doctor's reading is the diagnosis."),
    }
