"""Fleet rollout — the part database-per-client makes unavoidable.

A registry change must reach every tenant database. The rules that cannot be got
wrong:
  * DETERMINISTIC ORDER — tenants are migrated in a fixed (sorted) order, so a
    run is reproducible and a failure is always at a known point.
  * HALT ON FIRST FAILURE — the moment one tenant fails, stop. Never press on
    and leave a half-migrated fleet in mixed states.
  * PER-TENANT ATOMICITY — each tenant's delta is one transaction (see
    plan.apply_plan), so a failed tenant rolls back whole.

Each tenant is a separate connection target (DSN). The generator reads that
tenant's own registry as desired state and reconciles that tenant's own schema.
"""

from dataclasses import dataclass, field

import psycopg

from .plan import Plan, apply_plan, build_plan


@dataclass
class TenantResult:
    target: str
    status: str          # "ok" | "noop" | "failed" | "skipped"
    risk_max: str = ""
    error: str = ""


@dataclass
class FleetOutcome:
    results: list = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return all(r.status in ("ok", "noop") for r in self.results)

    @property
    def failed_target(self):
        for r in self.results:
            if r.status == "failed":
                return r.target
        return None


def apply_fleet(targets, *, allow_destructive=False, allow_backfill=False,
                connect=None) -> FleetOutcome:
    """Apply pending schema changes across all tenant DSNs in deterministic
    order, halting on the first failure. `connect` is injectable for testing."""
    connect = connect or (lambda dsn: psycopg.connect(dsn, autocommit=True))
    outcome = FleetOutcome()

    ordered = sorted(targets)
    halted = False
    for dsn in ordered:
        if halted:
            outcome.results.append(TenantResult(target=dsn, status="skipped"))
            continue
        conn = connect(dsn)
        try:
            plan = build_plan(conn)
            if plan.is_noop:
                outcome.results.append(TenantResult(target=dsn, status="noop"))
            else:
                apply_plan(conn, plan,
                           allow_destructive=allow_destructive,
                           allow_backfill=allow_backfill)
                outcome.results.append(
                    TenantResult(target=dsn, status="ok", risk_max=plan.risk_max.value)
                )
        except Exception as e:  # noqa: BLE001 — any failure halts the fleet
            outcome.results.append(
                TenantResult(target=dsn, status="failed", error=f"{type(e).__name__}: {e}")
            )
            halted = True  # do NOT continue to remaining tenants
        finally:
            conn.close()
    return outcome
