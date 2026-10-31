"""Ingest — how the ontology reads the client's existing systems.

Core is pure mechanism here as everywhere: it ships the pipeline and the adapter
contract, and learns about a specific system only through registry rows
(source_system + source_mapping) that a pack or a deployment declares.
"""

from .adapters import get_adapter, register_adapter, registered_adapters
from .mapping import load_mapping, load_source, map_record
from .pipeline import run_report, sync

# Importing the module registers its adapter by name, the same way importing a
# pack registers its domain functions.
from . import hl7v2  # noqa: E402,F401  (side-effect import: registers 'hl7v2')
from . import fhir  # noqa: E402,F401  (side-effect import: registers 'fhir')

__all__ = [
    "sync", "run_report",
    "register_adapter", "get_adapter", "registered_adapters",
    "load_source", "load_mapping", "map_record",
]
