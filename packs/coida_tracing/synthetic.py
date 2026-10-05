"""Synthetic Compensation Fund records with PLANTED identity ground truth.

Built before any data-sharing agreement, so the resolution engine cannot be
developed against a real extract. As with the supply-chain replay data, that is
an advantage: synthetic data supplies the one thing a real extract never can, a
correctness oracle. Every source record carries the true person behind it, in a
separate file the engine never reads, so match precision and recall become
measured properties rather than claims.

The shape follows how beneficiaries actually go "missing". They are rarely
absent from the Fund's systems; they are spread across them under identities
that drifted over time:

  * a replacement ID number, or a passport renewed under a new number
  * a married or double-barrelled surname in later records
  * spelling variants, short names, initials only, given names in a different order
  * capture errors: a wrong digit, a swapped day and month, a missing field
  * a phone number, bank account or address that changed after the claim
  * dependants of a deceased worker, recorded separately, often children with no ID

Three source systems are generated, each holding a different slice:

  claims      one row per claim, as captured when the injury was reported
  dependants  the dependant register for fatal claims, captured months later
  payments    failed payment instructions, captured years later

Deterministic by construction: one seeded RNG, a fixed reference date, and no
reads of the clock. A failing test therefore names a real regression, never an
unlucky draw.
"""

from __future__ import annotations

import argparse
import csv
import json
import random
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from itertools import combinations
from pathlib import Path
from typing import Optional

from packs.healthcare.validators.sa_id import luhn_check_digit

from .names import (
    BANKS,
    CHRISTIAN_FEMALE,
    CHRISTIAN_MALE,
    EMPLOYERS,
    FOREIGN_GROUPS,
    GIVEN_VARIANTS,
    HOME_AREAS,
    NAME_GROUPS,
    STREETS,
    SURNAME_VARIANTS,
    WORK_TOWNS,
)

# The "today" of the dataset. Fixed, so regenerating next year yields the same data.
REFERENCE_DATE = date(2026, 10, 1)
FIRST_ACCIDENT = date(2008, 1, 1)
LAST_ACCIDENT = date(2024, 12, 31)

SOURCES = ("claims", "dependants", "payments")

# Column order of every source file. The truth columns are NOT here: they live
# in ground_truth.csv so a matcher cannot read them by accident.
RECORD_COLUMNS = [
    "record_id", "source", "captured_on", "role", "claim_ref", "relationship",
    "id_type", "id_number", "first_names", "surname", "date_of_birth", "sex",
    "phone", "address", "bank", "bank_account", "employer", "amount",
]


@dataclass
class Person:
    """The true individual. Its fields change over time; records capture a moment."""

    person_id: str
    role: str                                  # worker | spouse | child
    sex: str                                   # M | F
    date_of_birth: date
    given_names: tuple
    birth_surname: str
    id_type: str                               # sa_id | passport | none
    id_number: Optional[str]
    married_surname: Optional[str] = None
    married_on: Optional[date] = None
    reissued_id: Optional[str] = None
    reissued_on: Optional[date] = None
    phones: list = field(default_factory=list)      # [(from_date, digits)]
    banks: list = field(default_factory=list)       # [(from_date, (bank, account))]
    addresses: list = field(default_factory=list)   # [(from_date, text)]

    def as_of(self, when: date) -> dict:
        """The identity a counter clerk would have seen on `when`."""
        def current(history):
            # Nothing before the first entry: a child has no phone or bank
            # account yet, and a record must not borrow one from the future.
            live = [h for h in history if h[0] <= when]
            return live[-1] if live else None

        id_number = self.id_number
        if self.reissued_id and self.reissued_on and when >= self.reissued_on:
            id_number = self.reissued_id
        surname = self.birth_surname
        if self.married_surname and self.married_on and when >= self.married_on:
            surname = self.married_surname
        phone = current(self.phones)
        bank = current(self.banks)
        address = current(self.addresses)
        return {
            "id_number": id_number,
            "surname": surname,
            "phone": phone[1] if phone else None,
            "bank": bank[1] if bank else None,
            "address": address[1] if address else None,
        }


@dataclass(frozen=True)
class Claim:
    claim_ref: str
    worker_id: str
    employer: str
    accident_date: date
    fatal: bool
    amount_owed: str        # money as a string, never a float


@dataclass(frozen=True)
class Truth:
    record_id: str
    person_id: str
    source: str
    distortions: tuple


@dataclass
class Dataset:
    seed: int
    persons: list
    claims: list
    records: dict           # source -> list[dict], columns as RECORD_COLUMNS
    truth: list
    manifest: dict


# ── Building blocks ──────────────────────────────────────────────────────────

