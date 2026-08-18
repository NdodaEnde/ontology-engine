"""Generator gate errors — the schema-side equivalent of the action engine's
approval gate."""

from ..errors import OntologyEngineError


class DestructiveChangeBlocked(OntologyEngineError):
    """The plan contains a destructive change (drop column/table, type change)
    and was not approved. Nothing was applied."""


class BackfillRequired(OntologyEngineError):
    """The plan contains a change needing a backfill (e.g. adding a NOT NULL
    column to a populated table) and was not approved. Nothing was applied."""


class InvalidScopeColumn(OntologyEngineError):
    """object_type.row_scope_column names a column that will not exist on the
    generated table. Caught at planning time — a typo here must be one clear
    sentence before anything runs, not a broken policy at apply time."""
