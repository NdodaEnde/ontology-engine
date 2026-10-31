"""Theatre list planning: which waiting cases go into which sessions.

Step 5 of the intelligence plan ("a theatre list optimised"), with Google
OR-Tools' CP-SAT solver, as the build-or-borrow table decided: one hospital's
lists do not need a GPU (NVIDIA cuOpt is for group scale).

The solver PROPOSES; it books nothing. A planner accepts the list and each
case is booked through book_case, the governed action, so clashes, readiness
and the audit trail apply exactly as for a hand-built list.

What it decides, in this order of importance:
  1. urgency: a more urgent class is never left out for a less urgent one;
  2. waiting time: within a class, the longest waiting first;
  3. use of the session: then as many minutes as fit.
Within those, a case only goes where it fits: its minutes plus a turnover
between cases within the session's length, and only to a session of its own
surgeon when it names one.

Every number that shapes the answer (turnover minutes, how many urgency
classes there are) is the caller's, never a default here.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

from ortools.sat.python import cp_model


@dataclass(frozen=True)
class Session:
    id: str
    theatre_code: str
    starts_at: datetime
    ends_at: datetime
    surgeon: Optional[str] = None

    @property
    def minutes(self) -> int:
        return int((self.ends_at - self.starts_at).total_seconds() // 60)


@dataclass(frozen=True)
class WaitingCase:
    id: str
    minutes: int
    urgency: int                 # 1 = most urgent
    waited_days: int
    surgeon: Optional[str] = None


def plan(sessions, cases, *, turnover_minutes: int, time_limit_s: float = 10.0) -> dict:
    sessions, cases = list(sessions), list(cases)
    if turnover_minutes < 0:
        raise ValueError("turnover_minutes cannot be negative")
    model = cp_model.CpModel()

    def allowed(c, s):
        return c.minutes <= s.minutes and (not c.surgeon or not s.surgeon or c.surgeon == s.surgeon)

    x = {(c.id, s.id): model.NewBoolVar(f"x_{ci}_{si}")
         for ci, c in enumerate(cases) for si, s in enumerate(sessions) if allowed(c, s)}
    for c in cases:
        model.Add(sum(v for (cid, _), v in x.items() if cid == c.id) <= 1)
    for s in sessions:
        # n cases need n-1 turnovers: sum(minutes + turnover) <= length + turnover
        chosen = [(c, x[(c.id, s.id)]) for c in cases if (c.id, s.id) in x]
        if chosen:
            model.Add(sum((c.minutes + turnover_minutes) * v for c, v in chosen)
                      <= s.minutes + turnover_minutes)

    # Lexicographic, solved in stages rather than with weights (which overflow
    # once there are a few classes): maximise the most urgent class's cases,
    # hold that, then the next class, then total waiting, then minutes used.
    def picked(pred, value):
        return sum(value(c) * v for c in cases for (cid, _), v in x.items()
                   if cid == c.id and pred(c))

    stages = [picked(lambda c, u=u: c.urgency == u, lambda c: 1)
              for u in sorted({c.urgency for c in cases})]
    stages += [picked(lambda c: True, lambda c: c.waited_days),
               picked(lambda c: True, lambda c: c.minutes)]
    # Last, a tie-break, so the same input always gives the same list: among
    # equally good plans, cases go to the earliest-listed sessions in the
    # order they were listed (maximising the negated position).
    order = {(c.id, s.id): ci * len(sessions) + si
             for ci, c in enumerate(cases) for si, s in enumerate(sessions)}
    stages.append(-sum(order[key] * v for key, v in x.items()) if x else 0)

    # Each stage starts from the last stage's answer (a hint), and the time
    # limit is a budget shared by every stage. A stage that runs out of time
    # before improving keeps the best list found so far rather than failing.
    solver = cp_model.CpSolver()
    solver.parameters.num_workers = 8
    solver.parameters.random_seed = 7
    budget = time_limit_s / max(1, len(stages) + 1)
    best, status = None, cp_model.OPTIMAL
    for objective in stages:
        if isinstance(objective, int):                       # nothing to choose here
            continue
        model.Maximize(objective)
        if best is not None:
            model.ClearHints()
            for key, var in x.items():
                model.AddHint(var, best[key])
        solver.parameters.max_time_in_seconds = budget
        stage = solver.Solve(model)
        if stage not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            if best is None:
                return {"status": "no plan", "lists": [], "unscheduled": [c.id for c in cases]}
            status = cp_model.FEASIBLE
            break
        if stage == cp_model.FEASIBLE:
            status = cp_model.FEASIBLE
        best = {key: solver.Value(var) for key, var in x.items()}
        model.Add(objective >= int(solver.ObjectiveValue()))
    if best is None:                                        # no stages: nothing to choose
        best = {key: 0 for key in x}

    lists, placed = [], set()
    for s in sessions:
        mine = [c for c in cases if (c.id, s.id) in x and best[(c.id, s.id)]]
        mine.sort(key=lambda c: (c.urgency, -c.waited_days, -c.minutes, c.id))
        at, rows = s.starts_at, []
        for c in mine:
            rows.append({"case": c.id, "starts_at": at.isoformat(),
                         "ends_at": (at + timedelta(minutes=c.minutes)).isoformat(),
                         "minutes": c.minutes, "urgency": c.urgency})
            at += timedelta(minutes=c.minutes + turnover_minutes)
            placed.add(c.id)
        used = sum(c.minutes for c in mine)
        lists.append({"session": s.id, "theatre_code": s.theatre_code,
                      "cases": rows, "minutes_used": used, "minutes_available": s.minutes,
                      "utilisation": round(used / s.minutes, 3) if s.minutes else None})
    unscheduled = []
    for c in cases:
        if c.id in placed:
            continue
        fits = [s for s in sessions if allowed(c, s)]
        unscheduled.append({"case": c.id, "urgency": c.urgency,
                            "reason": "no session of this surgeon is long enough" if not fits
                            else "no room left after more urgent or longer-waiting cases"})
    return {"status": "optimal" if status == cp_model.OPTIMAL else "feasible",
            "turnover_minutes": turnover_minutes, "lists": lists, "unscheduled": unscheduled}
