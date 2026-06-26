"""Schema generator — reads the registry, reconciles each tenant database to the
desired state, emits inspectable SQL, and rolls the change across the fleet.

Design: DECLARATIVE / state-based. Desired state comes from the registry; actual
state comes from introspection; the generator emits the delta. A re-run against
an unchanged registry produces an empty diff — so idempotency and resumability
are inherent, not bolted on with version counters.

Risk posture mirrors the action engine: every change is classified
safe / needs_backfill / destructive, and the dangerous classes are gated behind
explicit approval before anything touches a client's database.
"""

from .model import Change, ColumnDef, Risk, TableDef  # noqa: F401
from .plan import Plan, apply_plan, build_plan  # noqa: F401
from .fleet import FleetOutcome, apply_fleet  # noqa: F401
from .errors import BackfillRequired, DestructiveChangeBlocked  # noqa: F401