def _rand_date(rng: random.Random, start: date, end: date) -> date:
    return start + timedelta(days=rng.randint(0, max(0, (end - start).days)))


def _sa_id(rng: random.Random, dob: date, sex: str) -> str:
    """A valid 13-digit SA ID: date of birth, sex band, citizen, checksum."""
    seq = rng.randint(5000, 9999) if sex == "M" else rng.randint(0, 4999)
    first12 = f"{dob:%y%m%d}{seq:04d}08"
    return first12 + str(luhn_check_digit(first12))


def _passport(rng: random.Random, country: str) -> str:
    prefix = {"Mozambique": "MZ", "Lesotho": "LS", "Zimbabwe": "ZW"}[country]
    return f"{prefix}{rng.randint(1_000_000, 9_999_999)}"


def _phone(rng: random.Random) -> str:
    return rng.choice(["060", "061", "071", "072", "073", "076", "078", "079",
                       "082", "083", "084"]) + f"{rng.randint(0, 9_999_999):07d}"


def _render_phone(rng: random.Random, digits: str) -> str:
    """The same number written five ways, as different capture screens do."""
    style = rng.randrange(5)
    if style == 0:
        return digits
    if style == 1:
        return f"{digits[:3]} {digits[3:6]} {digits[6:]}"
    if style == 2:
        return "+27" + digits[1:]
    if style == 3:
        return "27" + digits[1:]
    return f"{digits[:3]}-{digits[3:6]}-{digits[6:]}"


def _account(rng: random.Random) -> str:
    return str(rng.randint(10**9, 10**11 - 1))


def _address(rng: random.Random, places) -> str:
    town, province = rng.choice(places)
    return f"{rng.randint(1, 999)} {rng.choice(STREETS)}, {town}, {province}"


def _history(rng, start: date, end: date, make, every_years: tuple) -> list:
    """A dated history of values that change every few years until `end`."""
    out, when = [(start, make())], start
    while True:
        when = when + timedelta(days=int(365 * rng.uniform(*every_years)))
        if when >= end:
            return out
        out.append((when, make()))


def _typo(rng: random.Random, text: str) -> str:
    if len(text) < 4:
        return text
    i = rng.randrange(1, len(text) - 1)
    op = rng.randrange(3)
    if op == 0:
        return text[:i] + text[i + 1:]                       # dropped letter
    if op == 1:
        return text[:i] + text[i] + text[i:]                 # doubled letter
    return text[:i] + text[i + 1] + text[i] + text[i + 2:]   # swapped letters


def _id_typo(rng: random.Random, id_number: str) -> str:
    """One wrong digit in the first twelve. Luhn catches every single-digit
    substitution, so the result always fails validation: exactly the case a
    rules engine can flag rather than guess."""
    i = rng.randrange(12)
    wrong = rng.choice([d for d in "0123456789" if d != id_number[i]])
    return id_number[:i] + wrong + id_number[i + 1:]


# ── People and claims ────────────────────────────────────────────────────────

