"""Outside laboratory results over HL7 v2 (ORU^R01) into the clinical layer.

Intelligence roadmap step 3: "an outside lab's results arrive with no
re-typing". A hospital's laboratory (Ampath, Lancet, PathCare, or its own)
sends one ORU per report: a PID for the patient, an OBR per order, and an OBX
per result. Each OBX becomes one `observation`, linked to the patient by file
number and carrying its own order.

The natural key is (order_number, result_seq): the lab's filler order number
(OBR-3) and the result's set id (OBX-1). A corrected report re-sends the same
pair, so it updates the result instead of adding a second one.

What each lab sends differently (local test codes, which field holds the
order number) is the deployment's to override with `field_overrides`; the
pack holds the HL7 standard's positions.
"""

import json

from psycopg.rows import dict_row

from .pack import ADT_PATIENT_FIELDS, upsert_hl7_source

LAB_RESULT_FIELDS = {
    "OBR-3.1":      "order_number",
    "OBX-1":        "result_seq",
    "OBX-3.1":      "code",
    "OBX-3.2":      "display",
    "OBX-3.3":      "code_system",        # LN = LOINC, else the lab's own
    "OBX-5":        "value_text",
    "OBX-5.number": "value_numeric",      # only when OBX-2 is NM
    "OBX-6.1":      "unit",
    "OBX-7":        "reference_range",
    "OBX-8":        "interpretation",     # H / L / HH / LL / A / N
    "OBX-11":       "status",             # F final, P preliminary, C corrected
    "OBX-14":       "effective_at",
    "MSH-4.1":      "performer",
    "_category":    "category",
}

LAB_RESULT_LINKS = {
    "PID-3.1": {"link": "patient_observations", "match": "file_number"},
}

LAB_FEED_CONFIG = {
    "message_types": ["ORU"],
    "record_segment": "OBX",
    "context_segments": ["OBR"],
    "constants": {"_category": "laboratory"},
}


def install_lab_feed(conn, api_name, config=None, *, field_overrides=None):
    """Add outside-lab results to an HL7 source (creating it if needed).

    If the source already carries ADT (install_adt_source), the results ride
    the same link and the same `patients` feed. If not, `patients` is created
    here too, so a lab-only link still knows who each result belongs to.
    update_mode 'replace' for results: a corrected OBX is the whole result
    again, and an emptied field means the lab cleared it.
    """
    cur = conn.cursor(row_factory=dict_row)
    source_id = upsert_hl7_source(cur, api_name, config, "hl7v2",
                                  ["patients", "lab_results"],
                                  {"lab_results": LAB_FEED_CONFIG},
                                  "HL7 v2 hospital feed")
    fields = {**LAB_RESULT_FIELDS, **(field_overrides or {})}
    mappings = [("lab_results", "observation", ["order_number", "result_seq"],
                 fields, LAB_RESULT_LINKS, "replace")]
    has_patients = cur.execute(
        "SELECT 1 FROM source_mapping WHERE source_system_id = %s AND feed = 'patients'",
        (source_id,)).fetchone()
    if not has_patients:
        mappings.insert(0, ("patients", "patient", ["file_number"], ADT_PATIENT_FIELDS, {}, "merge"))

    for feed, object_type, natural_key, field_map, links, mode in mappings:
        ot = cur.execute("SELECT id FROM object_type WHERE api_name=%s",
                         (object_type,)).fetchone()["id"]
        cur.execute(
            """INSERT INTO source_mapping
                   (source_system_id, object_type_id, feed, natural_key, field_map,
                    link_map, update_mode, reject_keep, match_on)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
               ON CONFLICT (source_system_id, feed) DO UPDATE SET
                   natural_key = EXCLUDED.natural_key,
                   field_map   = EXCLUDED.field_map,
                   link_map    = EXCLUDED.link_map,
                   update_mode = EXCLUDED.update_mode,
                   reject_keep = EXCLUDED.reject_keep,
                   match_on    = EXCLUDED.match_on""",
            (source_id, ot, feed, json.dumps(natural_key), json.dumps(field_map),
             json.dumps(links), mode, json.dumps(["MSH-10"]),
             json.dumps(["sa_id"] if feed == "patients" else [])))

    from ontology_engine.ingest import load_mapping, load_source
    source = load_source(conn, api_name)
    for feed in source.config["feed_order"]:
        load_mapping(conn, source, feed)
    return source_id
