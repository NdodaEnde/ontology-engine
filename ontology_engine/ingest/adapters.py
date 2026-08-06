"""The adapter contract and registry.

An adapter has ONE job: yield raw source records as flat dicts. It does not map
fields, coerce types, deduplicate, or write anything. Everything downstream of
`read()` is shared pipeline code, which is what keeps a new source cheap — an
adapter is the only thing that varies between a CSV drop, an HL7 feed, and a
read-replica, and each is a few dozen lines.

Adapters are registered by name, exactly like pack domain functions, and named
from the registry (`source_system.adapter`). Core therefore ships the mechanism
and never names a client's system.

    read(config, feed) -> Iterable[dict]
        config: source_system.config (adapter-specific)
        feed:   which stream/file/message type to read
        Values may be raw strings; coercion to the registry's declared types
        happens in the pipeline, not here.
"""

import csv
import pathlib

from ..errors import UnknownAdapter

_ADAPTERS: dict = {}


def register_adapter(name: str):
    """Decorator. A decorated class is instantiated once; a callable is stored as-is."""
    def deco(obj):
        _ADAPTERS[name] = obj() if isinstance(obj, type) else obj
        return obj
    return deco


def get_adapter(name: str):
    try:
        return _ADAPTERS[name]
    except KeyError as e:
        raise UnknownAdapter(
            f"no ingest adapter registered as {name!r}; have: {sorted(_ADAPTERS)}") from e


def registered_adapters():
    return sorted(_ADAPTERS)


@register_adapter("flat_file")
class FlatFileAdapter:
    """Delimited text (CSV/TSV) from a path. The first adapter on purpose: it is
    how nearly every pilot actually starts, and it stays the fallback when a
    direct integration stalls behind someone's DBA.

    config:
        path       explicit file, OR
        directory  + the feed name resolves to {directory}/{feed}.csv
        delimiter  default ','
        encoding   default 'utf-8-sig' (strips the BOM Excel exports leave behind,
                   which would otherwise corrupt the FIRST column's name and make
                   every record fail mapping for a reason nobody can see)
    """

    def resolve_path(self, config, feed) -> pathlib.Path:
        if config.get("path"):
            return pathlib.Path(config["path"])
        if config.get("directory"):
            suffix = config.get("suffix", ".csv")
            return pathlib.Path(config["directory"]) / f"{feed}{suffix}"
        raise UnknownAdapter("flat_file config needs either 'path' or 'directory'")

    def read(self, config, feed):
        path = self.resolve_path(config, feed)
        if not path.exists():
            raise FileNotFoundError(f"ingest source file not found: {path}")
        with path.open(newline="", encoding=config.get("encoding", "utf-8-sig")) as fh:
            for row in csv.DictReader(fh, delimiter=config.get("delimiter", ",")):
                # DictReader gives None keys for ragged rows; drop them so a
                # trailing comma cannot masquerade as a real source field.
                yield {k: v for k, v in row.items() if k is not None}
