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


class CapabilityRefused(OntologyEngineError):
    """A workflow was asked to run in a mode its bindings cannot support.

    Raised at pre-flight, before anything runs, and it names the single binding
    that decides the ceiling. Refusing is the point: the alternative is a queue
    that silently reads a monthly extract while everyone believes it is live.
    """


class UnknownAction(OntologyEngineError):
    pass


class UnknownFunction(OntologyEngineError):
    pass


class UnknownAdapter(OntologyEngineError):
    """No ingest adapter is registered under the name the source_system declares."""


class UnknownSource(OntologyEngineError):
    """No source_system / source_mapping matches the requested (source, feed)."""


class RecordRejected(OntologyEngineError):
    """ONE source record could not be mapped or coerced.

    Deliberately per-record, not per-run: a single malformed row must not abort a
    nightly sync of 100k good ones. The pipeline catches this, files the record in
    ingest_reject with the reason, and carries on.
    """
