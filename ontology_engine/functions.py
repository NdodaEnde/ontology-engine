"""The domain-function contract and registry.

A domain function is the action's implementation, provided by a pack. The
engine — not the function — owns locking, so locks are always acquired in a
single deterministic order across the whole process (no deadlocks). The
function therefore has two responsibilities, split on purpose:

  lock_targets(params) -> [(table, pk_column, pk_value), ...]
      Declare which rows the action will touch. The engine sorts these and
      locks them FOR UPDATE before calling apply(). For create actions, return
      [] (nothing to lock).

  apply(cur, locked, params, invocation_id, actor) -> [Mutation, ...]
      Do the mutation using already-locked rows. `locked` maps
      (table, pk_value) -> before-image row (captured from the locking read).
      This is where re-validation against CURRENT state happens — raise
      RevalidationError if the world moved. MUST NOT do external/slow I/O:
      the execution transaction holds row locks and must stay fast. Any LLM or
      supplier-API call belongs in the propose step, never here.

      `invocation_id` is the id this whole invocation will be audited under. It
      is minted BEFORE apply so a function can write it into a row it creates —
      which is how a record that represents work leaving our systems (an issued
      instruction today, an outbox row when delivery is automated) carries the
      same identity as its audit trail instead of inventing a second one. Most
      functions ignore it; keep the parameter anyway so the contract is uniform.

      `actor` is the AUTHENTICATED caller the engine is auditing this under. A
      function that stamps "who did this" onto a row must use it rather than a
      name taken from params — a caller-supplied name lets the object claim one
      person while the audit log records another, and the two then disagree with
      no way to tell which is true.
"""

from dataclasses import dataclass
from typing import Any, Optional

from .errors import UnknownFunction


@dataclass
class Mutation:
    """One row-level change. Becomes exactly one audit_log row."""
    target_type: str           # object-type api_name (polymorphic audit ref)
    pk_value: Any              # primary key of the affected row
    before: Optional[dict]     # None for a create
    after: Optional[dict]      # None for a delete


_REGISTRY: dict = {}


def register_function(name: str):
    """Decorator. Registers a domain function by name. A decorated class is
    instantiated once; a decorated callable/instance is stored as-is."""
    def deco(obj):
        _REGISTRY[name] = obj() if isinstance(obj, type) else obj
        return obj
    return deco


def get_function(name: str):
    """A miss here almost always means the pack providing the function was never
    imported in THIS process — the registry row exists in the database, but the
    decorator that registers the implementation never ran. Say so, because the
    bare name alone sends people looking in the database, which is fine."""
    try:
        return _REGISTRY[name]
    except KeyError as e:
        raise UnknownFunction(
            f"no domain function registered as {name!r} — is its pack imported "
            f"in this process? registered: {sorted(_REGISTRY)}") from e
