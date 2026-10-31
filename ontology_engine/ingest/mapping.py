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
from dataclasses import dataclass, field

from psycopg import sql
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
class LinkResolution:
    """One source field that resolves to a related object's id.

    Computed at mapping-load time from link_map plus the registry, so a
    malformed link declaration is one clear error before the run rather than an
    identical failure on every record."""
    source_field: str
    fk_column: str            # the generated FK column on THIS object's table
    target_table: str         # where to look the related object up
    match_column: str         # which column of the target to match on
    match_type: str           # its registry data_type — compare natively, keep the index
    link: str
    optional: bool = False
    # {target column: fk_column of an earlier link in this map}. Constrains the
    # match to rows already related to something this record resolved — e.g. a
    # bed matched within the record's ward. Without a scope, a match column that
    # is only unique per-parent (bed '1' exists in every ward) silently attaches
    # to an arbitrary parent's row.
    scope: dict = field(default_factory=dict)


@dataclass
class Mapping:
    feed: str
    object_type: str          # object_type api_name
    backing_table: str
    natural_key: list         # property api_names
    field_map: dict           # {source field: property api_name}
    properties: dict          # {property api_name: (data_type, required)}
    update_mode: str = "replace"   # replace=full exports, merge=event streams, append=telemetry
    links: list = field(default_factory=list)   # [LinkResolution, ...]
    pii_properties: set = field(default_factory=set)   # property api_names flagged personal
    reject_keep: set = field(default_factory=set)      # source fields kept verbatim in rejects
    match_on: list = field(default_factory=list)       # strong identifiers to attach by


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
        """SELECT sm.feed, sm.natural_key, sm.field_map, sm.link_map, sm.update_mode,
                  sm.reject_keep, sm.match_on,
                  ot.api_name AS object_type, ot.backing_table, ot.id AS object_type_id
             FROM source_mapping sm
             JOIN object_type ot ON ot.id = sm.object_type_id
            WHERE sm.source_system_id = %s AND sm.feed = %s""",
        (source.id, feed))
    row = cur.fetchone()
    if row is None:
        raise UnknownSource(f"no mapping for feed {feed!r} on source {source.api_name!r}")

    cur.execute(
        "SELECT api_name, data_type, required, pii_flag FROM property "
        "WHERE object_type_id = %s",
        (row["object_type_id"],))
    props = cur.fetchall()
    properties = {p["api_name"]: (p["data_type"], p["required"]) for p in props}
    pii_properties = {p["api_name"] for p in props if p["pii_flag"]}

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

    # Fail closed in code, not only in the CHECK constraint: a tenant whose
    # baseline predates the constraint (the ALTER path) can hold any text here,
    # and _update_object treating a typo as merge would quietly stop clearing
    # values on a full-export feed.
    # A reject_keep entry naming a field that maps to a PERSONAL property is a
    # contradiction — the declaration would quietly re-open the leak the reject
    # store just closed. Refused at load, loudly, like every other bad mapping.
    keep = set(row.get("reject_keep") or [])
    contradiction = {sf for sf in keep
                     if row["field_map"].get(sf) in pii_properties}
    if contradiction:
        raise UnknownSource(
            f"mapping for {feed!r} declares reject_keep on {sorted(contradiction)}, "
            "which map to personal properties — a reject payload may not keep them")

    if row["update_mode"] not in ("replace", "merge", "append"):
        raise UnknownSource(
            f"mapping for {feed!r} has update_mode {row['update_mode']!r}; "
            "must be 'replace', 'merge' or 'append'")

    match_on = list(row.get("match_on") or [])
    unmapped = [k for k in match_on if k not in row["field_map"].values()]
    if unmapped:
        raise UnknownSource(
            f"mapping for {feed!r} matches on {unmapped}, which no source field maps to")

    return Mapping(
        feed=row["feed"], object_type=row["object_type"], backing_table=row["backing_table"],
        natural_key=list(row["natural_key"]), field_map=dict(row["field_map"]),
        properties=properties, update_mode=row["update_mode"],
        pii_properties=pii_properties, reject_keep=keep, match_on=match_on,
        links=_load_links(cur, row.get("link_map") or {},
                          row["object_type_id"], row["object_type"]),
    )


