"""Load and compile the infrastructure demand taxonomy."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


@dataclass
class ResourceSpec:
    type: str  # material | service | plant | skill | works
    name: list[str]  # name segments; segments with a missing {attr} are dropped
    unit: str  # canonical unit, or "{line_unit}" to inherit the line's unit
    per_unit: float | dict[str, Any]
    carry_value: bool = False
    only_units: list[str] | None = None
    fallback: str | None = None


@dataclass
class Category:
    code: str
    name: str
    group: str
    work_type: str
    priority: int
    patterns: list[re.Pattern[str]]
    require: list[re.Pattern[str]] = field(default_factory=list)
    exclude: list[re.Pattern[str]] = field(default_factory=list)
    section_hint: list[re.Pattern[str]] = field(default_factory=list)
    units: list[str] = field(default_factory=list)
    attributes: list[str] = field(default_factory=list)
    phase: tuple[float, float] = (0.0, 1.0)
    curve: str = "s"
    value_split: dict[str, float] = field(default_factory=dict)
    resources: list[ResourceSpec] = field(default_factory=list)
    sans: str | None = None


DEFAULT_PATH = Path(__file__).resolve().parents[1] / "data" / "taxonomy.yaml"


@dataclass
class Taxonomy:
    categories: list[Category]
    source: str
    version: str

    def by_code(self, code: str) -> Category:
        for c in self.categories:
            if c.code == code:
                return c
        raise KeyError(code)


def _unit(u: object) -> str:
    """YAML 1.1 reads a bare `no` (number) as False; undo that."""
    if u is False:
        return "no"
    return str(u)


def _compile(patterns: list[str] | None) -> list[re.Pattern[str]]:
    return [re.compile(p, re.I) for p in (patterns or [])]


def load_taxonomy(path: str | Path | None = None) -> Taxonomy:
    path = Path(path) if path is not None else DEFAULT_PATH
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    source = path.name
    if "version" not in raw:
        # Every classification records the taxonomy version it used, so a
        # register can be reproduced; an unversioned taxonomy cannot be cited.
        raise ValueError(f"{source}: taxonomy has no top-level `version`")
    defaults = raw.get("defaults", {})
    cats: list[Category] = []
    seen: set[str] = set()
    for c in raw["categories"]:
        if c["code"] in seen:
            raise ValueError(f"duplicate taxonomy code {c['code']}")
        seen.add(c["code"])
        split = c.get("value_split", defaults.get("value_split", {}))
        if split and abs(sum(split.values()) - 1.0) > 1e-6:
            raise ValueError(f"{c['code']}: value_split must sum to 1.0")
        cats.append(
            Category(
                code=c["code"],
                name=c["name"],
                group=c.get("group", ""),
                work_type=c.get("work_type", "composite"),
                priority=int(c.get("priority", 50)),
                patterns=_compile(c.get("patterns")),
                require=_compile(c.get("require")),
                exclude=_compile(c.get("exclude")),
                section_hint=_compile(c.get("section_hint")),
                units=[_unit(u) for u in c.get("units", [])],
                attributes=c.get("attributes", []),
                phase=tuple(c.get("phase", defaults.get("phase", [0.0, 1.0]))),  # type: ignore[arg-type]
                curve=c.get("curve", defaults.get("curve", "s")),
                value_split=split,
                resources=[
                    ResourceSpec(
                        type=r["type"],
                        name=r["name"] if isinstance(r["name"], list) else [r["name"]],
                        unit=_unit(r["unit"]),
                        per_unit=r.get("per_unit", 1),
                        carry_value=bool(r.get("carry_value", False)),
                        only_units=[_unit(u) for u in r["only_units"]] if r.get("only_units") else None,
                        fallback=r.get("fallback"),
                    )
                    for r in c.get("resources", [])
                ],
                sans=c.get("sans"),
            )
        )
    return Taxonomy(categories=cats, source=source, version=str(raw["version"]))
