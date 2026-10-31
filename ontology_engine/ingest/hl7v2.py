"""HL7 v2 ingest adapter — the lingua franca of hospital integration.

WHY THIS IS IN CORE AND NOT A PACK: it parses syntax, not meaning. It knows
about segments, fields, components and separators; it never mentions a patient,
an MRN or a diagnosis. The healthcare semantics live entirely in the mapping a
pack or deployment declares (`"PID-5.1" -> "surname"`). By the same reasoning
that puts CSV parsing in core, this belongs here.

FIELD ADDRESSING. Every message is flattened to a dict whose keys are HL7 field
paths, which is what a source_mapping's field_map uses as its source fields:

    "PID-3"      whole field, exactly as it arrived
    "PID-5.1"    component 1 of field 5 (family name)
    "MSH-9.1"    message type ("ADT")
    "OBX(2)-5"   field 5 of the SECOND OBX segment in the message

CARDINALITY. By default one message yields one record. Set `record_segment` in
the source config and it yields one record per occurrence of that segment,
merged with the message-level segments — so an ORU carrying twelve OBX results
becomes twelve observation objects, not one unusable blob.

The three things that make real-world HL7 painful, all handled here because
getting any of them wrong fails in a way that is invisible in a text editor:

  1. SEPARATORS ARE DECLARED, NOT ASSUMED. MSH-2 carries the encoding
     characters. Hardcoding ^~\\& works until the one interface that doesn't.
  2. MSH IS OFF BY ONE. MSH-1 *is* the field separator, so after splitting,
     MSH-n lives at index n-1 while every other segment has SEG-n at index n.
     Silently reading MSH one field out is a classic.
  3. SEGMENTS END WITH \\r. The spec says carriage return; real exports arrive
     with \\r, \\n or \\r\\n depending on what touched the file last. All three
     are normalised before parsing.

KNOWN LIMIT (v1): for a repeating FIELD (the `~` separator, e.g. a patient with
two identifiers), the whole field is available at the plain key but component
addressing reads the FIRST repetition. Repeating SEGMENTS are fully addressable
via the `SEG(n)-f` form above. Extend when a client feed actually needs it.
"""

import dataclasses
import pathlib
import re

from .adapters import register_adapter

SEGMENT_ID = re.compile(r"^[A-Z][A-Z0-9]{2}$")
ESCAPE_SEQUENCE = re.compile(r"\\(F|S|T|R|E|\.br)\\")


@dataclasses.dataclass(frozen=True)
class Delimiters:
    field: str = "|"
    component: str = "^"
    repetition: str = "~"
    escape: str = "\\"
    subcomponent: str = "&"

    @classmethod
    def from_msh(cls, msh_line: str) -> "Delimiters":
        """MSH-1 is the character at index 3; MSH-2 is the encoding block that
        follows it. Anything shorter than the full block is tolerated — some
        older interfaces omit the subcomponent separator."""
        if len(msh_line) < 4:
            return cls()
        field = msh_line[3]
        encoding = msh_line[4:msh_line.find(field, 4)] if field in msh_line[4:] else ""
        return cls(
            field=field,
            component=encoding[0] if len(encoding) > 0 else "^",
            repetition=encoding[1] if len(encoding) > 1 else "~",
            escape=encoding[2] if len(encoding) > 2 else "\\",
            subcomponent=encoding[3] if len(encoding) > 3 else "&",
        )


def unescape(value: str, delims: Delimiters) -> str:
    """Turn HL7 escape sequences back into the characters they stand for.

    Done in ONE pass: replacing \\E\\ first would re-introduce escape characters
    that the later replacements would then misread."""
    if delims.escape not in value:
        return value
    mapping = {"F": delims.field, "S": delims.component, "T": delims.subcomponent,
               "R": delims.repetition, "E": delims.escape, ".br": "\n"}
    return ESCAPE_SEQUENCE.sub(lambda m: mapping[m.group(1)], value)


def split_messages(text: str):
    """Split a file into messages. A message begins at an MSH segment; anything
    before the first one (MLLP framing bytes, a stray header) is discarded."""
    normalized = text.replace("\r\n", "\r").replace("\n", "\r")
    normalized = normalized.replace("\x0b", "").replace("\x1c", "")   # MLLP framing
    lines = [ln for ln in normalized.split("\r") if ln.strip()]

    message, out = [], []
    for line in lines:
        if line.startswith("MSH"):
            if message:
                out.append(message)
            message = [line]
        elif message:                      # ignore anything before the first MSH
            message.append(line)
    if message:
        out.append(message)
    return out


def _field_keys(seg_id: str, index: int, raw: str, delims: Delimiters, prefix: str):
    """Yield (key, value) for a whole field plus its components.

    Component keys are emitted even when the field has only ONE component, so
    `PV1-19.1` resolves whether the interface sent `V900` or `V900^^CLINIX`.
    Emitting them only for multi-component fields makes a mapping depend on how
    richly a particular sender happens to populate a field — the same mapping
    would then work against one hospital's interface and silently produce empty
    values against another's.
    """
    yield f"{prefix}-{index}", unescape(raw, delims)
    first_repetition = raw.split(delims.repetition)[0]
    for position, component in enumerate(first_repetition.split(delims.component), start=1):
        yield f"{prefix}-{index}.{position}", unescape(component, delims)


def parse_segment(line: str, delims: Delimiters, prefix: str) -> dict:
    parts = line.split(delims.field)
    seg_id = parts[0]
    out = {}
    if seg_id == "MSH":
        # MSH-1 IS the field separator, so MSH-n sits at parts[n-1] for n >= 2.
        out[f"{prefix}-1"] = delims.field
        for index, raw in enumerate(parts[1:], start=2):
            out.update(_field_keys(seg_id, index, raw, delims, prefix))
    else:
        for index, raw in enumerate(parts[1:], start=1):
            out.update(_field_keys(seg_id, index, raw, delims, prefix))
    return out