class _Builder:
    def __init__(self, seed: int):
        self.rng = random.Random(seed)
        self.persons: list[Person] = []
        self.claims: list[Claim] = []
        self.records = {s: [] for s in SOURCES}
        self.truth: list[Truth] = []
        self._counters = Counter()

    def _next(self, kind: str) -> int:
        self._counters[kind] += 1
        return self._counters[kind]

    def group(self) -> str:
        names = list(NAME_GROUPS)
        return self.rng.choices(names, weights=[NAME_GROUPS[n]["weight"] for n in names])[0]

    def given_names(self, group: str, sex: str, foreign: Optional[str]) -> tuple:
        rng = self.rng
        spec = FOREIGN_GROUPS[foreign] if foreign else NAME_GROUPS[group]
        own = list(dict.fromkeys(spec["male" if sex == "M" else "female"]))
        if not foreign and spec["christian"] and rng.random() < 0.5:
            christian = CHRISTIAN_MALE if sex == "M" else CHRISTIAN_FEMALE
            return (rng.choice(christian), rng.choice(own))
        if rng.random() < 0.35 and len(own) > 1:
            return tuple(rng.sample(own, 2))
        return (rng.choice(own),)

    def person(self, role: str, sex: str, dob: date, surname: str,
               active_from: date, group: str, foreign: Optional[str] = None) -> Person:
        rng = self.rng
        given = self.given_names(group, sex, foreign)
        if foreign:
            id_type, id_number = "passport", _passport(rng, foreign)
        else:
            id_type, id_number = "sa_id", _sa_id(rng, dob, sex)
        p = Person(
            person_id=f"P{self._next('person'):06d}", role=role, sex=sex,
            date_of_birth=dob, given_names=given, birth_surname=surname,
            id_type=id_type, id_number=id_number,
        )
        adult_from = max(active_from, dob + timedelta(days=18 * 365))
        if adult_from < REFERENCE_DATE:
            p.phones = _history(rng, adult_from, REFERENCE_DATE, lambda: _phone(rng), (2, 6))
            p.banks = _history(rng, adult_from, REFERENCE_DATE,
                               lambda: (rng.choice(BANKS), _account(rng)), (3, 9))
        p.addresses = [(active_from, _address(rng, WORK_TOWNS if role == "worker" else HOME_AREAS))]

        # Life events that move identity away from the claim record.
        if sex == "F" and (REFERENCE_DATE - dob).days > 20 * 365 and rng.random() < 0.25:
            pool = FOREIGN_GROUPS[foreign]["surnames"] if foreign else NAME_GROUPS[group]["surnames"]
            other = rng.choice([s for s in pool if s != surname])
            p.married_surname = f"{surname}-{other}" if rng.random() < 0.3 else other
            p.married_on = _rand_date(rng, active_from, REFERENCE_DATE)
        if id_type == "sa_id" and rng.random() < 0.03:
            p.reissued_id = _sa_id(rng, dob, sex)
            p.reissued_on = _rand_date(rng, active_from, REFERENCE_DATE)
        if id_type == "passport" and rng.random() < 0.3:
            p.reissued_id = _passport(rng, foreign)
            p.reissued_on = _rand_date(rng, active_from, REFERENCE_DATE)
        self.persons.append(p)
        return p

    def record(self, source: str, person: Person, captured_on: date, *, role: str,
               claim_ref: str, relationship: str = "", employer: str = "",
               amount: str = "") -> None:
        """Capture `person` as seen on `captured_on`, then add capture noise."""
        rng = self.rng
        seen = person.as_of(captured_on)
        labels = []

        id_type, id_number = person.id_type, seen["id_number"]
        if id_number != person.id_number:
            labels.append("id_reissued")
        missing_id = {"claims": 0.04, "dependants": 0.1, "payments": 0.12}[source]
        if person.role == "child":
            missing_id = 0.6           # children are often registered before they hold an ID
        if rng.random() < missing_id:
            id_type, id_number = "none", ""
            labels.append("id_missing")
        elif id_type == "sa_id" and rng.random() < 0.05:
            id_number = _id_typo(rng, id_number)
            labels.append("id_typo")

        surname = seen["surname"]
        if surname != person.birth_surname:
            labels.append("surname_married")
        if surname in SURNAME_VARIANTS and rng.random() < 0.15:
            surname = rng.choice(SURNAME_VARIANTS[surname])
            labels.append("surname_variant")
        elif rng.random() < 0.04:
            surname = _typo(rng, surname)
            labels.append("surname_typo")

        given = list(person.given_names)
        if len(given) == 2 and rng.random() < 0.3:
            given = [rng.choice(given)]
            labels.append("one_given_name")
        if given[0] in GIVEN_VARIANTS and rng.random() < 0.12:
            given[0] = rng.choice(GIVEN_VARIANTS[given[0]])
            labels.append("given_variant")
        first_names = " ".join(given)
        if rng.random() < 0.06:
            first_names = ".".join(n[0] for n in given) + "."
            labels.append("initials_only")
        if rng.random() < 0.02:
            first_names, surname = surname, first_names
            labels.append("names_swapped")

        dob = person.date_of_birth
        dob_text = dob.isoformat()
        if rng.random() < {"claims": 0.04, "dependants": 0.05, "payments": 0.25}[source]:
            dob_text = ""
            labels.append("dob_missing")
        elif dob.day <= 12 and dob.day != dob.month and rng.random() < 0.03:
            dob_text = date(dob.year, dob.day, dob.month).isoformat()
            labels.append("dob_day_month_swapped")

        latest_phone = person.phones[-1][1] if person.phones else None
        phone = ""
        if seen["phone"] and rng.random() < {"claims": 0.85, "dependants": 0.7, "payments": 0.5}[source]:
            phone = _render_phone(rng, seen["phone"])
            if seen["phone"] != latest_phone:
                labels.append("phone_stale")

        bank_name, account = "", ""
        if seen["bank"] and (source == "payments" or rng.random() < 0.35):
            bank_name, account = seen["bank"]
            if person.banks and seen["bank"] != person.banks[-1][1]:
                labels.append("bank_stale")

        address = seen["address"] or ""
        if address and address != person.addresses[-1][1]:
            labels.append("address_stale")

        n = self._next(f"rec_{source}")
        record_id = f"{source[:3].upper()}-{n:07d}"
        self.records[source].append({
            "record_id": record_id, "source": source,
            "captured_on": captured_on.isoformat(), "role": role,
            "claim_ref": claim_ref, "relationship": relationship,
            "id_type": id_type, "id_number": id_number,
            "first_names": first_names, "surname": surname,
            "date_of_birth": dob_text, "sex": person.sex,
            "phone": phone, "address": address, "bank": bank_name,
            "bank_account": account, "employer": employer, "amount": amount,
        })
        self.truth.append(Truth(record_id, person.person_id, source, tuple(labels)))

    def claim(self, worker: Person, accident: date, fatal: bool) -> Claim:
        rng = self.rng
        # Unpaid amounts are long-tailed: most are a few months of disablement
        # money, a few are pension arrears for a family over many years.
        mean = 11.3 if fatal else 9.7
        owed = round(rng.lognormvariate(mean, 0.7), 2)
        c = Claim(
            claim_ref=f"SYN-{accident.year}-{self._next('claim'):06d}",
            worker_id=worker.person_id, employer=rng.choice(EMPLOYERS),
            accident_date=accident, fatal=fatal, amount_owed=f"{owed:.2f}",
        )
        self.claims.append(c)
        return c


