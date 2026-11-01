"""FHIR R4 adapter: resources from a Bundle, a single resource, or NDJSON.

FHIR is the edge contract (ADR-001, ADR-004): SurgiScan exports it, and so does
any other practice system worth integrating, so one adapter serves both. Like
every adapter it only yields flat dicts; which leaf means which property is the
pack's field_map, never this module's.

FLATTENING. Every leaf becomes a dotted path, list positions as indices:
`code.coding.0.code`, `name.0.given.0`. Three additions make the paths a pack
can rely on, because FHIR list ORDER is not meaningful:

  * a Reference also yields `<path>.id`, the id after the last '/', so a link
    can match `subject.id` against the referenced resource's own id;
  * a Coding is also reachable by its system, `<path>.coding@<alias>.<field>`,
    where alias is the system URI's last segment (`loinc.org`, `atc`, `nappi`,
    `icd-10`) — a medication's ATC code is where it is whatever else is coded;
  * an Identifier is also reachable by its type code, `identifier@NI.value`,
    or, when it has no type, by its system's alias: a DICOM study UID is
    `identifier@urn:dicom:uid.value`.

config:
    path        a file, OR
    directory   + the feed resolves to {directory}/{feed}.ndjson or .json
    feeds       {feed: {"resource_type": "Observation",
                        "explode_components": true}}   # optional
                explode_components turns a panel (blood pressure) into one
                record per component, id "<panel id>-<component code>", with
                the panel's code kept under `panel.*`. The panel itself, which
                carries no value, is not emitted.
"""

import json
import pathlib

from ..errors import UnknownAdapter
from .adapters import register_adapter


# A Bundle tagged with this says: for every patient (scope resource) in me, I
# am that patient's WHOLE record from my source. The engine may then remove
# what the source no longer sends (ingest/reconcile.py). Untagged bundles are
# only ever upserted.
SNAPSHOT_TAG = {"system": "urn:ontology-engine:push", "code": "snapshot"}


class Parsed(list):
    """The resources, plus what the Bundle said about itself: whether it is a
    snapshot, and the resources it deletes ([(resourceType, id)], from
    transaction entries whose request is DELETE)."""
    snapshot = False
    deleted: list = []


def resources_from_text(text: str) -> Parsed:
    """A Bundle, a single resource, or NDJSON (one resource per line)."""
    text = text.strip()
    if not text:
        return Parsed()
    try:
        doc = json.loads(text)
    except json.JSONDecodeError:
        return Parsed(json.loads(line) for line in text.splitlines() if line.strip())
    if isinstance(doc, list):
        return Parsed(doc)
    if doc.get("resourceType") != "Bundle":
        return Parsed([doc])
    out = Parsed(e["resource"] for e in doc.get("entry", []) if e.get("resource"))
    tags = (doc.get("meta") or {}).get("tag") or []
    out.snapshot = any(t.get("system") == SNAPSHOT_TAG["system"]
                       and t.get("code") == SNAPSHOT_TAG["code"] for t in tags)
    out.deleted = [tuple(e["request"]["url"].split("/", 1)) for e in doc.get("entry", [])
                   if (e.get("request") or {}).get("method") == "DELETE"
                   and "/" in (e["request"].get("url") or "")]
    return out


def _alias(system: str) -> str:
    return str(system).rstrip("/").rsplit("/", 1)[-1]


def flatten(resource: dict) -> dict:
    out = {}

    def walk(value, path):
        if isinstance(value, dict):
            ref = value.get("reference")
            if isinstance(ref, str) and path:
                out[f"{path}.id"] = ref.rsplit("/", 1)[-1]
            for key, child in value.items():
                walk(child, f"{path}.{key}" if path else key)
        elif isinstance(value, list):
            for i, child in enumerate(value):
                walk(child, f"{path}.{i}")
                if not isinstance(child, dict):
                    continue
                if path.endswith("coding") and child.get("system"):
                    walk(child, f"{path}@{_alias(child['system'])}")
                if path.endswith("identifier"):
                    codings = ((child.get("type") or {}).get("coding") or [{}])
                    if codings[0].get("code"):
                        walk(child, f"{path}@{codings[0]['code']}")
                    elif child.get("system"):
                        walk(child, f"{path}@{_alias(child['system'])}")
        else:
            out[path] = value

    walk(resource, "")
    return out


def _explode(resource: dict) -> list:
    components = resource.get("component")
    if not components:
        return [resource]
    base = {k: v for k, v in resource.items()
            if k not in ("component", "code") and not k.startswith("value")}
    parts = []
    for comp in components:
        code = (((comp.get("code") or {}).get("coding") or [{}])[0]).get("code")
        if not code:
            continue
        parts.append({**base, **comp, "id": f"{resource['id']}-{code}",
                      "panel": resource.get("code")})
    return parts


def records(resources, feed_config: dict):
    """Flat records for one feed from already-parsed resources. The push path
    (records arriving over HTTP) and the file path share this."""
    wanted = feed_config["resource_type"]
    for resource in resources:
        if resource.get("resourceType") != wanted:
            continue
        for one in (_explode(resource) if feed_config.get("explode_components")
                    else [resource]):
            yield flatten(one)


@register_adapter("fhir")
class FhirAdapter:

    def _feed_config(self, config, feed):
        try:
            return config["feeds"][feed]
        except KeyError as e:
            raise UnknownAdapter(
                f"fhir config declares no feed {feed!r}; have: "
                f"{sorted(config.get('feeds', {}))}") from e

    def resolve_path(self, config, feed) -> pathlib.Path:
        if config.get("path"):
            return pathlib.Path(config["path"])
        if config.get("directory"):
            base = pathlib.Path(config["directory"])
            for suffix in (".ndjson", ".json"):
                if (base / f"{feed}{suffix}").exists():
                    return base / f"{feed}{suffix}"
            return base / f"{feed}.ndjson"
        raise UnknownAdapter("fhir config needs either 'path' or 'directory'")

    # The push path (ingest/push.py): parse once, then one feed at a time.
    def parse(self, text):
        return resources_from_text(text)

    def records_for(self, resources, config, feed):
        return records(resources, self._feed_config(config, feed))

    def snapshot_of(self, parsed, config, feed):
        """(is this push a snapshot?, ids the push deletes of `feed`'s resource type)."""
        wanted = self._feed_config(config, feed)["resource_type"]
        return (getattr(parsed, "snapshot", False),
                [rid for rtype, rid in getattr(parsed, "deleted", []) if rtype == wanted])

    def read(self, config, feed):
        feed_config = self._feed_config(config, feed)
        path = self.resolve_path(config, feed)
        if not path.exists():
            raise FileNotFoundError(f"ingest source file not found: {path}")
        yield from records(resources_from_text(path.read_text(encoding="utf-8")), feed_config)
