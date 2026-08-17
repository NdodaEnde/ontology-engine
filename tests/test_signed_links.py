"""Signed single-use links — the only unauthenticated action path in the system,
and therefore the one worth attacking deliberately.

Pure HMAC, no database.
"""

import pytest

from ontology_engine.signed_links import CLOSE_INSTRUCTION, mint, verify

pytestmark = pytest.mark.nodb


@pytest.fixture(scope="session", autouse=True)
def schema():
    yield


@pytest.fixture(autouse=True)
def clean():
    yield


SUBJECT = "8f14e45f-ea7d-4b25-9a1f-000000000001"


def test_a_minted_token_verifies_for_its_own_purpose_and_subject():
    token = mint(CLOSE_INSTRUCTION, SUBJECT)
    assert verify(token, CLOSE_INSTRUCTION, SUBJECT)


def test_a_token_does_not_carry_to_another_subject():
    """The failure that matters most: one pharmacist's link must not close
    another site's instruction."""
    token = mint(CLOSE_INSTRUCTION, SUBJECT)
    assert not verify(token, CLOSE_INSTRUCTION, "8f14e45f-ea7d-4b25-9a1f-000000000002")


def test_a_token_does_not_carry_to_another_purpose():
    token = mint("acknowledge_alert", SUBJECT)
    assert not verify(token, CLOSE_INSTRUCTION, SUBJECT)


def test_purpose_and_subject_cannot_be_confused_across_the_boundary():
    """Length-prefixing. Without it ('close', 'ab') and ('closea', 'b') hash the
    same message, and a purpose can be smuggled across a scope by choosing an id."""
    assert mint("close", "ab") != mint("closea", "b")


def test_a_tampered_token_is_rejected():
    token = mint(CLOSE_INSTRUCTION, SUBJECT)
    flipped = ("A" if token[0] != "A" else "B") + token[1:]
    assert not verify(flipped, CLOSE_INSTRUCTION, SUBJECT)


def test_empty_and_junk_tokens_are_rejected():
    for junk in ("", None, "   ", "not-a-token", "=" * 43):
        assert not verify(junk, CLOSE_INSTRUCTION, SUBJECT)


def test_the_token_is_not_derivable_from_the_subject():
    """A leaked instruction id must be useless on its own — the id appears
    nowhere in the token."""
    token = mint(CLOSE_INSTRUCTION, SUBJECT)
    assert SUBJECT not in token
    assert SUBJECT.replace("-", "") not in token


def test_minting_is_deterministic_so_a_resend_does_not_invalidate_the_first_mail():
    assert mint(CLOSE_INSTRUCTION, SUBJECT) == mint(CLOSE_INSTRUCTION, SUBJECT)


def test_tokens_are_url_safe_and_unpadded():
    token = mint(CLOSE_INSTRUCTION, SUBJECT)
    assert "=" not in token and "+" not in token and "/" not in token
    assert len(token) >= 40          # a full SHA-256 MAC, not a truncation
