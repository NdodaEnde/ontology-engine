"""NAPPI resolver — map messy free-text drug descriptions to a NAPPI code.

This is the compounding moat asset. Two layers:
  1. A verified-mapping CORPUS (normalized text -> NAPPI code) that accumulates as
     real engagements confirm matches. The corpus always wins — that's the asset
     that gets better over time and a competitor starts without.
  2. Fuzzy matching over the catalogue (rapidfuzz token-set ratio on
     brand + generic + strength) for anything not yet in the corpus.

LICENSING NOTE: NAPPI is a proprietary, licensed dataset. The bundled
`data/nappi_sample.csv` is a tiny set of common/OTC medicines for tests and demos
only. Production loads the full licensed catalogue via `NappiReference.from_csv`
pointed at the licensed file — gated on the NAPPI redistribution license.
"""

import csv
import pathlib
from dataclasses import dataclass, field
from typing import Optional

from rapidfuzz import fuzz, process

DEFAULT_CSV = pathlib.Path(__file__).resolve().parents[1] / "data" / "nappi_sample.csv"


@dataclass
class NappiEntry:
    nappi_code: str
    brand: str
    generic: str
    schedule: str = ""
    strength: str = ""


@dataclass
class NappiMatch:
    nappi_code: str
    brand: str
    generic: str
    score: float
    via: str          # "corpus" (verified) | "fuzzy"


def _norm(s: str) -> str:
    return " ".join((s or "").lower().split())


class NappiReference:
    def __init__(self, entries, corpus: Optional[dict] = None):
        self.entries = list(entries)
        self.by_code = {e.nappi_code: e for e in self.entries}
        self.corpus = dict(corpus or {})    # normalized text -> nappi_code
        self._choices = {_norm(f"{e.brand} {e.generic} {e.strength}"): e for e in self.entries}

    @classmethod
    def from_csv(cls, path=DEFAULT_CSV, corpus=None):
        entries = []
        with open(path, newline="") as f:
            for r in csv.DictReader(f):
                entries.append(NappiEntry(
                    nappi_code=r["NAPPI Code"].strip(),
                    brand=r["Brand Name"].strip(),
                    generic=r["Generic Name"].strip(),
                    schedule=r.get("Schedule", "").strip(),
                    strength=r.get("Strength/Dosage Form", "").strip(),
                ))
        return cls(entries, corpus)

    def record_mapping(self, text: str, nappi_code: str) -> None:
        """Confirm a resolution — grows the corpus (the compounding asset)."""
        self.corpus[_norm(text)] = nappi_code

    def resolve(self, text: str, limit: int = 5, threshold: float = 70) -> list:
        q = _norm(text)
        if not q:
            return []
        # 1. verified corpus wins
        if q in self.corpus:
            code = self.corpus[q]
            e = self.by_code.get(code)
            return [NappiMatch(code, e.brand if e else "", e.generic if e else "", 100.0, "corpus")]
        # 2. fuzzy over the catalogue
        out = []
        for choice, score, _ in process.extract(
                q, list(self._choices), scorer=fuzz.token_set_ratio, limit=limit):
            if score >= threshold:
                e = self._choices[choice]
                out.append(NappiMatch(e.nappi_code, e.brand, e.generic, float(score), "fuzzy"))
        return out


_default = None


def default_reference() -> NappiReference:
    global _default
    if _default is None:
        _default = NappiReference.from_csv()
    return _default


def resolve_nappi(text, reference=None, **kw):
    return (reference or default_reference()).resolve(text, **kw)