def _load_links(cur, link_map: dict, object_type_id, object_type_name) -> list:
    """Turn link_map declarations into resolvable LinkResolutions.

    Every failure here is a MAPPING error and is raised before the run starts.
    Deferring these to record time would reject all 100,000 rows with the same
    message and make a one-line declaration bug look like bad source data."""
    out = []
    for source_field, spec in link_map.items():
        if not isinstance(spec, dict) or "link" not in spec or "match" not in spec:
            raise UnknownSource(
                f"link_map[{source_field!r}] needs both 'link' and 'match'")

        cur.execute(
            """SELECT lt.api_name, lt.cardinality, lt.join_mechanism, lt.fk_property,
                      lt.from_type, lt.to_type,
                      f.api_name AS from_name, f.backing_table AS from_table,
                      t.api_name AS to_name, t.backing_table AS to_table
                 FROM link_type lt
                 JOIN object_type f ON f.id = lt.from_type
                 JOIN object_type t ON t.id = lt.to_type
                WHERE lt.api_name = %s""", (spec["link"],))
        link = cur.fetchone()
        if link is None:
            raise UnknownSource(
                f"link_map[{source_field!r}] names unknown link {spec['link']!r}")
        if link["join_mechanism"] != "fk_column":
            raise UnknownSource(
                f"link {spec['link']!r} uses a join table; ingest can only set a "
                "foreign-key column, so a many-to-many link cannot be populated this way")

        # The FK must live on the table we are ingesting INTO. For one_to_many
        # that is the 'many' side; for one_to_one it is the 'from' side.
        if link["to_type"] == object_type_id and link["cardinality"] == "one_to_many":
            target_table, target_name = link["from_table"], link["from_name"]
        elif link["from_type"] == object_type_id and link["cardinality"] == "one_to_one":
            target_table, target_name = link["to_table"], link["to_name"]
        else:
            raise UnknownSource(
                f"link {spec['link']!r} does not put a foreign key on {object_type_name!r}: "
                f"it is {link['cardinality']} from {link['from_name']!r} to {link['to_name']!r}, "
                f"so the key lives on the other side — map it from that feed instead")

        cur.execute(
            "SELECT p.data_type FROM property p JOIN object_type o ON o.id = p.object_type_id "
            "WHERE o.backing_table = %s AND p.api_name = %s", (target_table, spec["match"]))
        match = cur.fetchone()
        if match is None:
            raise UnknownSource(
                f"link_map[{source_field!r}] matches on {spec['match']!r}, which is not "
                f"a property of {target_name!r}")

        out.append(LinkResolution(
            source_field=source_field, fk_column=link["fk_property"],
            target_table=target_table, match_column=spec["match"],
            match_type=match["data_type"],
            link=spec["link"], optional=bool(spec.get("optional")),
            scope=dict(spec.get("scope") or {})))

    _validate_scopes(cur, out)
    # Unscoped links resolve first, so a scoped link can constrain on their
    # results. Declaration order cannot be trusted for this — link_map is jsonb,
    # and jsonb does not preserve key order.
    return sorted(out, key=lambda l: bool(l.scope))


def _validate_scopes(cur, links) -> None:
    """A scope constrains a match to rows already related to something this
    record resolved. Both ends are validated here, before the run:

      the KEY must be a real column on the target table (checked against the
      live schema, because FK columns are generator output, not properties);
      the VALUE must be the fk_column of another, unscoped link in this map,
      or the constraint could never have a value to constrain with."""
    fk_columns = {l.fk_column for l in links}
    for link in links:
        for target_col, source_fk in link.scope.items():
            if source_fk not in fk_columns or source_fk == link.fk_column:
                raise UnknownSource(
                    f"link {link.link!r} scope {target_col!r} references {source_fk!r}, "
                    "which is not the fk column of another link in this mapping")
            if any(l.fk_column == source_fk and l.scope for l in links):
                raise UnknownSource(
                    f"link {link.link!r} scope references {source_fk!r}, which is itself "
                    "scoped — chains are not supported; scope on an unscoped link")
            cur.execute(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_schema='public' AND table_name=%s AND column_name=%s",
                (link.target_table, target_col))
            if cur.fetchone() is None:
                raise UnknownSource(
                    f"link {link.link!r} scope names {target_col!r}, which is not a "
                    f"column of {link.target_table!r} — has the generator run?")


