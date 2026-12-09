"""The demand register, assembled from what the database holds now.

Pure: it takes plain rows (projects, BOQ lines joined to their current
classification, funding allocations) and returns plain dicts. The console's
/demand routes read those rows as the caller and hand them here, so a role
that cannot see a project never has it in its register.

Three rules shape the output:

  * **Stages are never summed.** An awarded contract and a planned project
    are different claims about the future. Every quantity is kept per stage;
    the page stacks them and labels each layer, and nothing here adds a
    planned rand to an awarded one.
  * **No dates, no phasing.** A project with no start or end date cannot be
    put in a quarter. Its lines still count as classified, but it appears in
    `warnings`, not in the quarters.
  * **What a person decided is what counts.** A confirmed or overridden
    classification is used as is; the rules' guess is used only where nobody
    has decided.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date

from .classify import extract_attributes
from .derive import derive
from .models import ClassifiedItem, LineItem, Stage
from .phasing import quarter_shares
from .taxonomy import Taxonomy

VAT_RATE = 0.15
STAGE_ORDER = tuple(s.value for s in Stage)
# Budget check tolerance: within 5% either way is "aligned".
TOLERANCE = 0.05


def _date(v) -> date | None:
    if v is None or isinstance(v, date):
        return v
    return date.fromisoformat(str(v)[:10])


def _num(v) -> float | None:
    return float(v) if v is not None else None


def _classified(row: dict, tax: Taxonomy) -> ClassifiedItem:
    """A ClassifiedItem rebuilt from a stored line + classification row."""
    line = LineItem(
        project_id=row["project_ref"], source_file=row.get("file_name") or row["file_sha256"],
        sheet=row["sheet"], row=row["row_number"], item_no=row.get("item_no"),
        section=row.get("section"), description=row["description"],
        raw_description=row.get("raw_description") or "", unit_raw=row.get("unit_raw"),
        quantity=_num(row.get("line_quantity")), rate=_num(row.get("rate")),
        amount=_num(row.get("amount")), flags=list(row.get("line_flags") or []),
    )
    code = row.get("category_code")
    cat = tax.by_code(code) if code else None
    attrs = dict(row.get("attributes") or {})
    if cat and not attrs:
        attrs = extract_attributes(line.description, cat.attributes)
    return ClassifiedItem(
        line=line, category=code, category_name=row.get("category_name"),
        work_type=cat.work_type if cat else None, unit=row.get("unit"),
        quantity=_num(row.get("quantity")), confidence=float(row.get("confidence") or 0.0),
        method=row.get("method") or "unclassified", attributes=attrs,
    )


def build_register(projects: list[dict], lines: list[dict], allocations: list[dict],
                   tax: Taxonomy) -> dict:
    """projects: idm_project rows (+ municipality_name).
    lines: idm_boq_line rows of CURRENT documents, each with project_ref, the
    line's own quantity as line_quantity and flags as line_flags, and the
    classification's columns (category_code ... status, needs_review), or
    None in them where the line has not been classified yet.
    allocations: idm_funding_allocation rows."""
    by_ref = {p["project_ref"]: p for p in projects}
    warnings: list[str] = []
    res = defaultdict(lambda: defaultdict(float))        # (type, name, unit) -> (stage, fy, q) -> qty
    res_lines = defaultdict(int)
    spend = defaultdict(lambda: defaultdict(float))      # spend_type -> stage -> rand
    phased_value = defaultdict(lambda: defaultdict(float))  # project_ref -> fy -> rand excl VAT
    boq_value = defaultdict(float)
    n_lines = n_classified = n_review = 0
    lines_by_project = defaultdict(int)
    undated = set()

    for row in lines:
        p = by_ref.get(row["project_ref"])
        if p is None:
            continue
        n_lines += 1
        lines_by_project[p["project_ref"]] += 1
        if row.get("category_code"):
            n_classified += 1
        if row.get("needs_review") or row.get("status") is None:
            n_review += 1
        ci = _classified(row, tax)
        if ci.line.amount:
            boq_value[p["project_ref"]] += ci.line.amount
        start, end = _date(p.get("start_date")), _date(p.get("end_date"))
        if start is None or end is None or end < start:
            undated.add(p["project_ref"])
            continue
        stage = p["stage"]
        cat = tax.by_code(ci.category) if ci.category else None
        shares = quarter_shares(start, end, cat.phase if cat else (0.0, 1.0),
                                cat.curve if cat else "s")
        demand, spends = derive(ci, tax)
        for d in demand:
            key = (d.resource_type, d.resource, d.unit)
            res_lines[key] += 1
            for fy, q, s in shares:
                res[key][(stage, fy, q)] += d.quantity * s
        for sp in spends:
            spend[sp.spend_type][stage] += sp.value
            for fy, _q, s in shares:
                phased_value[p["project_ref"]][fy] += sp.value * s

    for ref in sorted(undated):
        warnings.append(f"{ref}: no start and end date, so its demand is not phased into quarters")
    for p in projects:
        if not lines_by_project.get(p["project_ref"]):
            warnings.append(f"{p['project_ref']}: no BOQ lines; demand not estimated")

    quarters = sorted({(fy, q) for cells in res.values() for (_s, fy, q) in cells})
    stages_present = [s for s in STAGE_ORDER if any(s == k[0] for c in res.values() for k in c)]
    resources = []
    for (rtype, name, unit), cells in res.items():
        by_stage = {s: [round(cells.get((s, fy, q), 0.0), 3) for fy, q in quarters]
                    for s in stages_present}
        by_stage = {s: v for s, v in by_stage.items() if any(v)}
        if not by_stage:
            continue
        resources.append({
            "type": rtype, "resource": name, "unit": unit,
            "lines": res_lines[(rtype, name, unit)],
            "by_stage": by_stage,
            "stage_totals": {s: round(sum(v), 3) for s, v in by_stage.items()},
        })
    # Most-used first: a count of lines is comparable across units, a sum of
    # metres and bags is not.
    resources.sort(key=lambda r: (-r["lines"], r["resource"]))

    budget = []
    alloc = defaultdict(dict)
    for a in allocations:
        alloc[a["project_ref"]][a["financial_year"]] = alloc[a["project_ref"]].get(
            a["financial_year"], 0.0) + float(a["amount"])
    for p in projects:
        ref = p["project_ref"]
        has_boq = bool(lines_by_project.get(ref))
        for fy in sorted(set(phased_value.get(ref, {})) | set(alloc.get(ref, {}))):
            cost = phased_value[ref].get(fy, 0.0) * (1 + VAT_RATE) if has_boq else None
            a = alloc[ref].get(fy)
            if not has_boq:
                status = "no_boq"
            elif a is None:
                status = "no_allocation"
            elif a < cost * (1 - TOLERANCE):
                status = "short"
            elif a > cost * (1 + TOLERANCE):
                status = "spare"
            else:
                status = "aligned"
            budget.append({
                "project_ref": ref, "project_name": p["name"], "financial_year": fy,
                "boq_cost_incl_vat": round(cost, 2) if cost is not None else None,
                "allocation": a,
                "variance": round(a - cost, 2) if a is not None and cost is not None else None,
                "status": status,
            })

    municipalities = defaultdict(list)
    for p in projects:
        municipalities[p.get("municipality_name") or "No municipality recorded"].append({
            "project_ref": p["project_ref"], "name": p["name"], "stage": p["stage"],
            "lines": lines_by_project.get(p["project_ref"], 0),
            "boq_value_excl_vat": round(boq_value.get(p["project_ref"], 0.0), 2),
        })

    value_by_stage = defaultdict(float)
    for ref, v in boq_value.items():
        value_by_stage[by_ref[ref]["stage"]] += v

    return {
        "taxonomy_version": tax.version,
        "summary": {
            "projects": len(projects),
            "projects_with_boq": sum(1 for p in projects if lines_by_project.get(p["project_ref"])),
            "lines": n_lines,
            "classified_share": round(n_classified / n_lines, 4) if n_lines else None,
            "review": n_review,
            "boq_value_by_stage": {s: round(v, 2) for s, v in sorted(
                value_by_stage.items(), key=lambda kv: STAGE_ORDER.index(kv[0]))},
            "budget_short": sum(1 for b in budget if b["status"] == "short"),
        },
        "quarters": [f"{fy} Q{q}" for fy, q in quarters],
        "stages": stages_present,
        "resources": resources,
        "spend": {t: {s: round(v, 2) for s, v in by.items()} for t, by in spend.items()},
        "budget": budget,
        "municipalities": [{"name": k, "projects": v} for k, v in sorted(municipalities.items())],
        "warnings": warnings,
    }
