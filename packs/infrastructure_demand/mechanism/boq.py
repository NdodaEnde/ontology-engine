"""BOQ parsing for Excel (.xlsx/.xlsm), CSV and text-layer PDF.

Real BOQs are messy. This reader:
  * finds the header row anywhere in the first rows of each sheet,
  * tracks section headings (e.g. "SECTION 3: MEDIUM PRESSURE PIPELINES"),
  * joins parent clauses onto their sub-items, e.g.
        "Supply, lay and joint uPVC class 12 pipes:"
        "(a) 110 mm diameter"     -> one line item with the full text,
  * skips carried-forward / sub-total / total rows,
  * records data-quality flags (amount mismatch, rate-only, missing unit).

Text-layer PDFs (tender documents printed from Excel or Word) are rebuilt into
rows by `pdf.py` and fed through the same `parse_rows`. Scanned PDFs still need
a document-extraction (OCR) step first.
"""

from __future__ import annotations

import csv
import re
from collections.abc import Iterable, Sequence
from pathlib import Path

from .models import LineItem

HEADER_SYNONYMS: dict[str, list[str]] = {
    "item": ["item", "item no", "itemno", "no", "item ref", "ref no", "nr"],
    "pay_ref": ["payment ref", "pay ref", "payref", "payment reference", "clause", "spec ref", "ref", "reference", "specification"],
    "description": ["description", "description of work", "description of works", "particulars", "item description", "descriptions"],
    "unit": ["unit", "units", "uom", "unit of measure"],
    "quantity": ["qty", "quantity", "quant", "quantities", "estimated quantity", "est qty"],
    "rate": ["rate", "unit rate", "rates", "tendered rate"],
    "amount": ["amount", "total", "value", "total amount", "extended amount", "cost"],
}

SKIP_SHEETS = re.compile(r"summary|cover|index|notes|instruction|contents|returnable|form\b", re.I)
TOTAL_ROW = re.compile(
    r"\b(carried (forward|to)|brought forward|sub[- ]?total|total|summary|c/f|b/f|to collection|collection)\b", re.I
)
CHILD_PREFIX = re.compile(r"^\s*(\(?[a-z]{1,2}\)|\(?[ivx]{1,4}\)|\d+(\.\d+)*\s|[-–•])", re.I)
CHILD_ITEM_NO = re.compile(r"^\(?[a-z]\)?$|^\d+\.\d+\.\d+", re.I)
DIMENSION_TEXT = re.compile(r"\d+\s*(mm|m|kl|kw|kva|mpa)\b|diameter|\bdia\b|class\s*\w+", re.I)
HEADING_PREFIX = re.compile(r"^\s*(section|part|bill|schedule)\b", re.I)
BILL_END = re.compile(r"\btotal\b.*\b(section|bill|schedule)\b|\bcarried (forward )?to (the )?summary\b", re.I)
SPEC_REF = re.compile(r"SANS\s*1200|COLTO|PSL", re.I)


