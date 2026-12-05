"""Core data model.

Every number the pipeline produces must trace back to a source line item
(file, sheet, row). That provenance is what makes the intelligence credible
to infrastructure officials, so it is carried on every record.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum


class Stage(StrEnum):
    """Where a project's demand sits in the funding/procurement pipeline.

    MTEF allocations are budget ceilings, not confirmed procurement, so demand
    is always reported per stage and never silently summed across stages.
    """

    PLANNED = "planned"  # in IDP / One Plan, not yet funded
    APPROVED = "approved"  # funded in MTEF
    TENDERED = "tendered"  # advertised
    AWARDED = "awarded"  # contract awarded
    ACTUAL = "actual"  # expenditure incurred


class BoqStatus(StrEnum):
    """What kind of BOQ the quantities come from."""

    ENGINEERS_ESTIMATE = "engineers_estimate"
    PRICED_TENDER = "priced_tender"
    AWARDED_CONTRACT = "awarded_contract"
    REFERENCE_PROFILE = "reference_profile"  # estimated from a project-type profile, no BOQ


@dataclass
class Project:
    id: str
    name: str
    municipality: str
    project_type: str
    stage: Stage
    start: date
    end: date
    boq_files: list[str] = field(default_factory=list)
    boq_status: BoqStatus = BoqStatus.ENGINEERS_ESTIMATE
    district: str = ""
    ward: str | None = None
    implementing_agent: str | None = None
    funding_source: str | None = None
    mtef_budget: dict[str, float] = field(default_factory=dict)  # FY label -> Rand


@dataclass
class LineItem:
    """A single priced row extracted from a BOQ, exactly as found."""

    project_id: str
    source_file: str
    sheet: str
    row: int
    item_no: str | None
    section: str | None
    description: str  # full description incl. parent clause text
    raw_description: str  # the row's own text only
    unit_raw: str | None
    quantity: float | None
    rate: float | None
    amount: float | None
    flags: list[str] = field(default_factory=list)

    @property
    def ref(self) -> str:
        return f"{self.source_file}!{self.sheet}:R{self.row}"


@dataclass
class ClassifiedItem:
    line: LineItem
    category: str | None  # taxonomy code, None = unclassified
    category_name: str | None
    work_type: str | None  # materials | services | plant | labour | composite
    unit: str | None  # canonical unit
    quantity: float | None  # in canonical unit
    confidence: float
    method: str  # how it was classified, for audit
    attributes: dict[str, str | float] = field(default_factory=dict)
    flags: list[str] = field(default_factory=list)


@dataclass
class ResourceDemand:
    """A resource requirement derived from one classified line item.

    quantity is the full requirement over the project; phasing spreads it.
    """

    project_id: str
    line_ref: str
    category: str
    resource_type: str  # material | service | plant | skill | works
    resource: str  # canonical resource name, e.g. "Cement (50kg bag)"
    unit: str
    quantity: float
    value: float | None  # Rand; only where directly attributable
    confidence: float
    basis: str  # "direct" or the coefficient used, for audit
