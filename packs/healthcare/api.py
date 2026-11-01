"""The healthcare pack's HTTP surface (mounted when OE_PACKS names packs.healthcare.api)."""

from . import insights  # noqa: F401 - registers /insights
from . import twin  # noqa: F401 - registers /twin
