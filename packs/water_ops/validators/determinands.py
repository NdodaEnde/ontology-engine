"""Determinand resolver — map messy lab-export descriptions to a canonical
determinand code.

Same two-layer shape as the NAPPI resolver, because the problem is the same:
every accredited lab exports its own spelling ("Ammonia (NH3-N)", "AMMONIA AS N",
"NH4-N") and a dashboard is only trustworthy if they all land on ONE code.
  1. A verified-mapping CORPUS (normalized text -> determinand code) that
     accumulates as engagements confirm matches. The corpus always wins.
  2. Fuzzy matching over the catalogue (rapidfuzz token-set ratio on
     name + code + aliases) for anything not yet in the corpus.

The bundled `data/determinands_sample.csv` covers the General Authorisation
wastewater determinands — enough for tests, demos and a single-works pilot.
"""

import csv
import pathlib
from dataclasses import dataclass
from typing import Optional

from rapidfuzz import fuzz, process

DEFAULT_CSV = pathlib.Path(__file__).resolve().parents[1] / "data" / "determinands_sample.csv"


@dataclass
class DeterminandEntry:
    code: str
    name: str
    unit: str
    aliases: str = ""       # semicolon-separated alternate spellings


@dataclass
class DeterminandMatch:
    code: str
    name: str
    unit: str
    score: float
    via: str                # "corpus" (verified) | "fuzzy"


def _norm(s: str) -> str:
    return " ".join((s or "").lower().split())


class DeterminandReference:
    def __init__(self, entries, corpus: Optional[dict] = None):
        self.entries = list(entries)
        self.by_code = {e.code: e for e in self.entries}
        self.corpus = dict(corpus or {})    # normalized text -> determinand code
        self._choices = {}
        for e in self.entries:
            alias_text = " ".join(a.strip() for a in e.aliases.split(";") if a.strip())
            self._choices[_norm(f"{e.name} {e.code} {alias_text}")] = e

    @classmethod
    def from_csv(cls, path=DEFAULT_CSV, corpus=None):
        entries = []
        with open(path, newline="") as f:
            for r in csv.DictReader(f):
                entries.append(DeterminandEntry(
                    code=r["code"].strip().upper(),
                    name=r["name"].strip(),
                    unit=r["unit"].strip(),
                    aliases=r.get("aliases", "").strip(),
                ))
        return cls(entries, corpus)

    def record_mapping(self, text: str, code: str) -> None:
        """Confirm a resolution — grows the corpus (the compounding asset)."""
        self.corpus[_norm(text)] = code

    def resolve(self, text: str, limit: int = 5, threshold: float = 70) -> list:
        q = _norm(text)
        if not q:
            return []
        # 1. verified corpus wins
        if q in self.corpus:
            code = self.corpus[q]
            e = self.by_code.get(code)
            return [DeterminandMatch(code, e.name if e else "", e.unit if e else "",
                                     100.0, "corpus")]
        # 2. fuzzy over the catalogue
        out = []
        for choice, score, _ in process.extract(
                q, list(self._choices), scorer=fuzz.token_set_ratio, limit=limit):
            if score >= threshold:
                e = self._choices[choice]
                out.append(DeterminandMatch(e.code, e.name, e.unit, float(score), "fuzzy"))
        return out


_default = None


def default_reference() -> DeterminandReference:
    global _default
    if _default is None:
        _default = DeterminandReference.from_csv()
    return _default


def resolve_determinand(text, reference=None, **kw):
    return (reference or default_reference()).resolve(text, **kw)
