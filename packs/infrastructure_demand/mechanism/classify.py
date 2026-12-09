"""Rule-based classification of BOQ line items into the taxonomy.

Deterministic and auditable by design: every classification records which
method produced it and a confidence score. Items that can't be classified
confidently go to a review queue rather than being guessed. An LLM-assisted
classifier can later be added as a second pass over the review queue only.
"""

from __future__ import annotations

import re

from .models import ClassifiedItem, LineItem
from .taxonomy import Category, Taxonomy
from .units import normalise_unit

REVIEW_THRESHOLD = 0.6

# ---------------------------------------------------------------- attributes

_PIPE_MATERIALS = [
    (r"\bpvc[- ]?o\b|\bopvc\b", "oPVC"),
    (r"\bpvc[- ]?m\b|\bmpvc\b", "mPVC"),
    (r"\bpvc[- ]?u\b|\bupvc\b", "uPVC"),
    (r"\bhdpe\b|\bpe\s?100\b|\bpe\s?80\b|polyethylene", "HDPE"),
    (r"ductile", "Ductile iron"),
    (r"\bgrp\b|glass[- ]reinforced", "GRP"),
    (r"fibre[- ]cement|\bac\b", "Fibre cement"),
    (r"\bsteel\b", "Steel"),
    (r"concrete", "Concrete"),
    (r"\bpvc\b", "PVC"),
]

_VALVE_TYPES = [
    (r"air (release )?valve|\barv\b", "Air valve"),
    (r"scour", "Scour valve"),
    (r"pressure reduc|\bprv\b", "Pressure-reducing valve"),
    (r"non[- ]return|check valve", "Non-return valve"),
    (r"butterfly", "Butterfly valve"),
    (r"hydrant", "Fire hydrant"),
    (r"gate valve|sluice|resilient seal", "Gate valve"),
    (r"isolat", "Isolating valve"),
]


def extract_attributes(text: str, wanted: list[str]) -> dict[str, str | float]:
    out: dict[str, str | float] = {}
    t = text
    if "diameter_mm" in wanted:
        # "DN350" (nominal diameter) is the most explicit form, so try it first
        m = re.search(r"\bDN\s?(\d{2,4})\b", t) or re.search(r"(?:Ø|ø|dia(?:meter)?\.?\s*)\s*(\d{2,4})\s*mm", t, re.I) or re.search(
            r"(\d{2,4})\s*mm\s*(?:nominal\s*)?(?:Ø|ø|dia|diameter|od|id|nb|bore)\b", t, re.I
        ) or re.search(r"(\d{2,4})\s*mm", t, re.I) or re.search(r"\b(\d{2,4})\s*dia\b", t, re.I)
        if m:
            out["diameter_mm"] = int(m.group(1))
    if "pipe_material" in wanted:
        for pat, name in _PIPE_MATERIALS:
            if re.search(pat, t, re.I):
                out["pipe_material"] = name
                break
    if "pipe_class" in wanted:
        m = re.search(r"\bclass\s*(\d{1,3}(?:\.\d)?\s*d?)\b", t, re.I)
        if m:
            out["pipe_class"] = f"Class {m.group(1).replace(' ', '').upper()}"
        else:
            m = re.search(r"\bPN\s*(\d{1,2}(?:\.\d)?)\b", t, re.I)
            if m:
                out["pipe_class"] = f"PN{m.group(1)}"
    if "concrete_mpa" in wanted:
        m = re.search(r"(\d{2})\s*mpa", t, re.I)
        if m:
            out["concrete_mpa"] = int(m.group(1))
        elif re.search(r"blinding", t, re.I):
            out["concrete_mpa"] = 15
    if "wall_thickness" in wanted:
        if re.search(r"one[- ]and[- ]a[- ]half|1\s*½|340\s*mm|330\s*mm", t, re.I):
            out["wall_thickness"] = "one_and_half_brick"
        elif re.search(r"one[- ]brick|\b1[- ]brick|220\s*mm|230\s*mm|double", t, re.I):
            out["wall_thickness"] = "one_brick"
        elif re.search(r"half[- ]brick|½[- ]?brick|110\s*mm|115\s*mm|single", t, re.I):
            out["wall_thickness"] = "half_brick"
    if "valve_type" in wanted:
        for pat, name in _VALVE_TYPES:
            if re.search(pat, t, re.I):
                out["valve_type"] = name
                break
    return out


# ------------------------------------------------------------ classification


OVERRIDE_PRIORITY = 95  # provisional sums, contingencies: always win when matched
# Preliminary & General bills hold only P&G, provisional and daywork items,
# whatever their wording ("protect existing dwellings along the pipeline").
# Not a bare "general": trade bills have a GENERAL sub-heading of their own
# ("HIGH-LIFT PUMPING MAIN / GENERAL").
PG_SECTION = re.compile(r"prelim|\bP\s*&\s*G\b|1200\s*AB?\b", re.I)
PG_GROUPS = ("PG.", "PROV.", "DW.")
PROV_UNIT = re.compile(r"\b(prov|p\.?\s*c)\b\.?\s*sum|^p\.?s\.?$", re.I)


def _match_pos(cat: Category, text: str) -> int | None:
    """Position of the earliest pattern match, or None if the category doesn't apply."""
    hits = [m.start() for p in cat.patterns if (m := p.search(text))]
    if not hits:
        return None
    if cat.require and not all(p.search(text) for p in cat.require):
        return None
    if any(p.search(text) for p in cat.exclude):
        return None
    return min(hits)


