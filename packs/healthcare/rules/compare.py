"""Shadow mode's question: do the engine's case-finding flags agree with
SurgiScan's?

The rules are the same code (case_finding.py is vendored), but they run on
different copies of the data, at different times, through different loaders.
Before the engine's flags are shown to anyone, every difference must be
explained. This compares, per rule and patient:

  * the engine: an open clinical_flag (the rule fires now on the engine's data);
  * SurgiScan: a source_flag (its rule fired and has not resolved; active =
    awaiting a decision, inactive = a clinician confirmed or dismissed it).

A patient both raised is agreement. "Engine only" and "SurgiScan only" are
the cases to explain: usually data one side has and the other lacks (a
hospital lab result only the engine sees) or timing (one side evaluated
since the last change, the other not yet). Patients appear by id only, and
only for a PII-cleared caller.
"""

from collections import defaultdict

from psycopg.rows import dict_row


def compare(conn, *, with_patients=False):
    cur = conn.cursor(row_factory=dict_row)
    engine = {(r["patient_id"], r["rule_id"]) for r in cur.execute(
        "SELECT patient_id, rule_id FROM clinical_flag WHERE status = 'open'").fetchall()}
    source = {(r["patient_id"], r["rule_id"]): r["status"] for r in cur.execute(
        "SELECT patient_id, rule_id, status FROM source_flag WHERE rule_id IS NOT NULL").fetchall()}

    rules = defaultdict(lambda: {"both": [], "engine_only": [], "surgiscan_only": [], "decided_in_surgiscan": 0})
    for key in engine | set(source):
        patient, rule = key
        side = ("both" if key in engine and key in source else
                "engine_only" if key in engine else "surgiscan_only")
        rules[rule][side].append(str(patient))
        if source.get(key) == "inactive":
            rules[rule]["decided_in_surgiscan"] += 1

    out = {}
    for rule, sides in sorted(rules.items()):
        row = {k: (len(v) if isinstance(v, list) else v) for k, v in sides.items()}
        total = row["both"] + row["engine_only"] + row["surgiscan_only"]
        row["agreement"] = round(row["both"] / total, 3) if total else None
        if with_patients:
            row["patients"] = {k: sorted(v) for k, v in sides.items() if isinstance(v, list) and k != "both" and v}
        out[rule] = row
    return out
