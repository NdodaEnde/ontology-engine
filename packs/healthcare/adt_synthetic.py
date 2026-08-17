"""Synthetic ADT history with planted ground truth.

Built pre-signature, so the occupancy mechanism cannot be developed against a
real feed. That is not a compromise: planted data supplies what real ADT never
can — a known answer. Real history has no independent census to check a computed
census against, so a bug that quietly loses every third transfer looks exactly
like correct output.

What is planted, and why each one is here:

  A CROSS-WARD STAY, so the claim the demo makes out loud — that a stay counts in
  every ward it touched — is a property with a test behind it rather than a
  sentence in a script.

  A SURGE WEEK where the ward touches full while the month reads comfortable.
  This is "the peaks your averages hide", and it should be a thing the model
  demonstrably finds.

  AN UNCLOSED ENCOUNTER, because one occupies a bed forever under a naive
  reading, and the policy that stops it changes the answer.

  A LATE-RECORDED EVENT, so the no-lookahead rule has something to catch.

Nothing here is fitted or tuned. The generator makes a history; the mechanism
must reproduce facts that are true of it by construction.
"""

import random
from datetime import datetime, timedelta

from .occupancy import ADMIT, DISCHARGE, TRANSFER, AdtEvent

WARDS = ("SURG3", "ICU", "MED1")


def _event(encounter, kind, ward, when, *, recorded=None, admission_type=None,
           discipline=None):
    return AdtEvent(encounter=encounter, kind=kind, ward=ward, occurred_at=when,
                    recorded_at=recorded or when,
                    admission_type=admission_type, discipline=discipline)


def generate(*, seed: int = 5, start: datetime = datetime(2025, 1, 6),
             weeks: int = 52, base_admissions_per_day: int = 3,
             surge_week: int = 20, surge_multiplier: int = 4,
             mean_stay_hours: int = 72):
    """A year of ADT for three wards, plus the facts planted into it.

    Returns (events, truth). `truth` states what the mechanism must recover, so a
    failing test names a real regression rather than a disagreement about what
    the data meant.
    """
    rng = random.Random(seed)
    events = []
    counter = 0
    surge_admissions = 0

    for week in range(weeks):
        per_day = base_admissions_per_day
        if week == surge_week:
            per_day *= surge_multiplier
        for day in range(7):
            for _ in range(per_day):
                counter += 1
                encounter = f"E{counter:05d}"
                # Arrivals cluster in the afternoon and evening, as they do in
                # reality; a flat hourly rate would erase the pattern the
                # arrival analysis exists to find.
                hour = rng.choice([9, 11, 14, 15, 16, 18, 19, 20, 21, 22])
                admitted = start + timedelta(weeks=week, days=day, hours=hour)
                ward = rng.choice(WARDS)
                admission_type = "emergency" if rng.random() < 0.7 else "elective"
                events.append(_event(encounter, ADMIT, ward, admitted,
                                     admission_type=admission_type,
                                     discipline="general"))
                stay = max(6, int(rng.gauss(mean_stay_hours, mean_stay_hours / 3)))
                events.append(_event(encounter, DISCHARGE, None,
                                     admitted + timedelta(hours=stay)))
                if week == surge_week:
                    surge_admissions += 1

    # --- planted: one stay that crosses three wards -------------------------
    crosser = "E-CROSS"
    t0 = start + timedelta(weeks=2, hours=8)
    events += [
        _event(crosser, ADMIT, "SURG3", t0, admission_type="emergency"),
        _event(crosser, TRANSFER, "ICU", t0 + timedelta(hours=12)),
        _event(crosser, TRANSFER, "MED1", t0 + timedelta(hours=36)),
        _event(crosser, DISCHARGE, None, t0 + timedelta(hours=60)),
    ]

    # --- planted: an encounter that never closes ----------------------------
    ghost = "E-UNCLOSED"
    ghost_at = start + timedelta(weeks=3)
    events.append(_event(ghost, ADMIT, "ICU", ghost_at, admission_type="emergency"))

    # --- planted: an admission recorded three weeks after it happened -------
    late = "E-LATE"
    late_at = start + timedelta(weeks=10)
    events += [
        _event(late, ADMIT, "MED1", late_at,
               recorded=late_at + timedelta(weeks=3), admission_type="elective"),
        _event(late, DISCHARGE, None, late_at + timedelta(hours=48),
               recorded=late_at + timedelta(weeks=3)),
    ]

    truth = {
        "wards": WARDS,
        "crosser": {"encounter": crosser,
                    "wards": ("SURG3", "ICU", "MED1"),
                    "segments": 3,
                    "hours": (12, 24, 24),
                    "admitted_at": t0},
        "unclosed": {"encounter": ghost, "ward": "ICU", "admitted_at": ghost_at,
                     "count": 1},
        "late": {"encounter": late, "occurred_at": late_at,
                 "recorded_at": late_at + timedelta(weeks=3)},
        "surge": {"week": surge_week, "starts_at": start + timedelta(weeks=surge_week),
                  "multiplier": surge_multiplier, "admissions": surge_admissions},
        "start": start,
        "end": start + timedelta(weeks=weeks),
    }
    return events, truth
