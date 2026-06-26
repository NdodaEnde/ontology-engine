"""Typed errors. Each maps to a precise, observable failure mode the tests assert on."""


class OntologyEngineError(Exception):
    """Base for all engine errors."""


class ValidationError(OntologyEngineError):
    """Supplied parameters failed the static params_schema (JSON Schema)."""


class RevalidationError(OntologyEngineError):
    """Re-validation against current (locked) DB state failed at execute time.

    The world moved between propose and execute. Raising this rolls the whole
    execution transaction back; a proposal therefore stays 'pending'.
    """


class AlreadyDecided(OntologyEngineError):
    """The proposal was not in 'pending' state — it was already approved or
    rejected. This is how exactly-once execution surfaces to the loser of a
    concurrent approval race."""


class SeparationOfDuties(OntologyEngineError):
    """The approver is the same actor as the proposer. Enforced in core."""


class NotAuthorized(OntologyEngineError):
    """The actor does not hold the role the action_type requires to approve."""


class LockTimeout(OntologyEngineError):
    """A row was already locked by another writer and lock_timeout elapsed.
    A clean, retryable failure — never a hung request."""


class UnknownAction(OntologyEngineError):
    pass


class UnknownFunction(OntologyEngineError):
    pass
