"""Domain validators — the moat. Pure functions over loadable reference data, so
they are fast, hermetic, and testable without a database. Domain functions (the
action implementations) call these inside the action engine's write path."""

from .determinands import (  # noqa: F401
    DeterminandReference, DeterminandMatch, resolve_determinand, default_reference)
from .limits import (  # noqa: F401
    LimitsTable, LimitResult, validate_result, default_limits)
