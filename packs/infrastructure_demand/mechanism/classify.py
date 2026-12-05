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
        m = re.search(r"(?:Ø|ø|dia(?:meter)?\.?\s*)\s*(\d{2,4})\s*mm", t, re.I) or re.search(
            r"(\d{2,4})\s*mm\s*(?:nominal\s*)?(?:Ø|ø|dia|diameter|od|id|nb|bore)\b", t, re.I
        ) or re.search(r"(\d{2,4})\s*mm", t, re.I)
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


def classify(line: LineItem, tax: Taxonomy) -> ClassifiedItem:
    text = line.description
    nu = normalise_unit(line.unit_raw)
    qty = line.quantity * nu.factor if line.quantity is not None else None
    flags: list[str] = []

    # BOQ descriptions lead with the work ("Concrete 25 MPa in tank stand
    # foundations"), so the earliest match wins; priority breaks ties.
    scored: list[tuple[tuple[bool, int, int], Category]] = []
    for c in tax.categories:
        pos = _match_pos(c, text)
        if pos is not None:
            scored.append(((c.priority >= OVERRIDE_PRIORITY, -pos, c.priority), c))
    method = "description"
    confidence = 0.9
    if not scored and line.section:
        scored = [((False, 0, c.priority), c) for c in tax.categories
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
