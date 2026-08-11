"""Unit tests for the water-ops moat validators — pure functions, no database."""

from packs.water_ops.validators import (
    DeterminandReference, default_limits, resolve_determinand, validate_result)


# ── determinand resolver ─────────────────────────────────────────────────────

def test_fuzzy_resolves_lab_spelling_to_canonical_code():
    matches = resolve_determinand("Chemical Oxygen Demand")
    assert matches and matches[0].code == "COD" and matches[0].via == "fuzzy"


def test_fuzzy_resolves_via_alias():
    matches = resolve_determinand("ammonia")
    assert matches and matches[0].code == "NH3-N"


def test_corpus_wins_over_fuzzy():
    ref = DeterminandReference.from_csv()
    # a lab's house spelling, confirmed once by an engineer -> corpus asset
    ref.record_mapping("AMMONIA-NITROGEN (LAB 7)", "NH3-N")
    matches = ref.resolve("ammonia-nitrogen (lab 7)")
    assert matches[0].code == "NH3-N" and matches[0].via == "corpus" and matches[0].score == 100.0


def test_nonsense_does_not_resolve():
    assert resolve_determinand("xyzzy frobnicator") == []


# ── discharge limits ─────────────────────────────────────────────────────────

def test_within_general_limit_is_ok():
    v = validate_result("COD", 40)
    assert v.ok and v.exceedance is False and not v.errors


def test_over_limit_is_an_exceedance_not_an_error():
    v = validate_result("COD", 120)
    assert not v.ok and v.exceedance is True
    assert v.errors == []            # evaluable — the caller must record it, flagged


def test_special_limit_is_stricter():
    assert validate_result("COD", 40).exceedance is False
    assert validate_result("COD", 40, regime="special_limit").exceedance is True


def test_ph_is_a_range():
    assert validate_result("PH", 7.2).exceedance is False
    assert validate_result("PH", 4.8).exceedance is True     # below min
    assert validate_result("PH", 10.1).exceedance is True    # above max


def test_unknown_determinand_is_an_error():
    v = validate_result("UNOBTAINIUM", 1)
    assert not v.ok and v.errors and v.exceedance is None


def test_unit_mismatch_is_an_error():
    # faecal coliforms judged against a cfu/100mL limit — mg/L would be nonsense
    v = validate_result("FC", 500, unit="mg/L")
    assert not v.ok and v.errors and v.exceedance is None
    assert validate_result("FC", 500, unit="cfu/100mL").ok


def test_default_limits_load_all_regimes():
    limits = default_limits()
    assert limits.get("COD", "general_limit") and limits.get("COD", "special_limit")
