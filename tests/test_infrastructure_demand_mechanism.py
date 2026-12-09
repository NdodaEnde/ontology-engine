"""Infrastructure-demand mechanism: units, BOQ parsing, classification,
resource derivation and phasing.

No database: this is the pack's pure logic, ported from the standalone
prototype. The cases are the ones that broke on real-shaped BOQs — a bare
`no` read as boolean by YAML, "Prefabricated" matching "fabric", a pipe
clause swallowing the standalone item after it — so each is a regression pin.
"""

from datetime import date

import pytest

from packs.infrastructure_demand.mechanism.classify import classify, extract_attributes
from packs.infrastructure_demand.mechanism.derive import derive
from packs.infrastructure_demand.mechanism.boq import parse_number, parse_rows
from packs.infrastructure_demand.mechanism.models import LineItem
from packs.infrastructure_demand.mechanism.phasing import fy_label, fy_quarter, quarter_shares
from packs.infrastructure_demand.mechanism.taxonomy import load_taxonomy
from packs.infrastructure_demand.mechanism.units import normalise_unit

pytestmark = pytest.mark.nodb


@pytest.fixture(scope="session", autouse=True)
def schema():
    yield


@pytest.fixture(autouse=True)
def clean():
    yield


@pytest.fixture(scope="module")
def tax():
    return load_taxonomy()


def line(desc, unit, qty=10.0, rate=100.0, section=None):
    return LineItem("P1", "f.xlsx", "S", 1, None, section, desc, desc, unit, qty, rate,
                    qty * rate if qty is not None and rate is not None else None)


# ------------------------------------------------------------------- units

@pytest.mark.parametrize("raw,unit,factor", [
    ("m³", "m3", 1), ("cu.m", "m3", 1), ("M3", "m3", 1), ("m²", "m2", 1), ("No.", "no", 1),
    ("each", "no", 1), ("km", "m", 1000), ("kg", "t", 0.001), ("Prov Sum", "sum", 1), ("m3.km", "km.l", 1),
])
def test_units(raw, unit, factor):
    nu = normalise_unit(raw)
    assert (nu.unit, nu.factor) == (unit, factor)


def test_taxonomy_is_versioned(tax):
    # Classifications are keyed by taxonomy version; an unversioned file
    # would make "re-run under the new rules" impossible to tell apart.
    assert tax.version


def test_unknown_unit():
    assert not normalise_unit("bananas").known


def test_yaml_no_unit_is_not_boolean(tax):
    # YAML 1.1 turns a bare `no` into False; the loader must undo that
    assert "no" in tax.by_code("PL.VALVE").units


# ------------------------------------------------------------------ ingest

def test_parse_number():
    assert parse_number("R 1 234.50") == 1234.5
    assert parse_number("1,234.50") == 1234.5
    assert parse_number("12,5") == 12.5
    assert parse_number("-") is None
    assert parse_number("Sum") is None


def test_parse_rows_structure():
    rows = [
        ["SYNTHETIC SAMPLE"],
        ["Some project title"],
        [],
        ["Item", "Description", "Unit", "Qty", "Unit Rate", "Amount (R)"],
        [None, "SECTION 4: MEDIUM PRESSURE PIPELINES (SANS 1200 L)"],
        [None, "Supply, lay and joint uPVC Class 12 pipes:"],
        ["4.1(a)", "(a) 110 mm diameter", "m", 100, 200, 20000],
        ["4.1(b)", "(b) 75 mm diameter", "m", 50, 100, 9000],  # mismatch: 5000 expected
        ["4.2", "Establishment of facilities on site", "Sum", "Sum", 50000, 50000],
        [None, "Carried forward to summary", None, None, None, 79000],
    ]
    items = parse_rows(rows, project_id="P", source_file="f.xlsx", sheet="S")
    assert len(items) == 3
    a, b, c = items
    assert a.description.startswith("Supply, lay and joint uPVC Class 12 pipes: (a) 110 mm")
    assert a.section.startswith("SECTION 4")
    assert a.rate == 200  # "Unit Rate" mapped to rate, not unit
    assert a.unit_raw == "m"
    assert a.row == 7
    assert "amount_mismatch" in b.flags
    assert c.quantity == 1.0 and c.amount == 50000
    assert not c.description.startswith("Supply")  # standalone item not joined to the pipe clause


def test_no_header_returns_nothing():
    assert parse_rows([["a", "b"], [1, 2]], project_id="P", source_file="f", sheet="S") == []


# ------------------------------------------------------------ classification

