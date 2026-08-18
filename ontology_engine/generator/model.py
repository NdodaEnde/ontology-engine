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
    # link FK columns (join_mechanism = fk_column) carry these:
    is_link_fk: bool = False
    ref_table: str = None    # table this FK references (uuid -> ref(id))
    unique: bool = False     # one_to_one links add a UNIQUE constraint


@dataclass
class JoinTable:
    """A many-to-many join table (join_mechanism = join_table). Columns are
    from_id -> from_table(id), to_id -> to_table(id), composite PK."""
    name: str            # the link's api_name
    from_table: str
    to_table: str


@dataclass
class TableDef:
    name: str                              # backing_table
    api_name: str                          # owning object_type api_name
    columns: dict = field(default_factory=dict)   # name -> ColumnDef
    # When set, the generated read policy admits a row only where this column's
    # value is covered by a row_scope_grant for the acting user (app.actor).
    scope_column: str = None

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
