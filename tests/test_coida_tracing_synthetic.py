"""The synthetic COIDA data is the oracle the resolution engine will be scored
against, so its own properties are asserted here: if the oracle is wrong, every
precision and recall figure built on it is wrong too.
"""

import csv
import re

import pytest

from packs.coida_tracing import synthetic
from packs.healthcare.validators.sa_id import validate_sa_id

pytestmark = pytest.mark.nodb


# Same reasoning as test_supply_chain_replay: the generator holds no connection,
# so shadow conftest's autouse schema and truncate fixtures for this module.
@pytest.fixture(scope="session", autouse=True)
def schema():
    yield


@pytest.fixture(autouse=True)
def clean():
    yield


@pytest.fixture(scope="module")
def ds():
    return synthetic.generate(n_claims=600, seed=7)


def _rows(ds):
    return [r for rows in ds.records.values() for r in rows]


def test_same_seed_same_data():
    a = synthetic.generate(n_claims=200, seed=11)
    b = synthetic.generate(n_claims=200, seed=11)
    assert a.records == b.records
    assert a.truth == b.truth
    assert a.manifest == b.manifest


def test_different_seed_different_data():
    a = synthetic.generate(n_claims=200, seed=11)
    b = synthetic.generate(n_claims=200, seed=12)
    assert a.records != b.records


def test_every_record_has_exactly_one_true_person(ds):
    truth_ids = [t.record_id for t in ds.truth]
    assert len(truth_ids) == len(set(truth_ids)), "a record mapped to two persons"
    assert sorted(truth_ids) == sorted(r["record_id"] for r in _rows(ds))
    persons = {p.person_id for p in ds.persons}
    assert all(t.person_id in persons for t in ds.truth)


def test_truth_never_leaks_into_source_records(ds):
    # The engine reads only the source columns; a person_id among them would let
    # a matcher score itself perfect without matching anything.
    assert "person_id" not in synthetic.RECORD_COLUMNS
    person_ids = {p.person_id for p in ds.persons}
    for r in _rows(ds):
        assert not person_ids.intersection(r.values())


def test_sa_ids_are_valid_unless_a_typo_was_planted(ds):
    labels = {t.record_id: t.distortions for t in ds.truth}
    checked = typos = 0
    for r in _rows(ds):
        if r["id_type"] != "sa_id":
            continue
        result = validate_sa_id(r["id_number"])
        if "id_typo" in labels[r["record_id"]]:
            typos += 1
            assert not result.valid, f"planted typo passed the checksum: {r['record_id']}"
        else:
            checked += 1
            assert result.valid, f"clean ID failed validation: {r['record_id']}"
    assert checked > 100 and typos > 5


def test_married_surname_is_what_the_record_shows(ds):
    person = {p.person_id: p for p in ds.persons}
    married = [t for t in ds.truth if "surname_married" in t.distortions]
    assert married, "no married-name case planted at this size"
    rows = {r["record_id"]: r for r in _rows(ds)}
    for t in married:
        p = person[t.person_id]
        r = rows[t.record_id]
        shown = r["first_names"] if "names_swapped" in t.distortions else r["surname"]
        assert shown != p.birth_surname


def test_money_is_a_two_decimal_string(ds):
    money = re.compile(r"^\d+\.\d{2}$")
    for c in ds.claims:
        assert money.match(c.amount_owed)
    for r in _rows(ds):
        assert r["amount"] == "" or money.match(r["amount"])


def test_exact_id_baseline_leaves_real_room_and_makes_no_false_joins(ds):
    base = ds.manifest["exact_id_baseline"]
    # Equal non-empty IDs only ever belong to one person, so exact matching
    # never joins two people. Its weakness is what it misses.
    assert base["wrong_pairs"] == 0
    assert 0.4 < base["recall"] < 0.85, base


def test_every_planted_distortion_occurs(ds):
    expected = {
        "id_missing", "id_typo", "id_reissued", "surname_married", "surname_variant",
        "surname_typo", "one_given_name", "initials_only", "names_swapped",
        "dob_missing", "phone_stale", "bank_stale",
    }
    present = set(ds.manifest["distortions"])
    assert expected <= present, expected - present


def test_write_keeps_truth_in_separate_files(ds, tmp_path):
    synthetic.write(ds, tmp_path)
    for source in synthetic.SOURCES:
        with (tmp_path / f"{source}.csv").open() as f:
            header = next(csv.reader(f))
        assert header == synthetic.RECORD_COLUMNS
    with (tmp_path / "ground_truth.csv").open() as f:
        assert next(csv.reader(f))[:2] == ["record_id", "person_id"]
    assert '"synthetic": true' in (tmp_path / "manifest.json").read_text()