@pytest.mark.parametrize("desc,unit,code", [
    ("Clear site and grub along pipeline route", "m2", "SC.CLEAR"),
    ("Excavate in all materials for trenches, backfill, compact: (a) Depth 0 to 1.0 m", "m3", "EW.TRENCH"),
    ("Backfill trenches with selected material", "m3", "EW.BACKFILL"),
    ("Extra-over item 3.1 for excavation in hard rock", "m3", "EW.ROCK"),
    ("Cut to fill", "m3", "EW.BULK"),
    ("Supply, lay, joint and test uPVC Class 12 pipes complete with couplings: (a) 160 mm diameter", "m", "PL.PIPE"),
    ("Supply and install valves complete: (b) 50 mm air valve", "No", "PL.VALVE"),
    ("Valve chambers complete as per drawing", "No", "PL.CHAMBER"),
    ("Concrete thrust blocks (15 MPa)", "No", "PL.THRUST"),
    ("Concrete 25 MPa in tank stand foundations", "m3", "CO.CONCRETE"),
    ("Prefabricated timber roof trusses spanning 7.5 m", "No", "BU.TIMBER"),
    ("Ref 193 fabric reinforcement in surface beds", "m2", "CO.MESH"),
    ("Three coats acrylic paint on plastered walls", "m2", "BU.PAINT"),
    ("Precast concrete pipe culverts Class 75D: (a) 600 mm diameter", "m", "RD.CULVERT"),
    ("Natural gravel wearing course (G5) 150 mm thick", "m3", "RD.GRAVEL"),
    ("Security fencing 2.4 m high palisade", "m", "BU.FENCING"),
    ("Diamond mesh fencing", "m", "BU.FENCING"),
    ("Provisional sum for training of local labour", "Prov Sum", "PROV.SUM"),
    ("100 mm dia downpipes", "m", "BU.ROOFACC"),
    ("Concrete paving blocks to walkways", "m2", "BU.PAVING"),
])
def test_classification(tax, desc, unit, code):
    ci = classify(line(desc, unit), tax)
    assert ci.category == code, (desc, ci.category, ci.flags)


def test_unclassified_goes_to_review(tax):
    ci = classify(line("Exhumation and reburial of graves", "No"), tax)
    assert ci.category is None and ci.confidence == 0


def test_unit_mismatch_lowers_confidence(tax):
    ci = classify(line("High tensile steel reinforcement", "m2"), tax)
    assert ci.category == "CO.REBAR" and ci.confidence < 0.6


def test_attributes():
    a = extract_attributes("Supply HDPE PE100 PN12.5 pipes: (a) 50 mm dia", ["diameter_mm", "pipe_material", "pipe_class"])
    assert a == {"diameter_mm": 50, "pipe_material": "HDPE", "pipe_class": "PN12.5"}
    assert extract_attributes("uPVC class 9 110mm", ["pipe_material"])["pipe_material"] == "uPVC"
    assert extract_attributes("25 MPa/19 mm concrete", ["concrete_mpa"]) == {"concrete_mpa": 25}
    assert extract_attributes("One brick wall", ["wall_thickness"]) == {"wall_thickness": "one_brick"}


# -------------------------------------------------------------- derivation

def _res(demand, name):
    return next(d for d in demand if d.resource == name)


def test_concrete_derivation(tax):
    ci = classify(line("25 MPa concrete in footings", "m3", qty=10), tax)
    demand, spend = derive(ci, tax)
    assert _res(demand, "Cement (50kg bag)").quantity == pytest.approx(70)
    assert _res(demand, "Concrete sand").quantity == pytest.approx(6.5)
    assert sum(s.value for s in spend) == pytest.approx(1000)


def test_concrete_without_grade_uses_default_with_lower_confidence(tax):
    ci = classify(line("Mass concrete in foundations", "m3", qty=10), tax)
    demand, _ = derive(ci, tax)
    cement = _res(demand, "Cement (50kg bag)")
    assert cement.quantity == pytest.approx(70)
    assert cement.basis.startswith("coefficient_default")
    assert cement.confidence < 0.6


def test_brick_derivation(tax):
    ci = classify(line("One brick external walls", "m2", qty=10), tax)
    demand, _ = derive(ci, tax)
    assert _res(demand, "Bricks").quantity == pytest.approx(1040)


def test_pipe_resource_name(tax):
    ci = classify(line("Supply and lay uPVC Class 12 pipes: (b) 110 mm diameter", "m", qty=500), tax)
    demand, _ = derive(ci, tax)
    assert _res(demand, "uPVC pipe Ø110mm Class 12").quantity == 500


def test_km_converted_to_m(tax):
    ci = classify(line("Supply and lay HDPE pipe 63 mm", "km", qty=2.5, rate=50000), tax)
    assert ci.unit == "m" and ci.quantity == 2500


def test_service_carries_value(tax):
    ci = classify(line("Site security (24 hour)", "month", qty=12, rate=25000), tax)
    demand, _ = derive(ci, tax)
    assert demand[0].resource_type == "service" and demand[0].value == 300000


# ----------------------------------------------------------------- phasing

def test_fy():
    assert fy_label(date(2027, 6, 30)) == "2026/27"
    assert fy_label(date(2027, 7, 1)) == "2027/28"
    assert fy_quarter(date(2027, 7, 1)) == 1
    assert fy_quarter(date(2028, 1, 1)) == 3
    assert fy_quarter(date(2028, 6, 1)) == 4


@pytest.mark.parametrize("window,curve", [((0, 1), "s"), ((0.2, 0.6), "s"), ((0.9, 1.0), "linear"), ((0, 0.01), "s")])
def test_shares_sum_to_one(window, curve):
    shares = quarter_shares(date(2027, 3, 1), date(2029, 2, 28), window, curve)
    assert sum(s for *_, s in shares) == pytest.approx(1.0)


def test_window_limits_timing():
    early = quarter_shares(date(2027, 7, 1), date(2028, 6, 30), (0.0, 0.25), "linear")
    assert {(fy, q) for fy, q, _ in early} == {("2027/28", 1)}
