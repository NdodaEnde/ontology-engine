"""Time-phase project demand into South African municipal financial years.

Municipal FY runs 1 July - 30 June; Q1 = Jul-Sep. A quantity is spread over
the months of the project, limited to the category's activity window
(earthworks early, finishes late), using an S-curve or linear profile.
"""

from __future__ import annotations

import math
from datetime import date
from functools import lru_cache


def fy_label(d: date) -> str:
    start = d.year if d.month >= 7 else d.year - 1
    return f"{start}/{(start + 1) % 100:02d}"


def fy_quarter(d: date) -> int:
    return ((d.month - 7) % 12) // 3 + 1


def _months(start: date, end: date) -> list[date]:
    if end < start:
        raise ValueError(f"project end {end} is before start {start}")
    out, y, m = [], start.year, start.month
    while (y, m) <= (end.year, end.month):
        out.append(date(y, m, 1))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def _cdf(t: float, curve: str) -> float:
    if curve == "linear":
        return t
    return t * t * (3 - 2 * t)  # smoothstep S-curve


@lru_cache(maxsize=4096)
def quarter_shares(start: date, end: date, window: tuple[float, float] = (0.0, 1.0), curve: str = "s") -> tuple[tuple[str, int, float], ...]:
    """Return ((fy, quarter, share), ...) with shares summing to 1."""
    months = _months(start, end)
    n = len(months)
    a, b = window
    i0 = min(int(math.floor(a * n)), n - 1)
    i1 = max(int(math.ceil(b * n)), i0 + 1)
    active = months[i0:i1]
    k = len(active)
    buckets: dict[tuple[str, int], float] = {}
    for j, m in enumerate(active):
        share = _cdf((j + 1) / k, curve) - _cdf(j / k, curve)
        key = (fy_label(m), fy_quarter(m))
        buckets[key] = buckets.get(key, 0.0) + share
    return tuple((fy, q, s) for (fy, q), s in sorted(buckets.items()) if s > 0)