def generate(n_claims: int = 4000, seed: int = 20261005) -> Dataset:
    """Build the dataset. `n_claims` counts first claims; some workers claim twice."""
    b = _Builder(seed)
    rng = b.rng
    for _ in range(n_claims):
        accident = _rand_date(rng, FIRST_ACCIDENT, LAST_ACCIDENT)
        sex = "M" if rng.random() < 0.8 else "F"
        dob = accident - timedelta(days=int(365 * rng.uniform(19, 60)))
        foreign = rng.choice(list(FOREIGN_GROUPS)) if rng.random() < 0.1 else None
        group = b.group()
        surname = rng.choice((FOREIGN_GROUPS[foreign] if foreign else NAME_GROUPS[group])["surnames"])
        worker = b.person("worker", sex, dob, surname, active_from=accident,
                          group=group, foreign=foreign)
        fatal = rng.random() < 0.12
        claim = b.claim(worker, accident, fatal)
        b.record("claims", worker, accident + timedelta(days=rng.randint(1, 30)),
                 role="claimant", claim_ref=claim.claim_ref,
                 employer=claim.employer, amount=claim.amount_owed)

        if fatal:
            # Some workers are moved home after the injury: the claim address is
            # the hostel, the family is somewhere else.
            dependants = []
            if rng.random() < 0.65:
                spouse_sex = "F" if sex == "M" else "M"
                spouse_dob = min(dob + timedelta(days=rng.randint(-8 * 365, 8 * 365)),
                                 accident - timedelta(days=18 * 365))
                dependants.append(("spouse", b.person(
                    "spouse", spouse_sex, spouse_dob, surname, active_from=accident,
                    group=group, foreign=foreign)))
            for _ in range(rng.choice([0, 1, 1, 2, 2, 3])):
                child_dob = _rand_date(rng, accident - timedelta(days=17 * 365), accident)
                child = b.person("child", rng.choice("MF"), child_dob, surname,
                                 active_from=accident, group=group, foreign=foreign)
                dependants.append(("child", child))
            for relationship, d in dependants:
                b.record("dependants", d,
                         accident + timedelta(days=rng.randint(30, 400)),
                         role="dependant", claim_ref=claim.claim_ref,
                         relationship=relationship)
                if rng.random() < 0.4:
                    b.record("payments", d,
                             _rand_date(rng, accident + timedelta(days=180), REFERENCE_DATE),
                             role="payee", claim_ref=claim.claim_ref,
                             amount=f"{float(claim.amount_owed) * rng.uniform(0.05, 0.3):.2f}")
        else:
            if rng.random() < 0.5:
                worker.addresses.append((
                    accident + timedelta(days=rng.randint(180, 1000)),
                    _address(rng, HOME_AREAS)))
            if rng.random() < 0.55:
                b.record("payments", worker,
                         _rand_date(rng, accident + timedelta(days=90), REFERENCE_DATE),
                         role="payee",
                         claim_ref=claim.claim_ref if rng.random() < 0.7 else "",
                         amount=f"{float(claim.amount_owed) * rng.uniform(0.2, 1.0):.2f}")
            if rng.random() < 0.05:
                # A second injury years later: the same person, a drifted identity.
                later = _rand_date(rng, accident + timedelta(days=365), REFERENCE_DATE - timedelta(days=60))
                second = b.claim(worker, later, fatal=False)
                b.record("claims", worker, later + timedelta(days=rng.randint(1, 30)),
                         role="claimant", claim_ref=second.claim_ref,
                         employer=second.employer, amount=second.amount_owed)

    return Dataset(seed=seed, persons=b.persons, claims=b.claims, records=b.records,
                   truth=b.truth, manifest=_manifest(b, seed, n_claims))