def parse_message(lines: list) -> tuple:
    """Return (flat_dict, {segment_id: [per-occurrence flat dicts]}).

    The flat dict keys the FIRST occurrence of each segment plainly (PID-5) and
    every occurrence positionally (OBX(2)-5), so a mapping can address either."""
    delims = Delimiters.from_msh(lines[0])
    flat, by_segment = {}, {}

    for line in lines:
        seg_id = line.split(delims.field)[0]
        if not SEGMENT_ID.match(seg_id):
            continue
        occurrences = by_segment.setdefault(seg_id, [])
        parsed = parse_segment(line, delims, seg_id)
        occurrences.append(parsed)
        if len(occurrences) == 1:
            flat.update(parsed)                       # first occurrence, plain keys
        indexed = parse_segment(line, delims, f"{seg_id}({len(occurrences)})")
        flat.update(indexed)
    return flat, by_segment


def _ordered_segments(lines: list) -> list:
    """(segment id, plain-keyed fields) in message order — what the context
    rule below needs and parse_message's grouping by segment loses."""
    delims = Delimiters.from_msh(lines[0])
    out = []
    for line in lines:
        seg_id = line.split(delims.field)[0]
        if SEGMENT_ID.match(seg_id):
            out.append((seg_id, parse_segment(line, delims, seg_id)))
    return out


NUMERIC_TYPES = ("NM",)


def _with_number(record: dict, seg: str) -> dict:
    """`<SEG>-5.number`: the value as a number when the segment declares a
    numeric type (OBX-2 = NM), so "8.1" can land in a numeric column while
    "<5" or "See report" stays text instead of rejecting the whole result."""
    if record.get(f"{seg}-2") in NUMERIC_TYPES:
        raw = (record.get(f"{seg}-5") or "").strip()
        try:
            float(raw)
            record[f"{seg}-5.number"] = raw
        except ValueError:
            pass
    return record


def records_from_messages(messages, config):
    """Flat records from already-split messages, under one feed's config.
    The file path (read) and the push path (records_for) share this."""
    record_segment = config.get("record_segment")
    context = config.get("context_segments", [])
    constants = config.get("constants", {})
    for lines in messages:
        flat, by_segment = parse_message(lines)
        if not _wanted(flat, config):
            continue
        if not record_segment:
            yield {**flat, **constants}
            continue
        # One record per occurrence of record_segment, each carrying the
        # message-level context (MSH, PID, ...) so a mapping can key on the
        # patient AND read the individual observation. A context segment
        # (OBR) is the most recent one BEFORE the occurrence: in an ORU with
        # two orders, each result carries its own order, not the first.
        latest = {}
        for seg_id, fields in _ordered_segments(lines):
            if seg_id in context:
                latest[seg_id] = fields
            elif seg_id == record_segment:
                merged = {**flat}
                for ctx in latest.values():
                    merged.update(ctx)
                merged.update(fields)
                yield {**_with_number(merged, record_segment), **constants}


def _wanted(flat, config) -> bool:
    wanted = config.get("message_types")
    if not wanted:
        return True
    return flat.get("MSH-9") in wanted or flat.get("MSH-9.1") in wanted


def feed_config(config, feed) -> dict:
    """The source config with this feed's overrides (`feeds: {feed: {...}}`)
    on top: one HL7 link carries ADT and ORU, and the patient feed reads one
    record per message while the results feed reads one per OBX."""
    merged = {k: v for k, v in config.items() if k != "feeds"}
    merged.update((config.get("feeds") or {}).get(feed, {}))
    return merged


@register_adapter("hl7v2")
class HL7v2Adapter:
    """config:
        path              a single file of one or more messages, OR
        directory         + feed resolves to {directory}/{feed}/ (else {directory})
        pattern           glob within that directory, default '*.hl7'
        message_types     optional filter, e.g. ["ADT^A01", "ADT^A04"] or ["ADT"];
                          matched against MSH-9 and against its first component
        record_segment    optional; yield one record per occurrence of this segment
                          instead of one per message (e.g. "OBX")
        context_segments  optional, with record_segment: segments whose most
                          recent occurrence travels with each record (["OBR"])
        constants         optional {key: value} added to every record, for a
                          field_map to read (e.g. {"_category": "laboratory"})
        feeds             optional {feed: {any of the above}} per-feed overrides
    """

    def paths(self, config, feed):
        if config.get("path"):
            return [pathlib.Path(config["path"])]
        if config.get("directory"):
            root = pathlib.Path(config["directory"])
            scoped = root / feed
            base = scoped if scoped.is_dir() else root
            return sorted(base.glob(config.get("pattern", "*.hl7")))
        raise FileNotFoundError("hl7v2 config needs either 'path' or 'directory'")

    def _wanted(self, flat, config) -> bool:
        return _wanted(flat, config)

    # The push path (ingest/push.py, and the MLLP listener): parse once, then
    # one feed at a time.
    def parse(self, text):
        return split_messages(text)

    def records_for(self, messages, config, feed):
        return records_from_messages(messages, feed_config(config, feed))

    def read(self, config, feed):
        config = feed_config(config, feed)
        paths = self.paths(config, feed)
        if config.get("path") and not paths[0].exists():
            raise FileNotFoundError(f"ingest source file not found: {paths[0]}")
        for path in paths:
            yield from records_from_messages(
                split_messages(path.read_text(encoding=config.get("encoding", "utf-8"))), config)
