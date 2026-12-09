"""The `boq_workbook` ingest adapter — a district's project register and BOQ
workbooks, as flat records.

Registered by name from the pack (core's adapter registry is name-keyed, so no
core change): an adapter's only job is to yield flat dicts, and everything
after that — mapping, coercion, natural-key upsert, links, provenance,
rejects, dry-run — is the shared pipeline. What makes BOQs need their OWN
adapter is that a BOQ is not a table: the header sits somewhere in the first
rows, section headings and parent clauses are rows without quantities, and
sub-items only mean something joined to the clause above them. That parsing
lives in `mechanism/boq.py` (and `mechanism/pdf.py`, which rebuilds the table
of a text-layer PDF BOQ from word positions); this module turns its output
into feed records. A PDF line's sheet is its page ("p12").

config (the deployment's, stored on source_system):

    {
      "projects":  "/path/to/project_register.csv",       # .csv or .xlsx, one row per project
      "documents": [
        {"path": "/path/to/boq.xlsx", "project_ref": "ORT-W-001",  # .xlsx, .csv or text-layer .pdf
         "boq_status": "engineers_estimate",               # optional
         "doc_status": "current",                          # optional, default current
         "received_at": "2026-12-08T09:00:00"}             # optional
      ]
    }

Feeds: `projects`, `documents`, `lines` — sync in that order.
"""

from __future__ import annotations

import csv
import datetime
import hashlib
import pathlib
from collections.abc import Iterable

from ontology_engine.errors import OntologyEngineError
from ontology_engine.ingest.adapters import register_adapter

from .mechanism.boq import read_boq


class BoqSourceError(OntologyEngineError):
    """The deployment's intake config points at something unreadable. Raised
    before any record is yielded, so a run never half-reads an intake."""


def file_sha256(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _cell(v):
    # Excel hands dates back as datetimes; the register's date columns are dates.
    if isinstance(v, datetime.datetime):
        return v.date().isoformat() if v.time() == datetime.time() else v.isoformat()
    if isinstance(v, datetime.date):
        return v.isoformat()
    return v


def _read_table(path: pathlib.Path) -> Iterable[dict]:
    """A plain one-header table (the project register), .csv or .xlsx."""
    if path.suffix.lower() == ".csv":
        with path.open(newline="", encoding="utf-8-sig") as f:
            yield from csv.DictReader(f)
        return
    if path.suffix.lower() in {".xlsx", ".xlsm"}:
        from openpyxl import load_workbook
        wb = load_workbook(path, data_only=True, read_only=True)
        try:
            rows = wb.worksheets[0].iter_rows(values_only=True)
            header = [str(h).strip() if h is not None else "" for h in next(rows, [])]
            for r in rows:
                if all(c is None for c in r):
                    continue
                yield {h: _cell(v) for h, v in zip(header, r) if h}
        finally:
            wb.close()
        return
    raise BoqSourceError(f"project register must be .csv or .xlsx, not {path.suffix!r}")


def _documents(config) -> list[dict]:
    docs = config.get("documents") or []
    out = []
    for d in docs:
        path = pathlib.Path(d["path"])
        if not path.is_file():
            raise BoqSourceError(f"BOQ file not found: {path}")
        out.append({**d, "_path": path, "_sha": file_sha256(path)})
    return out


@register_adapter("boq_workbook")
class BoqWorkbookAdapter:
    def read(self, config, feed):
        if feed == "projects":
            path = pathlib.Path(config["projects"])
            if not path.is_file():
                raise BoqSourceError(f"project register not found: {path}")
            yield from _read_table(path)
        elif feed == "documents":
            for d in _documents(config):
                yield {
                    "FileSha256": d["_sha"],
                    "ProjectRef": d["project_ref"],
                    "FileName": d["_path"].name,
                    "BoqStatus": d.get("boq_status"),
                    "DocStatus": d.get("doc_status", "current"),
                    "ReceivedAt": d.get("received_at"),
                }
        elif feed == "lines":
            for d in _documents(config):
                items, _warnings = read_boq(d["_path"], d["project_ref"])
                # Parser warnings (an unreadable sheet, a scanned PDF) are not records;
                # a BOQ that yields NO lines surfaces in the dry-run counts.
                for li in items:
                    yield {
                        "FileSha256": d["_sha"],
                        "Sheet": li.sheet,
                        "Row": li.row,
                        "ItemNo": li.item_no,
                        "Section": li.section,
                        "Description": li.description,
                        "RawDescription": li.raw_description,
                        "Unit": li.unit_raw,
                        "Quantity": li.quantity,
                        "Rate": li.rate,
                        "Amount": li.amount,
                        "Flags": li.flags,
                    }
        else:
            raise BoqSourceError(f"boq_workbook has no feed {feed!r} "
                                 "(have: projects, documents, lines)")
