"""Discharge-limit evaluation: is a lab result within the limit for its
determinand under a given regime?

⚠️ DRAFT — NEEDS ENGINEERING/REGULATORY SIGN-OFF. The bundled
`data/discharge_limits_sample.csv` transcribes the wastewater General and
Special limits from the National Water Act General Authorisations
(GN 665 of 2013) — public government data, but transcribed by hand and NOT yet
checked by a process engineer. A works discharging under a Water Use Licence has
its OWN limit set, which supersedes the General Authorisation: production loads
that licence's limits as an additional regime (e.g. "wul") via
`LimitsTable.from_csv`. Do not present these verdicts as authoritative until a
works' actual licence limits are loaded and signed off.

The evaluator answers two DIFFERENT questions, and keeps them apart:
  * errors    — the result could not be evaluated (unknown determinand for the
                regime, wrong unit). The caller should refuse the write.
  * exceedance — the result WAS evaluated and is out of limits. That is a real
                measurement of real water: it must be recorded and flagged,
                never refused.
"""

import csv
import pathlib
from dataclasses import dataclass, field
from typing import Optional

DEFAULT_CSV = pathlib.Path(__file__).resolve().parents[1] / "data" / "discharge_limits_sample.csv"


@dataclass
class LimitEntry:
    determinand_code: str
    regime: str                     # "general_limit" | "special_limit" | "wul" | ...
    min_value: Optional[float]     # lower bound (pH, conductivity ranges)
    max_value: Optional[float]
    unit: str


@dataclass
class LimitResult:
    ok: bool                        # evaluated AND within limits
    errors: list = field(default_factory=list)
    exceedance: Optional[bool] = None   # None = could not evaluate
    entry: Optional[LimitEntry] = None


def _as_float(v):
    v = (v or "").strip()
    return float(v) if v else None


def _norm_unit(u):
    return (u or "").strip().lower()


class LimitsTable:
    def __init__(self, entries):
        self.by_key = {(e.determinand_code, e.regime): e for e in entries}

    @classmethod
    def from_csv(cls, path=DEFAULT_CSV):
        entries = []
        with open(path, newline="") as f:
            for r in csv.DictReader(f):
                entries.append(LimitEntry(
                    determinand_code=r["determinand_code"].strip().upper(),
                    regime=r["regime"].strip(),
                    min_value=_as_float(r.get("min_value")),
                    max_value=_as_float(r.get("max_value")),
                    unit=r["unit"].strip(),
                ))
        return cls(entries)

    def get(self, determinand_code, regime):
        return self.by_key.get(((determinand_code or "").strip().upper(), regime))


_default = None


def default_limits() -> LimitsTable:
    global _default
    if _default is None:
        _default = LimitsTable.from_csv()
    return _default


def validate_result(determinand_code, value, *, regime="general_limit",
                    unit=None, limits=None) -> LimitResult:
    """Evaluate one lab result against the limit for its determinand.

    `unit`, when supplied, must match the limit's unit — a COD reported in the
    wrong unit compared numerically against mg/L would be a silently wrong
    compliance verdict, which is worse than no verdict."""
    limits = limits or default_limits()

    entry = limits.get(determinand_code, regime)
    if entry is None:
        return LimitResult(False, [
            f"no {regime!r} limit for determinand {determinand_code!r}"])

    if unit and _norm_unit(unit) != _norm_unit(entry.unit):
        return LimitResult(False, [
            f"{entry.determinand_code} limit is in {entry.unit!r}, result reported in {unit!r}"])

    try:
        v = float(value)
    except (TypeError, ValueError):
        return LimitResult(False, [f"value {value!r} is not numeric"])

    exceedance = ((entry.min_value is not None and v < entry.min_value) or
                  (entry.max_value is not None and v > entry.max_value))
    return LimitResult(not exceedance, [], exceedance, entry)
