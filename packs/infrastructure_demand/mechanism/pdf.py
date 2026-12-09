"""BOQ tables from text-layer PDFs (tender documents printed from Excel or Word).

A PDF BOQ is a table drawn as positioned words, so this module rebuilds the
table and hands its rows to `boq.parse_rows`. Section tracking, parent
clauses and number parsing then behave exactly as they do for Excel.

How the table is rebuilt, page by page:

  * **Header.** Find "DESCRIPTION" and collect the header words within a band
    around it. Headers are often split over two lines ("RATE / AMOUNT" above
    "ITEM ... QUANTITY"). A page with no UNIT and QUANTITY header is not a BOQ
    page (cover, instructions, summary) and is skipped.
  * **Columns.** The numeric columns (unit, quantity, rate, amount) come from
    the header positions. The description column does NOT: its heading is
    centred, but the text starts well to its left. Its left edge is the most
    common start position of the first word of a text line.
  * **Lines.** Words within a few points vertically are one line, because the
    item number and quantity often sit a little off the first description line.
  * **Rows.** A wrapped description continues on the next line with a small
    gap, while a new row follows a blank line or starts with an item number.
    Wrapped lines are joined, so one BOQ row becomes one parsed row.

The bill name is taken from the page header only when it changes; headings
in the body always win (see read_pdf).

Each item is referenced by page ("p12") and its row number on that page, which
is what an official can open and check.

Scanned (image-only) PDFs have no words. They produce a warning, not an empty
success.
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

from .models import LineItem

HEADER_WORDS = {
    "item": {"item"},
    "pay_ref": {"payment", "chief", "pay", "clause", "ref", "ref."},
    "description": {"description", "descriptions", "particulars"},
    "unit": {"unit", "units"},
    "quantity": {"qty", "quantity", "quantities", "qty."},
    "rate": {"rate", "rates"},
    "amount": {"amount", "total"},
}
COLUMNS = ("item", "pay_ref", "description", "unit", "quantity", "rate", "amount")
ITEM_NO = re.compile(r"^[A-Z]{0,4}\d+([.,]\d+)*[A-Za-z]?(\.\d+)*(\([a-z0-9]+\))?\.?$|^[A-Z]{1,4}\d*$|^\(?[a-z]\)$")
CURRENCY_ONLY = re.compile(r"^(R|ZAR)$", re.I)
FOOTER = re.compile(r"^(page\s*)?\d{1,4}(\s*of\s*\d{1,4})?$", re.I)
PAGE_SECTION = re.compile(r"\bSECTION\b.*", re.I)
TRAILING_UNIT = re.compile(r"\s+(Prov\.?\s*Sum|P\.?\s*C\.?\s*Sum|Lump\s*Sum|Sum)$", re.I)
# "Prov Sum" / "PC Sum" set in a tall cell lands mid-description, on whichever
# wrapped line it is vertically centred against.
MID_UNIT = re.compile(r"\s(Prov\.?\s*Sum|P\.?\s*C\.?\s*Sum)(?=\s|$)", re.I)
CHILD_START = re.compile(r"^\s*(\(?[a-z]{1,2}\)|\(?[ivx]{1,4}\)|[-–•])", re.I)
LINE_TOL = 4.0         # points: words this close vertically share a line
BAND = 14.0            # points: header words this close to DESCRIPTION belong to the header


def _lines(words):
    """Group words into lines by vertical position, with tolerance."""
    lines: list[list[dict]] = []
    for w in sorted(words, key=lambda w: (w["top"], w["x0"])):
        if lines and abs(w["top"] - lines[-1][0]["top"]) <= LINE_TOL:
            lines[-1].append(w)
        else:
            lines.append([w])
    return [sorted(ln, key=lambda w: w["x0"]) for ln in lines]


def _phrases(line, gap=5.0):
    """Merge words separated by a normal space: "28 626", "Prov Sum"."""
    out: list[dict] = []
    for w in line:
        if out and w["x0"] - out[-1]["x1"] <= gap:
            p = out[-1]
            p["text"] += " " + w["text"]
            p["x1"] = w["x1"]
        else:
            out.append({"text": w["text"], "x0": w["x0"], "x1": w["x1"], "top": w["top"]})
    return out


def _header(words):
    """Return (header_bottom, {column: (x0, x1)}) or None."""
    for d in words:
        if d["text"].strip(":").lower() not in HEADER_WORDS["description"]:
            continue
        band = [w for w in words if abs(w["top"] - d["top"]) <= BAND]
        found: dict[str, tuple[float, float]] = {}
        for w in sorted(band, key=lambda w: w["x0"]):
            t = w["text"].strip(":").lower()
            for col, names in HEADER_WORDS.items():
                if t in names and col not in found:
                    found[col] = (w["x0"], w["x1"])
                    break
        if {"unit", "quantity"} <= found.keys():
            bottom = max(w["bottom"] for w in band)
            return bottom, found
    return None


def _boundaries(found, lines):
    """Left edge of each column, in reading order."""
    unit_x0 = found["unit"][0]
    qty = found["quantity"]
    edges = {"unit": unit_x0 - 4, "quantity": (found["unit"][1] + qty[0]) / 2}
    if "rate" in found:
        edges["rate"] = (qty[1] + found["rate"][0]) / 2
        if "amount" in found:
            edges["amount"] = (found["rate"][1] + found["amount"][0]) / 2
    elif "amount" in found:
        edges["amount"] = (qty[1] + found["amount"][0]) / 2

    # Description starts where text lines start: the most common x0 of the
    # first alphabetic word on each line, left of the unit column.
    starts = Counter()
    for ln in lines:
        for w in ln:
            if w["x0"] >= edges["unit"]:
                break
            if re.match(r"[A-Za-z]{2,}", w["text"]) and not ITEM_NO.match(w["text"]):
                starts[round(w["x0"] / 2) * 2] += 1
                break
    desc_x0 = starts.most_common(1)[0][0] - 2 if starts else found["description"][0]
    edges["description"] = desc_x0
    if "pay_ref" in found and found["pay_ref"][0] < desc_x0:
        edges["pay_ref"] = (found.get("item", (0, found["pay_ref"][0]))[1] + found["pay_ref"][0]) / 2
    edges["item"] = -1
    return sorted(edges.items(), key=lambda kv: kv[1])


def _cells(line, edges):
    unit_edge = dict(edges)["unit"]
    cells = {c: [] for c in COLUMNS}
    for p in _phrases(line):
        # Text is left-aligned and numbers right-aligned: place a phrase that
        # starts left of the unit column by its start (a long description
        # never spills into "unit"), and one to the right by its centre.
        x = p["x0"] if p["x0"] < unit_edge else (p["x0"] + p["x1"]) / 2
        col = edges[0][0]
        for name, left in edges:
            if x >= left:
                col = name
        cells[col].append(p["text"])
    return {c: " ".join(v) for c, v in cells.items()}


def _page_rows(page):
    words = page.extract_words(x_tolerance=1.5, keep_blank_chars=False)
    head = _header(words)
    if head is None:
        return None, None
    bottom, found = head
    # The bill/section name often sits in the page header, above the table
    # ("SECTION AAA: PRELIMINARY AND GENERAL"), not in the body.
    page_section = None
    for ln in _lines([w for w in words if w["bottom"] < bottom - BAND]):
        m = PAGE_SECTION.search(" ".join(w["text"] for w in ln))
        if m:
            page_section = m.group(0).strip(" :")
    body = [w for w in words if w["top"] > bottom + 1]
    lines = [ln for ln in _lines(body)
             if not all(CURRENCY_ONLY.match(w["text"]) for w in ln)
             and not FOOTER.match(" ".join(w["text"] for w in ln))]
    edges = _boundaries(found, lines)
    heights = sorted(w["bottom"] - w["top"] for w in body) or [9.0]
    h = heights[len(heights) // 2]

    rows: list[dict] = []
    prev_bottom = None
    for ln in lines:
        c = _cells(ln, edges)
        top = min(w["top"] for w in ln)
        gap = top - prev_bottom if prev_bottom is not None else 99
        prev_bottom = max(w["bottom"] for w in ln)
        has_num = any(c[k] for k in ("unit", "quantity", "rate", "amount"))
        cur = rows[-1] if rows else None
        continuation = (
            cur is not None and not c["item"] and gap < 0.9 * h
            and c["description"] and not (has_num and cur["_num"])
        )
        if continuation:
            cur["description"] = f"{cur['description']} {c['description']}".strip()
            for k in ("pay_ref", "unit", "quantity", "rate", "amount"):
                if c[k] and not cur[k]:
                    cur[k] = c[k]
            cur["_num"] = cur["_num"] or has_num
        elif cur is not None and not c["description"] and not c["item"] and has_num and not cur["_num"]:
            # numbers on their own line beside a wrapped description
            for k in ("unit", "quantity", "rate", "amount"):
                cur[k] = cur[k] or c[k]
            cur["_num"] = True
        elif cur is not None and c["item"] and not c["description"] and not has_num and gap < 0.9 * h:
            cur["item"] = cur["item"] or c["item"]   # item number vertically centred in a tall cell
        elif (cur is not None and c["item"] and not cur["item"] and gap < 0.9 * h
              and (cur["_num"] or (not cur["description"].endswith(":")
                                   and not CHILD_START.match(c["description"])))):
            # A two-line cell whose item number (and quantity) sit on the
            # second line: still one row.
            cur["item"] = c["item"]
            cur["description"] = f"{cur['description']} {c['description']}".strip()
            for k in ("pay_ref", "unit", "quantity", "rate", "amount"):
                cur[k] = cur[k] or c[k]
            cur["_num"] = cur["_num"] or has_num
        else:
            rows.append({**c, "_num": has_num})
    for r in rows:
        # "Prov Sum" set wider than the unit column starts inside the description
        if r["unit"]:
            continue
        m = MID_UNIT.search(r["description"]) or TRAILING_UNIT.search(r["description"])
        if m:
            r["unit"] = m.group(1)
            r["description"] = (r["description"][:m.start()] + r["description"][m.end():]).strip()
    return rows, page_section


def read_pdf(path: str | Path, project_id: str) -> tuple[list[LineItem], list[str]]:
    import pdfplumber

    from .boq import parse_rows

    path = Path(path)
    warnings: list[str] = []
    stream: list[list[object]] = [["Item", "Payment Ref", "Description", "Unit", "Quantity", "Rate", "Amount"]]
    origin: list[tuple[str, int]] = [("", 0)]
    pages_with_text = 0
    last_page_section = None
    with pdfplumber.open(path) as pdf:
        for pn, page in enumerate(pdf.pages, start=1):
            if page.extract_words()[:1]:
                pages_with_text += 1
            rows, page_section = _page_rows(page)
            if not rows:
                continue
            # A page-header section is used only when it CHANGES: some tender
            # templates print the first bill's name on every page (one real BOQ
            # said "PRELIMINARY AND GENERAL" on its reservoir pages), and the
            # body's own bill headings must win over a stale header.
            if page_section and page_section != last_page_section:
                stream.append([None, None, page_section, None, None, None, None])
                origin.append((f"p{pn}", 0))
                last_page_section = page_section
            for i, r in enumerate(rows, start=1):
                stream.append([r[c] or None for c in COLUMNS])
                origin.append((f"p{pn}", i))
    if pages_with_text == 0:
        return [], [f"{path.name}: no text layer (scanned PDF); needs OCR / document extraction"]
    if len(stream) == 1:
        return [], [f"{path.name}: no BOQ table found on any page"]

    items = parse_rows(stream, project_id=project_id, source_file=path.name, sheet="pdf")
    for li in items:
        li.sheet, li.row = origin[li.row - 1]
    return items, warnings
