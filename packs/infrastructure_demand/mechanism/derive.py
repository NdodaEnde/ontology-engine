"""Derive resource demand and spend from classified line items.

Two outputs per line:
  * resource demand: physical quantities (bags of cement, m of 110mm uPVC
    pipe, bricklayer person-days) using coefficients from the taxonomy;
  * spend: the line's Rand value split into materials / labour / plant /
    services (and provisional / contingency, kept separate).

Confidence of a derived quantity = classification confidence x basis factor:
direct quantities are trusted more than coefficient-derived ones, and
coefficients applied without the attribute they depend on (e.g. concrete
with no MPa stated) are trusted least.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from .models import ClassifiedItem, ResourceDemand
from .taxonomy import ResourceSpec, Taxonomy

BASIS_FACTOR = {"direct": 1.0, "coefficient": 0.8, "coefficient_default": 0.6, "norm": 0.5}


@dataclass
class SpendRecord:
    project_id: str
    line_ref: str
    category: str
    category_name: str
    group: str
    spend_type: str  # materials | labour | plant | services | provisional | contingency | unclassified
    value: float
    confidence: float


def _name(spec: ResourceSpec, attrs: dict[str, Any]) -> str:
    """Build a resource name; segments whose {attribute} is missing are dropped,
    and a dropped leading segment is replaced by the spec's fallback."""
    parts: list[str] = []
    for i, seg in enumerate(spec.name):
        keys = re.findall(r"\{(\w+)\}", seg)
        if all(k in attrs for k in keys):
            parts.append(seg.format(**attrs))
        elif i == 0 and spec.fallback:
            parts.append(spec.fallback)
    name = " ".join(parts).strip() or spec.fallback or "Unspecified"
    # capitalise "pipe Ø110mm" but leave mixed-case tokens like "uPVC" alone
    if name[:1].islower() and not name[1:2].isupper():
        name = name[0].upper() + name[1:]
    return name


def _coefficient(spec: ResourceSpec, attrs: dict[str, Any]) -> tuple[float, str]:
    pu = spec.per_unit
    if isinstance(pu, (int, float)):
        if spec.type == "skill":
            return float(pu), "norm"
        return float(pu), "direct" if float(pu) == 1.0 else "coefficient"
    key = pu["by"]
    table = pu["table"]
    val = attrs.get(key)
    if val is not None and val in table:
        return float(table[val]), "norm" if spec.type == "skill" else "coefficient"
    if val is not None and isinstance(val, (int, float)):
        # nearest tabulated value (e.g. 32MPa -> 30MPa)
        nearest = min((k for k in table if isinstance(k, (int, float))), key=lambda k: abs(k - val), default=None)
        if nearest is not None:
            return float(table[nearest]), "norm" if spec.type == "skill" else "coefficient"
    return float(pu["default"]), "norm" if spec.type == "skill" else "coefficient_default"


def derive(ci: ClassifiedItem, tax: Taxonomy) -> tuple[list[ResourceDemand], list[SpendRecord]]:
    line = ci.line
    value = line.amount
    spend: list[SpendRecord] = []
    demand: list[ResourceDemand] = []

    if ci.category is None:
        if value:
            spend.append(SpendRecord(line.project_id, line.ref, "UNCLASSIFIED", "Unclassified", "Unclassified",
                                     "unclassified", value, 0.0))
        return demand, spend

    cat = tax.by_code(ci.category)
    if value:
        for stype, share in cat.value_split.items():
            spend.append(SpendRecord(line.project_id, line.ref, cat.code, cat.name, cat.group, stype,
                                     round(value * share, 2), ci.confidence))

    for spec in cat.resources:
        if spec.only_units is not None and ci.unit not in spec.only_units:
            continue
        unit = ci.unit if spec.unit == "{line_unit}" else spec.unit
        if unit is None:
            continue
        coef, basis = _coefficient(spec, ci.attributes)
        qty = ci.quantity
        if qty is None and not spec.carry_value:
            continue
        demand.append(
            ResourceDemand(
                project_id=line.project_id,
                line_ref=line.ref,
                category=cat.code,
                resource_type=spec.type,
                resource=_name(spec, ci.attributes),
                unit=unit,
                quantity=round((qty or 0.0) * coef, 4),
                value=value if spec.carry_value else None,
                confidence=round(ci.confidence * BASIS_FACTOR[basis], 3),
                basis=basis if coef == 1.0 and basis == "direct" else f"{basis} x{coef:g}",
            )
        )
    return demand, spend