def resolve_links(cur, raw: dict, mapping: Mapping, cache: dict = None) -> tuple:
    """Resolve this record's links. Returns (resolved, authoritative):

        resolved       {fk_column: related id or None}
        authoritative  the fk_columns whose source field was PRESENT in this
                       record — the message actually said something about them

    The distinction is what merge mode needs to be correct. A field ABSENT from
    a partial message (an A03 with no ward) means "no statement" — merge keeps
    the old value. A field PRESENT but unresolvable means "the location moved,
    to somewhere we cannot identify" — and keeping the OLD value would leave the
    encounter attributed to a ward the patient has left, silently overcounting
    it. Present-but-unresolvable therefore writes the None even under merge.

    Failure modes, all rejected rather than guessed:
      required link, field empty or no match  -> reject (feed order, usually)
      AMBIGUOUS match                         -> reject, even when optional —
        picking fetchone()'s arbitrary row would attach the record to the wrong
        parent with no error, which is worse than no attachment at all.

    `cache` (optional, per-run) short-circuits repeated lookups: a feed's link
    values repeat heavily (a hospital has few wards), and source data is read
    once per run, so hits cannot go stale within the run."""
    resolved: dict = {}
    authoritative: set = set()

    for link in mapping.links:
        value = raw.get(link.source_field)
        if isinstance(value, str):
            value = value.strip()

        if value in (None, ""):
            if link.optional:
                resolved[link.fk_column] = None      # no statement made
                continue
            raise RecordRejected(
                f"link {link.link!r}: source field {link.source_field!r} is empty")

        authoritative.add(link.fk_column)

        # A scope whose anchor did not resolve cannot constrain anything.
        scope_values, scope_failed = {}, False
        for target_col, source_fk in link.scope.items():
            anchor = resolved.get(source_fk)
            if anchor is None:
                scope_failed = True
                break
            scope_values[target_col] = anchor
        if scope_failed:
            if link.optional:
                resolved[link.fk_column] = None
                continue
            raise RecordRejected(
                f"link {link.link!r}: scoped on {sorted(link.scope.values())} "
                "which did not resolve for this record")

        # Coerce to the match column's declared type and compare natively —
        # casting the COLUMN to text would defeat the index the registry
        # declared for exactly this lookup.
        typed = coerce(value, link.match_type, link.source_field)

        cache_key = (link.target_table, link.match_column, str(typed),
                     tuple(sorted((k, str(v)) for k, v in scope_values.items())))
        if cache is not None and cache_key in cache:
            hit = cache[cache_key]
        else:
            conditions = [sql.SQL("{} = %s").format(sql.Identifier(link.match_column))]
            params = [typed]
            for target_col, anchor in sorted(scope_values.items()):
                conditions.append(sql.SQL("{} = %s").format(sql.Identifier(target_col)))
                params.append(anchor)
            cur.execute(
                sql.SQL("SELECT id FROM {} WHERE {} LIMIT 2").format(
                    sql.Identifier(link.target_table),
                    sql.SQL(" AND ").join(conditions)),
                params)
            rows = cur.fetchall()
            hit = ("ambiguous" if len(rows) > 1
                   else rows[0]["id"] if rows else None)
            if cache is not None:
                cache[cache_key] = hit

        if hit == "ambiguous":
            scope_note = (f" within {sorted(scope_values)}" if scope_values else "")
            raise RecordRejected(
                f"link {link.link!r}: {link.match_column} = {value!r} matches more "
                f"than one {link.target_table}{scope_note} — the match is ambiguous, "
                "so attaching would pick an arbitrary row; scope the link or use a "
                "unique match column")
        if hit is None:
            if link.optional:
                resolved[link.fk_column] = None      # asserted, but unidentifiable
                continue
            raise RecordRejected(
                f"link {link.link!r}: no {link.target_table} with "
                f"{link.match_column} = {value!r} — is that feed ingested first?")
        resolved[link.fk_column] = hit

    return resolved, authoritative


# --- coercion ----------------------------------------------------------------
def coerce(value, data_type: str, field: str, personal: bool = False):
    """Registry data_type -> python value. Returns None for an absent value.

    `personal` changes only the FAILURE message: a malformed date of birth is
    still a date of birth, and the reject reason is read by people the column
    masking exists to mask from. The diagnostic keeps the field name and the
    declared type; the value itself is withheld."""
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
        if personal:
            raise RecordRejected(
                f"field {field!r}: cannot read value as {data_type} "
                "(value withheld: personal)") from e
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
        mapped[prop] = coerce(raw.get(source_field), data_type, source_field,
                              personal=prop in mapping.pii_properties)

    # load_mapping already proved every required property is mapped, so anything
    # empty here is a bad RECORD, not a bad mapping — reject the row, keep going.
    missing = [p for p, (_, required) in mapping.properties.items()
               if required and mapped.get(p) is None]
    if missing:
        raise RecordRejected(f"required field(s) empty: {sorted(missing)}")
    return mapped


def redact_reject(raw: dict, mapping: Mapping) -> dict:
    """What a reject row may KEEP of the record it refused.

    Fail closed: a value survives verbatim only when the registry says it is
    safe — the field maps to a NON-personal property, or the mapping declares
    it in reject_keep. Everything else keeps its KEY and loses its value:
    unmapped source columns can hold anything (the motivating case is a full
    PID segment the feed never mapped), and core cannot know which are
    harmless. Keys survive because triage's commonest question — "is the
    column even there, or did the client rename it?" — needs names, not
    values."""
    from ..privacy import REDACTED
    safe = {sf for sf, prop in mapping.field_map.items()
            if prop not in mapping.pii_properties} | mapping.reject_keep
    return {k: (v if k in safe else REDACTED) for k, v in raw.items()}


def natural_key_is_personal(mapping: Mapping) -> bool:
    """True when any natural-key property is flagged personal — the reject
    row's natural_key column would itself carry the value (a feed keyed on
    sa_id is the realistic case)."""
    return bool(set(mapping.natural_key) & mapping.pii_properties)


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
