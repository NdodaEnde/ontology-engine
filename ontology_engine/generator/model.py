"""Schema model + change taxonomy shared across desired/introspect/diff/emit."""

from dataclasses import dataclass, field
from enum import Enum

# Registry data_type -> canonical Postgres type. The registry enum is the
# single vocabulary; the generator never invents types outside it.
PG_TYPE = {
    "text": "text",
    "integer": "integer",
    "numeric": "numeric",
    "boolean": "boolean",
    "timestamp": "timestamptz",
    "date": "date",
    "uuid": "uuid",
    "jsonb": "jsonb",
}


def normalize_actual_type(info_type: str) -> str:
    """Map an information_schema.data_type back to our canonical vocabulary so
    desired and actual are compared on equal terms."""
    return {
        "timestamp with time zone": "timestamptz",
        "timestamp without time zone": "timestamp",
        "character varying": "text",
        "double precision": "numeric",
    }.get(info_type, info_type)


@dataclass(frozen=True)
class ColumnDef:
    name: str
    pg_type: str        # canonical Postgres type (post-mapping)
    required: bool      # -> NOT NULL
    indexed: bool       # -> index named {table}_{name}_idx
    pii: bool = False   # -> readable only by the PII-cleared role (column masking)


@dataclass
class TableDef:
    name: str                              # backing_table
    api_name: str                          # owning object_type api_name
    columns: dict = field(default_factory=dict)   # name -> ColumnDef

    def index_name(self, column: str) -> str:
        return f"{self.name}_{column}_idx"


class Risk(str, Enum):
    SAFE = "safe"
    NEEDS_BACKFILL = "needs_backfill"
    DESTRUCTIVE = "destructive"


# Ordering so we can compute the "highest risk in a plan".
_RISK_RANK = {Risk.SAFE: 0, Risk.NEEDS_BACKFILL: 1, Risk.DESTRUCTIVE: 2}


def max_risk(risks) -> Risk:
    return max(risks, key=lambda r: _RISK_RANK[r], default=Risk.SAFE)


@dataclass
class Change:
    kind: str            # create_table | drop_table | add_column | drop_column |
                         # alter_type | set_not_null | drop_not_null | add_index | drop_index
    table: str
    risk: Risk
    reason: str          # human explanation, rendered as a comment in the SQL
    detail: dict = field(default_factory=dict)
