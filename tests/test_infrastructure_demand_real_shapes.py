"""Infrastructure-demand mechanism: regression pins for the shapes found in
the first real OR Tambo BOQs (Dec 2026), ported from the `ddi` prototype.

Synthetic inputs only: each test rebuilds the SHAPE that broke (a tall PDF
cell, a stale page header, a trade sub-heading) with made-up text, so no
client document is needed to run them.
"""

import pytest

from packs.infrastructure_demand.mechanism.boq import parse_rows
from packs.infrastructure_demand.mechanism.classify import classify
from packs.infrastructure_demand.mechanism.models import LineItem
from packs.infrastructure_demand.mechanism.pdf import _page_rows
from packs.infrastructure_demand.mechanism.taxonomy import load_taxonomy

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


def line(desc, unit, section=None, qty=1.0):
    return LineItem("P", "f", "S", 1, None, section, desc, desc, unit, qty, None, None)


# --- PDF table rebuilding ------------------------------------------------------

class FakePage:
    """pdfplumber's page, reduced to the one call the reader makes."""

    def __init__(self, words):
        self._words = words

    def extract_words(self, **_):
        return self._words


def w(text, x0, top, width=None):
    width = width if width is not None else 5.5 * len(text)
    return {"text": text, "x0": x0, "x1": x0 + width, "top": top, "bottom": top + 9}


def words(x0, top, text):
    out, x = [], x0
    for t in text.split():
        out.append(w(t, x, top))
        x += 5.5 * len(t) + 3
    return out


HEADER = [w("ITEM", 39, 81), w("PAYMENT", 82, 81), w("DESCRIPTION", 206, 81), w("UNIT", 346, 81),
          w("QTY", 397, 81), w("RATE", 456, 81), w("AMOUNT", 522, 81)]


def test_pdf_page_rebuilds_rows_from_word_positions():
    page = FakePage([
        *words(408, 63, "SECTION 2: SITE CLEARANCE"),
        *HEADER,
        # description text starts LEFT of the centred DESCRIPTION heading
        w("2.1.1", 26, 174), *words(133, 174, "Clear and grub route"), w("m", 352, 174),
        w("28", 392, 174, 9), w("626", 403, 174, 14),
        # a parent clause wrapped over three lines, item number centred on line 1-2
        *words(133, 258, "Remove topsoil to a depth"), w("2.2.1", 26, 261),
        *words(133, 270, "of 150 mm and stockpile"),
        w("2.2.1.1", 26, 300), *words(133, 300, "For pipelines"), w("m", 352, 300), w("500", 403, 300, 14),
        w("17", 290, 790),                                   # page-number footer
    ])
    rows, page_section = _page_rows(page)
    assert page_section == "SECTION 2: SITE CLEARANCE"
    assert [r["item"] for r in rows] == ["2.1.1", "2.2.1", "2.2.1.1"]
    assert rows[0]["description"] == "Clear and grub route"
    assert (rows[0]["unit"], rows[0]["quantity"]) == ("m", "28 626")
    assert rows[1]["description"] == "Remove topsoil to a depth of 150 mm and stockpile"
    assert not rows[1]["quantity"]


def test_pdf_prov_sum_centred_in_a_tall_cell_is_the_unit():
    page = FakePage([
        *HEADER,
        w("2.3.1", 26, 120), *words(133, 120, "Allow for location of"),
        *words(133, 130, "existing"), w("Prov", 318, 130, 18), w("Sum", 339, 130, 15),
        w("1", 402, 130), *words(133, 140, "mains and services"),
    ])
    rows, _ = _page_rows(page)
    assert len(rows) == 1
    assert rows[0]["unit"] == "Prov Sum"
    assert "Prov" not in rows[0]["description"]


# --- section structure -----------------------------------------------------------

def _parse(rows):
    head = [["Item", "Description", "Unit", "Qty"]]
    return parse_rows(head + rows, project_id="P", source_file="f", sheet="S")