# ── Measurement ──────────────────────────────────────────────────────────────

def exact_id_baseline(records: dict) -> dict:
    """What an exact ID lookup links: records sharing an identical, non-empty ID
    number. This is the Fund's implicit current method and the bar the engine
    must beat. Returns record_id -> cluster key."""
    cluster = {}
    for rows in records.values():
        for r in rows:
            key = r["id_number"].strip()
            cluster[r["record_id"]] = f"id:{key}" if key else f"solo:{r['record_id']}"
    return cluster


def pair_recall(truth: list, cluster: dict) -> dict:
    """Of all pairs of records that truly belong to one person, how many does
    `cluster` put together, and how many pairs does it join wrongly."""
    by_person = defaultdict(list)
    for t in truth:
        by_person[t.person_id].append(t.record_id)
    true_pairs = found = 0
    for ids in by_person.values():
        for a, b in combinations(ids, 2):
            true_pairs += 1
            found += cluster[a] == cluster[b]
    person_of = {t.record_id: t.person_id for t in truth}
    by_cluster = defaultdict(list)
    for rid, key in cluster.items():
        by_cluster[key].append(rid)
    wrong = sum(person_of[a] != person_of[b]
                for ids in by_cluster.values() for a, b in combinations(ids, 2))
    return {"true_pairs": true_pairs, "found_pairs": found, "wrong_pairs": wrong,
            "recall": round(found / true_pairs, 4) if true_pairs else 1.0}


def _manifest(b: _Builder, seed: int, n_claims: int) -> dict:
    distortions = Counter(d for t in b.truth for d in t.distortions)
    owed = sum(float(c.amount_owed) for c in b.claims)
    multi = Counter(t.person_id for t in b.truth)
    baseline = pair_recall(b.truth, exact_id_baseline(b.records))
    return {
        "synthetic": True,
        "seed": seed,
        "reference_date": REFERENCE_DATE.isoformat(),
        "requested_claims": n_claims,
        "claims": len(b.claims),
        "fatal_claims": sum(c.fatal for c in b.claims),
        "persons": len(b.persons),
        "persons_with_several_records": sum(1 for n in multi.values() if n > 1),
        "records": {s: len(rows) for s, rows in b.records.items()},
        "amount_owed_total": f"{owed:.2f}",
        "distortions": dict(sorted(distortions.items())),
        "exact_id_baseline": baseline,
    }


# ── Output ───────────────────────────────────────────────────────────────────

def write(ds: Dataset, out_dir: Path) -> list:
    """Write the three source files, the oracle files and the manifest."""
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for source, rows in ds.records.items():
        path = out_dir / f"{source}.csv"
        with path.open("w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=RECORD_COLUMNS)
            w.writeheader()
            w.writerows(rows)
        written.append(path)

    path = out_dir / "ground_truth.csv"
    with path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["record_id", "person_id", "source", "distortions"])
        for t in ds.truth:
            w.writerow([t.record_id, t.person_id, t.source, ";".join(t.distortions)])
    written.append(path)

    path = out_dir / "persons.csv"
    with path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["person_id", "role", "sex", "date_of_birth", "id_type",
                    "original_id", "current_id", "current_surname",
                    "current_phone", "current_address"])
        for p in ds.persons:
            now = p.as_of(REFERENCE_DATE)
            w.writerow([p.person_id, p.role, p.sex, p.date_of_birth.isoformat(),
                        p.id_type, p.id_number or "", now["id_number"] or "",
                        now["surname"], now["phone"] or "", now["address"] or ""])
    written.append(path)

    path = out_dir / "manifest.json"
    path.write_text(json.dumps(ds.manifest, indent=2) + "\n")
    written.append(path)
    return written


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description="Generate synthetic COIDA tracing data.")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--claims", type=int, default=4000)
    parser.add_argument("--seed", type=int, default=20261005)
    args = parser.parse_args(argv)
    ds = generate(args.claims, args.seed)
    for path in write(ds, args.out):
        print(path)
    m = ds.manifest
    print(f"claims {m['claims']}, persons {m['persons']}, records {m['records']}")
    print(f"exact ID baseline links {m['exact_id_baseline']['recall']:.1%} of true same-person pairs")


if __name__ == "__main__":
    main()