BILL_HEADING = re.compile(r"^\s*(section|part|bill|schedule)\b", re.I)


def _trade_headings(section: str) -> list[str]:
    """The section's sub-headings ("FORMWORK", "CONCRETE (STRUCTURAL)"),
    without bill names ("SECTION 3: 3.5ML VILLAGE RESERVOIR"), which name a
    structure rather than the work."""
    return [p for p in section.split(" / ") if p and not BILL_HEADING.match(p)]


def classify(line: LineItem, tax: Taxonomy) -> ClassifiedItem:
    text = line.description
    # The unit column can carry the classification: "PC Sum" / "Prov Sum"
    # makes the line a provisional or prime-cost sum whatever it describes.
    if line.unit_raw and PROV_UNIT.search(line.unit_raw):
        text = f"{text} [{line.unit_raw}]"
    nu = normalise_unit(line.unit_raw)
    qty = line.quantity * nu.factor if line.quantity is not None else None
    flags: list[str] = []

    # BOQ descriptions lead with the work ("Concrete 25 MPa in tank stand
    # foundations"), so the earliest match wins; priority breaks ties. Before
    # position: a category that is measured in the line's unit. A sub-item
    # under "Extra-over for supplying, fixing and BEDDING of valves" counted
    # in No is a valve, not m3 of bedding.
    pg_section = bool(line.section and PG_SECTION.search(line.section))
    scored: list[tuple[tuple[bool, bool, int, int], Category]] = []
    for c in tax.categories:
        if pg_section and not c.code.startswith(PG_GROUPS):
            continue
        pos = _match_pos(c, text)
        if pos is not None:
            unit_ok = not c.units or not nu.known or nu.unit in c.units
            scored.append(((c.priority >= OVERRIDE_PRIORITY, unit_ok, -pos, c.priority), c))
    method = "description"
    confidence = 0.9
    # A "%" line is an adjustment on other items (mark-up, overheads, a
    # percentage allowance), and its quantity column holds the rand base it
    # applies to, never a physical quantity. Whatever its wording, it is not
    # demand for the thing it mentions.
    if nu.unit == "%":
        scored = [((True, True, 0, 0), tax.by_code("PROV.MARKUP"))]
        method = "percent_unit"
    if not scored and pg_section:
        scored = [((False, True, 0, 0), tax.by_code("PG.GENERAL"))]
        method, confidence = "section_default", 0.6
    if not scored and line.section:
        # "Outside wall" under a FORMWORK heading is formwork. Only the
        # sub-heading is used: a bill name ("3.5ML VILLAGE RESERVOIR") names the
        # structure, not the work, and would make every column base a tank.
        for part in _trade_headings(line.section):
            for c in tax.categories:
                pos = _match_pos(c, part)
                if pos is not None:
                    unit_ok = not c.units or not nu.known or nu.unit in c.units
                    scored.append(((False, unit_ok, -pos, c.priority), c))
            if scored:
                method, confidence = "section_context", 0.6
                break
    if not scored and line.section:
        scored = [((False, True, 0, c.priority), c) for c in tax.categories
                  if c.section_hint and any(p.search(line.section) for p in c.section_hint)]
        method, confidence = "section_hint", 0.5

    if not scored:
        return ClassifiedItem(
            line=line, category=None, category_name=None, work_type=None,
            unit=nu.unit, quantity=qty, confidence=0.0, method="unclassified",
            flags=["unclassified"] + ([] if nu.known else ["unknown_unit"]),
        )

    top = max(k for k, _ in scored)
    best = [c for k, c in scored if k == top]
    cat = best[0]

    # A trade sub-heading (FORMWORK, CONCRETE, STRUCTURAL STEELWORK) outranks
    # a description match whose unit does not fit: "Roof slab and chambers"
    # in m2 under FORMWORK is formwork, not a chamber.
    trade = _trade_headings(line.section)[-1:] if line.section else []
    if method == "description" and not top[1] and trade:
        heading = trade[0]
        alt = [((-pos, c.priority), c) for c in tax.categories
               if (pos := _match_pos(c, heading)) is not None
               and (not pg_section or c.code.startswith(PG_GROUPS))
               and (not c.units or nu.unit in c.units)]
        if alt:
            cat = max(alt, key=lambda t: t[0])[1]
            best = [cat]
            method, confidence = "section_trade", 0.75
    if len(best) > 1:
        flags.append("ambiguous:" + "|".join(c.code for c in best))
        confidence = min(confidence, 0.55)

    if not nu.known:
        flags.append("unknown_unit")
        confidence *= 0.8
    elif cat.units and nu.unit not in cat.units:
        flags.append(f"unit_mismatch:{nu.unit}")
        confidence *= 0.6

    return ClassifiedItem(
        line=line,
        category=cat.code,
        category_name=cat.name,
        work_type=cat.work_type,
        unit=nu.unit,
        quantity=qty,
        confidence=round(confidence, 3),
        method=method,
        attributes=extract_attributes(text, cat.attributes),
        flags=flags,
    )


def needs_review(ci: ClassifiedItem) -> bool:
    data_flags = {"amount_mismatch", "rate_only", "missing_unit"}
    return (
        ci.category is None
        or ci.confidence < REVIEW_THRESHOLD
        or any(f.startswith(("ambiguous", "unit_mismatch")) for f in ci.flags)
        or bool(data_flags & set(ci.line.flags))
    )