def test_bill_and_sub_heading_are_both_kept_and_a_bill_total_ends_the_bill():
    items = _parse([
        [None, "SECTION 3: RESERVOIR"],
        [None, "FORMWORK"],
        ["3.1", "Outside wall", "m2", 40],
        [None, "TOTAL OF SECTION 3 CARRIED TO SUMMARY"],
        ["4.1", "Item after the bill", "No", 1],
    ])
    assert items[0].section == "SECTION 3: RESERVOIR / FORMWORK"
    assert items[1].section is None


def test_repeated_header_rows_are_not_line_items():
    items = _parse([["1.1", "Clear site", "m2", 10], ["Item", "Description", "Unit", "Qty"],
                    ["1.2", "Grub", "m2", 5]])
    assert [i.item_no for i in items] == ["1.1", "1.2"]


# --- classification rules ----------------------------------------------------------

def test_the_line_unit_outranks_the_earliest_word(tax):
    ci = classify(line("Extra-over for supplying, fixing and bedding of valves: 110 mm isolation valve", "No"), tax)
    assert ci.category == "PL.VALVE"


def test_pg_bill_restricts_categories_but_a_general_subheading_does_not(tax):
    pg = classify(line("Protection of existing dwellings along pipeline route", "Sum",
                       section="SECTION AAA: PRELIMINARY AND GENERAL"), tax)
    assert pg.category.startswith("PG.")
    trade = classify(line("DN50 wedge gate valve, flanged, PN16", "No",
                          section="SECTION CCA: HIGH-LIFT PUMPING MAIN / GENERAL"), tax)
    assert trade.category == "PL.VALVE"


def test_trade_subheading_gives_context_but_a_bill_name_does_not(tax):
    assert classify(line("Outside wall", "m2", section="SECTION 3: RESERVOIR / FORMWORK"), tax).category == "CO.FORMWORK"
    # "RESERVOIR" names the structure, not the work: no guess
    assert classify(line("Column bases", "m2", section="SECTION 5: 2 ML RESERVOIR"), tax).category is None


def test_trade_subheading_overrides_a_unit_mismatched_description(tax):
    ci = classify(line("Roof slab and inlet chambers: to unfinished faces", "m2",
                       section="SECTION 3: RESERVOIR / FORMWORK"), tax)
    assert (ci.category, ci.method) == ("CO.FORMWORK", "section_trade")


def test_pc_sum_unit_makes_a_provisional_item(tax):
    assert classify(line("Supply repair mortar as specified by Engineer", "PC Sum"), tax).category == "PROV.SUM"


@pytest.mark.parametrize("desc,unit,code", [
    ("Reinforced concrete for plinth block 30 MPa/19 mm", "m3", "CO.CONCRETE"),
    ("Percussion drilling for grouting, 0-25 m", "m", "GT.DRILL"),
    ("Pre stage curtain grouting", "t", "GT.GROUT"),
    ("Rock bolts, 12 m long 25 mm galvanised bars", "No", "GT.ANCHOR"),
    ("Front-end loader, minimum power 145 kW", "hr", "DW.PLANT"),
    ("Skilled labourer", "hr", "DW.LABOUR"),
    ("Supply, fabricate and install stainless steel cat ladder", "m", "BU.METALWORK"),
    ("Contractor's mark up on above items", "%", "PROV.MARKUP"),
    ("Earth electrode (70mm2 BCEC)", "No", "EL.EARTHING"),
    ("Services that intersect a pipe trench: O/H electrical lines", "No", "EW.SERVICES"),
])
def test_categories_added_for_real_boqs(tax, desc, unit, code):
    assert classify(line(desc, unit), tax).category == code


def test_a_percent_line_is_a_markup_never_physical_demand(tax):
    # its quantity column holds the rand base (R20 000), not 20 000 of anything
    ci = classify(line("Reservoir roof repairs: Overheads, Profit on item above", "%", qty=20000), tax)
    assert (ci.category, ci.method) == ("PROV.MARKUP", "percent_unit")


def test_bell_and_spigot_steel_pipe_with_a_dn_size_is_pipe(tax):
    ci = classify(line("5.0mm WT, Bell & Spigot, Externally Welded, DN350mm", "m", qty=100), tax)
    assert ci.category == "PL.PIPE" and ci.attributes["diameter_mm"] == 350
