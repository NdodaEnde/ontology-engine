"""Domain validators — the moat. Pure functions over loadable reference data, so
they are fast, hermetic, and testable without a database. Domain functions (the
action implementations) call these inside the action engine's write path."""

from .sa_id import SAIDResult, validate_sa_id  # noqa: F401
from .nappi import NappiReference, NappiMatch, resolve_nappi, default_reference  # noqa: F401
from .icd10 import ICD10Result, MITTable, validate_diagnosis, default_mit  # noqa: F401