def _clean_header(v: object) -> str:
    s = str(v or "").strip().lower()
    s = re.sub(r"\((r|zar|rand|excl\.? vat)\)", "", s)
    s = re.sub(r"[^a-z ]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _match_header(cells: Sequence[object]) -> dict[str, int] | None:
    found: dict[str, int] = {}
    headers = [_clean_header(c) for c in cells]
    # exact matches first, so "unit rate" is claimed by rate before any prefix match
    for exact in (True, False):
        for idx, h in enumerate(headers):
            if not h or idx in found.values():
                continue
            for field, syns in HEADER_SYNONYMS.items():
                if field in found:
                    continue
                hit = h in syns if exact else any(h.startswith(s + " ") for s in syns if len(s) > 3)
                if hit:
                    found[field] = idx
                    break
    if "description" in found and ("quantity" in found or "unit" in found) and len(found) >= 3:
        return found
    return None


def parse_number(v: object) -> float | None:
    if v is None:
        return None
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip()
    if not s or s in {"-", "–", "—"}:
        return None
    s = re.sub(r"^r\s*", "", s, flags=re.I)
    s = s.replace(" ", "").replace(" ", "")
    # "1,234.50" vs "1 234,50": treat a lone comma with 1-2 trailing digits as decimal
    if re.fullmatch(r"-?\d+,\d{1,2}", s):
        s = s.replace(",", ".")
    s = s.replace(",", "")
    try:
        return float(s)
    except ValueError:
        return None


def _text(v: object) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return re.sub(r"\s+", " ", str(v)).strip()


def _is_heading(desc: str) -> bool:
    letters = re.sub(r"[^A-Za-z]", "", desc)
    if HEADING_PREFIX.match(desc):
        return True
    if letters and letters.isupper() and len(letters) >= 4:
        return True
    return bool(SPEC_REF.search(desc)) and len(desc) < 120 and not desc.endswith(":")


def parse_rows(
    rows: Iterable[Sequence[object]],
    *,
    project_id: str,
    source_file: str,
    sheet: str,
    header_scan: int = 40,
) -> list[LineItem]:
    """Parse a sheet's rows (1-based row numbers preserved) into line items."""
    rows = list(rows)
    header_idx = None
    cols: dict[str, int] = {}
    for i, r in enumerate(rows[:header_scan]):
        m = _match_header(r)
        if m:
            header_idx, cols = i, m
            break
    if header_idx is None:
        return []

    def col(r: Sequence[object], name: str) -> object:
        i = cols.get(name)
        return r[i] if i is not None and i < len(r) else None

    items: list[LineItem] = []
    # Two levels of heading: the BILL ("SECTION 3: 3.5ML VILLAGE RESERVOIR") and
    # the sub-heading under it ("FORMWORK"). Both are kept: the sub-heading
    # says what "Outside wall" is, the bill says whether it is P&G.
    bill: str | None = None
    sub: str | None = None
    section: str | None = None
    parent: str | None = None
    parent_row = -1

    for i in range(header_idx + 1, len(rows)):
        r = rows[i]
        row_no = i + 1
        desc = _text(col(r, "description"))
        unit = _text(col(r, "unit")) or None
        qty_raw = col(r, "quantity")
        qty = parse_number(qty_raw)
        rate = parse_number(col(r, "rate"))
        amount = parse_number(col(r, "amount"))
        item_no = _text(col(r, "item")) or _text(col(r, "pay_ref")) or None

        if not desc and qty is None and amount is None:
            continue
        if not desc:
            continue  # numbers without a description: usually a stray total
        if _match_header(r):
            continue  # the header repeated further down the sheet (once per printed page)

        has_numbers = qty is not None or rate is not None or amount is not None
        if TOTAL_ROW.search(desc) and qty is None and unit is None:
            if BILL_END.search(desc):
                # "TOTAL OF SECTION AAA CARRIED TO SUMMARY": that bill is over.
                # Without this, P&G context leaks onto the next bill's items
                # whenever that bill's own heading is missing or unrecognised.
                bill = sub = section = parent = None
            continue

        if not has_numbers and unit is None:
            if _is_heading(desc):
                if HEADING_PREFIX.match(desc):
                    bill, sub = desc, None
                else:
                    sub = desc
                section = " / ".join(x for x in (bill, sub) if x)
                parent = None
            elif parent is not None and parent_row == i - 1:
                parent = f"{parent} {desc}"  # multi-row parent clause
                parent_row = i
            else:
                parent, parent_row = desc, i
            continue

        flags: list[str] = []
        is_child = parent is not None and (
            CHILD_PREFIX.match(desc) is not None
            or desc[:1].islower()
            or CHILD_ITEM_NO.match(item_no or "") is not None
            or (len(desc) < 60 and DIMENSION_TEXT.search(desc) is not None)
        )
        full = f"{parent.rstrip(':').strip()}: {desc}" if is_child else desc
        if not is_child:
            parent = None

        # Text quantities such as "Sum", "Rate only", "PC"
        qty_text = _text(qty_raw).lower() if qty is None else ""
        if qty is None and (qty_text in {"sum", "ls", "lump sum", "item"} or (unit or "").lower() in {"sum", "ls", "lump sum", "item", "prov sum", "pc sum"}):
            qty = 1.0
        if qty is None and rate is not None and amount is None:
            flags.append("rate_only")
        if amount is None and qty is not None and rate is not None:
            amount = round(qty * rate, 2)
            flags.append("amount_computed")
        elif amount is not None and qty is not None and rate is not None:
            expected = qty * rate
            if abs(expected - amount) > max(1.0, 0.01 * abs(amount)):
                flags.append("amount_mismatch")
        if unit is None:
            flags.append("missing_unit")
        if amount is None and rate is None:
            flags.append("unpriced")

        items.append(
            LineItem(
                project_id=project_id,
                source_file=source_file,
                sheet=sheet,
                row=row_no,
                item_no=item_no,
                section=section,
                description=full,
                raw_description=desc,
                unit_raw=unit,
                quantity=qty,
                rate=rate,
                amount=amount,
                flags=flags,
            )
        )
    return items


def read_boq(path: str | Path, project_id: str) -> tuple[list[LineItem], list[str]]:
    """Read every BOQ sheet in a file. Returns (items, warnings)."""
    path = Path(path)
    warnings: list[str] = []
    items: list[LineItem] = []
    suffix = path.suffix.lower()

    if suffix in {".xlsx", ".xlsm"}:
        from openpyxl import load_workbook

        wb = load_workbook(path, data_only=True, read_only=True)
        for ws in wb.worksheets:
            if SKIP_SHEETS.search(ws.title):
                continue
            rows = [list(r) for r in ws.iter_rows(values_only=True)]
            got = parse_rows(rows, project_id=project_id, source_file=path.name, sheet=ws.title)
            if not got and any(any(c is not None for c in r) for r in rows):
                warnings.append(f"{path.name}!{ws.title}: no BOQ header row found; sheet skipped")
            items.extend(got)
        wb.close()
    elif suffix == ".csv":
        with path.open(newline="", encoding="utf-8-sig") as f:
            rows = list(csv.reader(f))
        items = parse_rows(rows, project_id=project_id, source_file=path.name, sheet="csv")
        if not items:
            warnings.append(f"{path.name}: no BOQ header row found")
    elif suffix == ".xls":
        warnings.append(f"{path.name}: legacy .xls not supported yet; re-save as .xlsx")
    elif suffix == ".pdf":
        from .pdf import read_pdf

        items, warnings = read_pdf(path, project_id)
    else:
        warnings.append(f"{path.name}: unsupported file type {suffix}")
    return items, warnings
