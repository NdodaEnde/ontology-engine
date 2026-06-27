"""Unit tests for the healthcare moat validators (no DB)."""

from datetime import date

import pytest

from packs.healthcare.validators import resolve_nappi, validate_diagnosis, validate_sa_id
from packs.healthcare.validators.nappi import NappiReference
from packs.healthcare.validators.sa_id import luhn_check_digit

REF = date(2024, 1, 1)


def _make_sa_id(yymmdd, ssss, citizen_digit="0", a_digit="8"):
    first12 = f"{yymmdd}{ssss}{citizen_digit}{a_digit}"
    return first12 + str(luhn_check_digit(first12))


# ── SA ID ────────────────────────────────────────────────────────────────────
def test_valid_sa_id_parses_dob_sex_citizenship():
    sid = _make_sa_id("900101", "5009")          # male, 1990-01-01, citizen
    r = validate_sa_id(sid, reference_date=REF)
    assert r.valid and not r.errors
    assert r.date_of_birth == date(1990, 1, 1)   # century inferred (not 2090)
    assert r.sex == "M" and r.citizen is True


def test_female_and_permanent_resident():
    sid = _make_sa_id("950615", "4999", citizen_digit="1")
    r = validate_sa_id(sid, reference_date=REF)
    assert r.valid and r.sex == "F" and r.citizen is False


def test_bad_luhn_is_rejected():
    sid = _make_sa_id("900101", "5009")
    broken = sid[:-1] + str((int(sid[-1]) + 1) % 10)
    r = validate_sa_id(broken, reference_date=REF)
    assert not r.valid and any("Luhn" in e for e in r.errors)


def test_impossible_date_and_wrong_length():
    bad_month = _make_sa_id("901301", "5009")    # month 13
    assert not validate_sa_id(bad_month, reference_date=REF).valid
    assert not validate_sa_id("12345", reference_date=REF).valid
    assert not validate_sa_id("90010150090ab", reference_date=REF).valid  # non-digit


def test_bad_citizenship_digit():
    first12 = "900101" + "5009" + "2" + "8"       # citizenship must be 0 or 1
    sid = first12 + str(luhn_check_digit(first12))
    r = validate_sa_id(sid, reference_date=REF)
    assert not r.valid and any("citizenship" in e for e in r.errors)


# ── NAPPI resolver ───────────────────────────────────────────────────────────
def test_fuzzy_resolves_brand_and_generic():
    assert resolve_nappi("Panado 500mg")[0].nappi_code == "3001570"
    assert resolve_nappi("metformin")[0].nappi_code == "712979"


def test_gibberish_resolves_to_nothing():
    assert resolve_nappi("xyzzy nonsense substance") == []


def test_verified_corpus_wins_over_fuzzy():
    ref = NappiReference.from_csv()
    ref.record_mapping("the blue paracetamol from the clinic", "3001570")
    m = ref.resolve("the blue paracetamol from the clinic")
    assert m and m[0].via == "corpus" and m[0].nappi_code == "3001570"


# ── ICD-10 + MIT edits ───────────────────────────────────────────────────────
def test_valid_primary_codes_pass():
    assert validate_diagnosis("I10").ok
    assert validate_diagnosis("E11.9").ok


def test_format_and_existence_rejected():
    assert not validate_diagnosis("not-a-code").ok          # format
    assert not validate_diagnosis("Z99.9").ok               # not in MIT


def test_sex_and_age_edits():
    assert not validate_diagnosis("O80", sex="M").ok                 # delivery, female-only
    assert validate_diagnosis("O80", sex="F", age=30).ok
    assert not validate_diagnosis("O80", sex="F", age=8).ok          # below age_min


def test_asterisk_code_cannot_be_primary():
    assert not validate_diagnosis("G63", is_primary=True).ok         # manifestation code
    assert validate_diagnosis("G63", is_primary=False).ok            # fine as secondary
