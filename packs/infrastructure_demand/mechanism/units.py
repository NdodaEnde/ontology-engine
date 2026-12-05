"""Unit-of-measure normalisation for South African BOQs.

BOQs written by different engineers spell the same unit many ways
(m3, m³, cu.m, cum). Everything is mapped to a small canonical set, with a
multiplication factor to convert the quantity (e.g. km -> m is x1000).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# canonical unit -> (dimension, aliases)
_CANONICAL: dict[str, tuple[str, list[str]]] = {
    "m": ("length", ["m", "lm", "m.", "metre", "meter", "metres", "meters", "lin m", "linear m", "running m", "rm"]),
    "m2": ("area", ["m2", "m²", "sq m", "sqm", "sq.m", "square metre", "square metres"]),
    "m3": ("volume", ["m3", "m³", "cu m", "cum", "cu.m", "cubic metre", "cubic metres"]),
    "ha": ("area_land", ["ha", "hectare", "hectares"]),
    "t": ("mass", ["t", "ton", "tons", "tonne", "tonnes"]),
    "l": ("liquid", ["l", "litre", "litres", "liter", "liters", "lt"]),
    "no": ("count", ["no", "no.", "nr", "nr.", "number", "each", "ea", "ea.", "unit", "units", "pcs", "pc", "set", "sets"]),
    "sum": ("lump", ["sum", "lump sum", "ls", "l/s", "item", "prov sum", "prov. sum", "provisional sum", "pc sum", "p.c. sum", "ps"]),
    "%": ("percent", ["%", "percent", "perc"]),
    "month": ("time", ["month", "months", "mth", "mths", "m/month", "per month"]),
    "week": ("time", ["week", "weeks", "wk", "wks"]),
    "day": ("time", ["day", "days", "d"]),
    "hour": ("time", ["hour", "hours", "hr", "hrs", "h"]),
    "km.l": ("haul", ["km.l", "m3.km", "m³.km", "m3-km", "cu m.km"]),
}

# aliases that convert into a canonical unit with a factor
_SCALED: dict[str, tuple[str, float]] = {
    "km": ("m", 1000.0),
    "kilometre": ("m", 1000.0),
    "kilometres": ("m", 1000.0),
    "kg": ("t", 0.001),
    "kl": ("l", 1000.0),
    "mm": ("m", 0.001),
}

_LOOKUP: dict[str, tuple[str, float]] = {}
for canon, (_dim, aliases) in _CANONICAL.items():
    for a in aliases:
        _LOOKUP[a] = (canon, 1.0)
for a, v in _SCALED.items():
    _LOOKUP[a] = v

DIMENSION = {canon: dim for canon, (dim, _a) in _CANONICAL.items()}


@dataclass(frozen=True)
class NormalisedUnit:
    unit: str | None  # canonical, or None if unrecognised
    factor: float
    raw: str | None

    @property
    def known(self) -> bool:
        return self.unit is not None


def _clean(raw: str) -> str:
    s = raw.strip().lower()
    s = s.replace("³", "3").replace("²", "2")
    s = re.sub(r"\s+", " ", s)
    return s.rstrip(":").strip()


def normalise_unit(raw: object) -> NormalisedUnit:
    if raw is None:
        return NormalisedUnit(None, 1.0, None)
    text = str(raw)
    if not text.strip():
        return NormalisedUnit(None, 1.0, text)
    s = _clean(text)
    hit = _LOOKUP.get(s) or _LOOKUP.get(s.replace(".", "")) or _LOOKUP.get(s.replace(" ", ""))
    if hit:
        return NormalisedUnit(hit[0], hit[1], text)
    return NormalisedUnit(None, 1.0, text)


def same_dimension(a: str | None, b: str | None) -> bool:
    if a is None or b is None:
        return False
    return DIMENSION.get(a, a) == DIMENSION.get(b, b)
