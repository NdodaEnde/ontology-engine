"""Registry reads for ingest, plus source-value coercion.

Coercion is where ingest earns or loses trust. Source systems hand you text: an
empty cell, "1975/03/14", "Y", "  12 ". The registry has already declared what
each property IS, so coercion is not guesswork — it is enforcing the declaration
that the schema generator used to build the column. A value that will not coerce
is REJECTED with a reason naming the field, never silently nulled: a null that
should have been a date is a data-quality bug you will not find for months.
"""

import datetime
import decimal
import json
import re
import uuid
from dataclasses import dataclass

from psycopg.rows import dict_row

from ..errors import RecordRejected, UnknownSource

TRUE_TOKENS = {"true", "t", "yes", "y", "1"}
FALSE_TOKENS = {"false", "f", "no", "n", "0"}


@dataclass
class SourceSystem:
    id: str
    api_name: str
    adapter: str
    config: dict


@dataclass
class Mapping:
    feed: str
    object_type: str          # object_type api_name
    backing_table: str
    natural_key: list         # property api_names
    field_map: dict           # {source field: property api_name}
    properties: dict          # {property api_name: (data_type, required)}


def load_source(conn, api_name: str) -> SourceSystem:
    cur = conn.cursor(row_factory=dict_row)
    cur.execute(
        "SELECT id, api_name, adapter, config FROM source_system WHERE api_name = %s",
        (api_name,))
    row = cur.fetchone()
    if row is None:
        raise UnknownSource(f"no source_system {api_name!r}")
    return SourceSystem(**row)


def load_mapping(conn, source: SourceSystem, feed: str) -> Mapping:
    cur = conn.cursor(row_factory=dict_row)
    cur.execute(
        """SELECT sm.feed, sm.natural_key, sm.field_map,
                  ot.api_name AS object_type, ot.backing_table, ot.id AS object_type_id
             FROM source_mapping sm
             JOIN object_type ot ON ot.id = sm.object_type_id
            WHERE sm.source_system_id = %s AND sm.feed = %s""",
        (source.id, feed))
    row = cur.fetchone()
    if row is None:
        raise UnknownSource(f"no mapping for feed {feed!r} on source {source.api_name!r}")

    cur.execute(
        "SELECT api_name, data_type, required FROM property WHERE object_type_id = %s",
        (row["object_type_id"],))
    properties = {p["api_name"]: (p["data_type"], p["required"]) for p in cur.fetchall()}

    # Fail loudly at load time if the mapping references a property that does not
    # exist. Catching this per-record would reject every single row with an
    # obscure message; catching it here says plainly that the MAPPING is wrong.
    unknown = {p for p in row["field_map"].values() if p not in properties}
    if unknown:
        raise UnknownSource(
            f"mapping for {feed!r} targets unknown properties on "
            f"{row['object_type']}: {sorted(unknown)}")
    missing_nk = [k for k in row["natural_key"] if k not in row["field_map"].values()]
    if missing_nk:
        raise UnknownSource(
            f"mapping for {feed!r} declares natural_key {missing_nk} that no source field maps to")

    # A required property that nothing maps to is NOT NULL with no value — every
    # insert would fail as a raw database error partway through the run. Caught
    # here it is one clear sentence about the mapping, before anything runs.
    unmapped_required = [p for p, (_, required) in properties.items()
                         if required and p not in row["field_map"].values()]
    if unmapped_required:
        raise UnknownSource(
            f"mapping for {feed!r} leaves required propert(ies) "
            f"{sorted(unmapped_required)} on {row['object_type']} unmapped")

    return Mapping(
        feed=row["feed"], object_type=row["object_type"], backing_table=row["backing_table"],
        natural_key=list(row["natural_key"]), field_map=dict(row["field_map"]),
        properties=properties,
    )


# --- coercion ----------------------------------------------------------------
def coerce(value, data_type: str, field: str):
    """Registry data_type -> python value. Returns None for an absent value."""
    if value is None:
        return None
    if isinstance(value, str):
        value = value.strip()
        if value == "":
            return None
    try:
        if data_type == "text":
            return str(value)
        if data_type == "integer":
            return int(value)
        if data_type == "numeric":
            return decimal.Decimal(str(value))
        if data_type == "boolean":
            token = str(value).strip().lower()
            if token in TRUE_TOKENS:
                return True
            if token in FALSE_TOKENS:
                return False
            raise ValueError(f"{value!r} is not a boolean")
        if data_type == "date":
            return value if isinstance(value, datetime.date) else _parse_date(value)
        if data_type == "timestamp":
            return value if isinstance(value, datetime.datetime) else _parse_ts(value)
        if data_type == "uuid":
            return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))
        if data_type == "jsonb":
            return value if isinstance(value, (dict, list)) else json.loads(value)
    except RecordRejected:
        raise
    except Exception as e:
        raise RecordRejected(f"field {field!r}: cannot read {value!r} as {data_type} ({e})") from e
    raise RecordRejected(f"field {field!r}: unsupported data_type {data_type!r}")


def _parse_date(value: str):
    """ISO first, then the separator variants SA exports actually emit."""
    text = str(value).replace("/", "-")
    try:
        return datetime.date.fromisoformat(text)
    except ValueError:
        pass
    for fmt in ("%d-%m-%Y", "%m-%d-%Y", "%Y%m%d"):
        try:
            return datetime.datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"unrecognised date format: {value!r}")


def _parse_ts(value: str):
    """ISO first, then the compact all-digit forms. Compact timestamps are not
    an HL7 quirk — flat-file exports emit them just as often — so handling them
    here keeps the knowledge in coercion rather than in one adapter."""
    text = str(value).strip().replace("Z", "+00:00")
    try:
        return datetime.datetime.fromisoformat(text)
    except ValueError:
        pass
    # Compact all-digit forms: YYYYMMDD[HHMM[SS]], with any fractional seconds
    # or timezone offset trimmed off the end.
    body = re.split(r"[+-]", text, maxsplit=1)[0].split(".")[0]
    for fmt, width in (("%Y%m%d%H%M%S", 14), ("%Y%m%d%H%M", 12), ("%Y%m%d", 8)):
        if len(body) >= width:
            try:
                return datetime.datetime.strptime(body[:width], fmt)
            except ValueError:
                continue
    raise ValueError(f"unrecognised timestamp format: {value!r}")


def map_record(raw: dict, mapping: Mapping) -> dict:
    """Raw source dict -> {property api_name: coerced value}.

    Source fields absent from field_map are IGNORED by design: a client adding a
    column to their export must never break a running feed."""
    mapped = {}
    for source_field, prop in mapping.field_map.items():
        data_type, _ = mapping.properties[prop]
        mapped[prop] = coerce(raw.get(source_field), data_type, source_field)

    # load_mapping already proved every required property is mapped, so anything
    # empty here is a bad RECORD, not a bad mapping — reject the row, keep going.
    missing = [p for p, (_, required) in mapping.properties.items()
               if required and mapped.get(p) is None]
    if missing:
        raise RecordRejected(f"required field(s) empty: {sorted(missing)}")
    return mapped


def natural_key_of(mapped: dict, mapping: Mapping) -> str:
    """Canonical, stable serialization of the natural-key values.

    Stability matters more than prettiness: this string is the UNIQUE key that
    makes a re-run idempotent, so its encoding must never drift between versions
    or the next sync duplicates every row it already has."""
    values = []
    for key in mapping.natural_key:
        value = mapped.get(key)
        if value is None:
            raise RecordRejected(f"natural key field {key!r} is empty")
        values.append(str(value))
    return json.dumps(values, separators=(",", ":"))
