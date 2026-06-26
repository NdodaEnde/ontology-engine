"""The domain-function contract and registry.

A domain function is the action's implementation, provided by a pack. The
engine — not the function — owns locking, so locks are always acquired in a
single deterministic order across the whole process (no deadlocks). The
function therefore has two responsibilities, split on purpose:

  lock_targets(params) -> [(table, pk_column, pk_value), ...]
      Declare which rows the action will touch. The engine sorts these and
      locks them FOR UPDATE before calling apply(). For create actions, return
      [] (nothing to lock).

  apply(cur, locked, params) -> [Mutation, ...]
      Do the mutation using already-locked rows. `locked` maps
      (table, pk_value) -> before-image row (captured from the locking read).
      This is where re-validation against CURRENT state happens — raise
      RevalidationError if the world moved. MUST NOT do external/slow I/O:
      the execution transaction holds row locks and must stay fast. Any LLM or
      supplier-API call belongs in the propose step, never here.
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
    try:
        return _REGISTRY[name]
    except KeyError as e:
        raise UnknownFunction(name) from e
