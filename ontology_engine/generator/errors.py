"""Generator gate errors — the schema-side equivalent of the action engine's
approval gate."""

from ..errors import OntologyEngineError


class DestructiveChangeBlocked(OntologyEngineError):
    """The plan contains a destructive change (drop column/table, type change)
    and was not approved. Nothing was applied."""


class BackfillRequired(OntologyEngineError):
    """The plan contains a change needing a backfill (e.g. adding a NOT NULL
    column to a populated table) and was not approved. Nothing was applied."""
