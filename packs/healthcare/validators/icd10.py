"""SA ICD-10 validation: code format, existence, and MIT edit rules.

⚠️ DRAFT — NEEDS CLINICAL SIGN-OFF. The edit *concepts* below are the standard SA
ICD-10 Master Industry Table (MIT) rules — valid-as-primary, asterisk/dagger
pairing, age-range and sex plausibility — but the bundled
`data/icd10_mit_sample.csv` is a tiny illustrative sample, NOT the authoritative
table. Production loads the official NDoH MIT spreadsheet
(https://www.health.gov.za/icd-10-master-industry-table/, 2021 edition) via
`MITTable.from_csv` with a column mapping (see `COLUMN_MAP`), after a clinical
coder signs off on the encoding. Do not present these results as authoritative
until then.
"""

import csv
import pathlib
import re
from dataclasses import dataclass, field
from typing import Optional

# letter + 2 digits, optional .subcode of up to 4 alphanumerics (e.g. I10, E11.9, U07.1)
ICD10_FORMAT = re.compile(r"^[A-Z][0-9]{2}(\.[0-9A-Z]{1,4})?$")

DEFAULT_MIT = pathlib.Path(__file__).resolve().parents[1] / "data" / "icd10_mit_sample.csv"

# Map our field names <- official NDoH MIT column headers. Fill in from the
# "ICD-10 MIT Excel File Lay-out" PDF when wiring the real 2021 spreadsheet.
COLUMN_MAP = {
    "code": "code",
    "description": "description",
    "valid_primary": "valid_primary",
    "is_asterisk": "is_asterisk",
    "is_dagger": "is_dagger",
    "age_min": "age_min",
    "age_max": "age_max",
    "sex": "sex",
}


@dataclass
class MITEntry:
    code: str
    description: str
    valid_primary: bool
    is_asterisk: bool
    is_dagger: bool
    age_min: Optional[int]
    age_max: Optional[int]
    sex: str            # "M" | "F" | "A" (any)


@dataclass
class ICD10Result:
    ok: bool
    errors: list = field(default_factory=list)
    entry: Optional[MITEntry] = None


def _as_bool(v):
    return str(v).strip() in ("1", "true", "True", "Y", "y")


def _as_int(v):
    v = (v or "").strip()
    return int(v) if v else None


class MITTable:
    def __init__(self, entries):
        self.by_code = {e.code: e for e in entries}

    @classmethod
    def from_csv(cls, path=DEFAULT_MIT, column_map=None):
        cm = column_map or COLUMN_MAP
        entries = []
        with open(path, newline="") as f:
            for r in csv.DictReader(f):
                entries.append(MITEntry(
                    code=r[cm["code"]].strip().upper(),
                    description=r[cm["description"]].strip(),
                    valid_primary=_as_bool(r[cm["valid_primary"]]),
                    is_asterisk=_as_bool(r[cm["is_asterisk"]]),
                    is_dagger=_as_bool(r[cm["is_dagger"]]),
                    age_min=_as_int(r.get(cm["age_min"])),
                    age_max=_as_int(r.get(cm["age_max"])),
                    sex=(r.get(cm["sex"]) or "A").strip().upper() or "A",
                ))
        return cls(entries)

    def get(self, code):
        return self.by_code.get(code)


_default = None


def default_mit() -> MITTable:
    global _default
    if _default is None:
        _default = MITTable.from_csv()
    return _default


def validate_diagnosis(code, *, is_primary=True, age=None, sex=None, mit=None) -> ICD10Result:
    """Validate one ICD-10 code's use. Edits applied: format, existence in the MIT,
    valid-as-primary, asterisk-cannot-be-primary, age range, sex plausibility."""
    mit = mit or default_mit()
    code = (code or "").strip().upper()

    if not ICD10_FORMAT.match(code):
        return ICD10Result(False, [f"{code!r} is not a valid ICD-10 code format"])

    entry = mit.get(code)
    if entry is None:
        return ICD10Result(False, [f"{code} is not in the MIT (unknown or not valid for industry use)"])

    errors = []
    if is_primary and not entry.valid_primary:
        errors.append(f"{code} is not valid as a primary diagnosis")
    if is_primary and entry.is_asterisk:
        errors.append(f"{code} is an asterisk (manifestation) code and cannot stand as primary")
    if age is not None and entry.age_min is not None and age < entry.age_min:
        errors.append(f"{code} is not plausible below age {entry.age_min}")
    if age is not None and entry.age_max is not None and age > entry.age_max:
        errors.append(f"{code} is not plausible above age {entry.age_max}")
    if sex and entry.sex in ("M", "F") and sex.upper() != entry.sex:
        errors.append(f"{code} is valid for sex {entry.sex} only")

    return ICD10Result(not errors, errors, entry)
