"""South African ID number validation.

A SA ID is 13 digits: YYMMDD SSSS C A Z
  * YYMMDD — date of birth
  * SSSS   — gender sequence (>= 5000 male, else female)
  * C      — citizenship (0 = SA citizen, 1 = permanent resident)
  * A      — historically a race digit, now unused (not validated)
  * Z      — Luhn check digit over the preceding 12

Public algorithm — no licensed data required. Extends the DOB/gender extraction
already present in the GP project with the citizenship digit and the Luhn check.
"""

import datetime
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class SAIDResult:
    valid: bool
    errors: list = field(default_factory=list)
    date_of_birth: Optional[datetime.date] = None
    sex: Optional[str] = None          # "M" | "F"
    citizen: Optional[bool] = None     # True = SA citizen, False = permanent resident


def _luhn_ok(num: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(num)):
        d = int(ch)
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def luhn_check_digit(first12: str) -> int:
    """The 13th digit that makes the full number pass the Luhn check."""
    total = 0
    for i, ch in enumerate(reversed(first12 + "0")):
        d = int(ch)
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return (10 - total % 10) % 10


def validate_sa_id(value, *, reference_date: Optional[datetime.date] = None) -> SAIDResult:
    s = (value or "").strip()
    if len(s) != 13 or not s.isdigit():
        return SAIDResult(False, ["must be exactly 13 digits"])

    errors = []
    ref = reference_date or datetime.date.today()

    # date of birth — choose the most recent century that isn't in the future
    yy, mm, dd = int(s[0:2]), int(s[2:4]), int(s[4:6])
    dob = None
    for century in (2000, 1900):
        try:
            cand = datetime.date(century + yy, mm, dd)
        except ValueError:
            continue
        if cand <= ref:
            dob = cand
            break
    if dob is None:
        errors.append("first 6 digits are not a valid past date")

    sex = "M" if int(s[6:10]) >= 5000 else "F"

    citizen = None
    if s[10] == "0":
        citizen = True
    elif s[10] == "1":
        citizen = False
    else:
        errors.append("citizenship digit must be 0 (citizen) or 1 (permanent resident)")

    if not _luhn_ok(s):
        errors.append("Luhn check digit is invalid")

    return SAIDResult(not errors, errors, date_of_birth=dob, sex=sex, citizen=citizen)
