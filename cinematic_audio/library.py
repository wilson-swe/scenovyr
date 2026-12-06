"""Offline metadata search. No downloads, inference, or audio decoding."""
from copy import deepcopy
from dataclasses import dataclass
import json
import math
from pathlib import Path


CATEGORIES = frozenset({"ambience", "footsteps", "doors", "metallic_impacts",
                        "suspense_effects", "transitions", "environmental"})
_FIELDS = frozenset({"id", "path", "description", "tags", "duration", "category",
                     "source", "license", "attribution", "restrictions"})


def finite_number(value, name, *, positive=False):
    """Validate JSON numbers (booleans and coercible strings are not numbers)."""
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value) or value < 0 or (positive and value == 0)):
        raise ValueError(f"{name} must be finite and {'positive' if positive else 'nonnegative'}")
    return value


def _text(value, name):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be nonempty text")


def _strings(value, name):
    if not isinstance(value, list):
        raise ValueError(f"{name} must be a list of nonempty strings")
    for entry in value:
        _text(entry, name)
    if len(set(value)) != len(value):
        raise ValueError(f"{name} must not contain duplicates")


@dataclass(frozen=True)
class UsePolicy:
    """Explicit user approval, not a legal determination of suitability."""
    approved_licenses: tuple = ("CC0-1.0", "CC-BY-4.0")
    approved_restrictions: tuple = ()

    def __post_init__(self):
        for name in ("approved_licenses", "approved_restrictions"):
            value = getattr(self, name)
            if not isinstance(value, (tuple, list)):
                raise ValueError(f"{name} must be a sequence of strings")
            _strings(list(value), name)
            object.__setattr__(self, name, tuple(value))

    def allows(self, asset):
        return (asset["license"] in self.approved_licenses
                and set(asset["restrictions"]).issubset(self.approved_restrictions))


class AssetLibrary:
    """Validated metadata records; missing local files are never usable selections."""

    def __init__(self, assets, *, base_dir):
        if not isinstance(assets, list):
            raise ValueError("assets must be a list")
        self._assets = []
        ids = set()
        base = Path(base_dir).resolve()
        for original in assets:
            if not isinstance(original, dict) or set(original) != _FIELDS:
                raise ValueError("asset must contain exactly: " + ", ".join(sorted(_FIELDS)))
            record = deepcopy(original)
            for name in ("id", "path", "description", "category", "source", "license"):
                _text(record[name], name)
            if record["id"] in ids:
                raise ValueError(f"duplicate asset id: {record['id']}")
            ids.add(record["id"])
            if record["category"] not in CATEGORIES:
                raise ValueError(f"unknown category: {record['category']}")
            finite_number(record["duration"], "asset duration", positive=True)
            _strings(record["tags"], "tags")
            _strings(record["restrictions"], "restrictions")
            if not isinstance(record["attribution"], str):
                raise ValueError("attribution must be text")
            if record["license"] != "CC0-1.0":
                _text(record["attribution"], "attribution for non-CC0 asset")
            path = Path(record["path"])
            record["path"] = str((base / path).resolve())
            self._assets.append(record)
        self._assets.sort(key=lambda record: record["id"])

    @classmethod
    def from_manifest(cls, path):
        path = Path(path).resolve()
        with path.open(encoding="utf-8") as handle:
            manifest = json.load(handle)
        if not isinstance(manifest, dict) or set(manifest) != {"assets"}:
            raise ValueError("manifest must contain exactly an assets list")
        return cls(manifest["assets"], base_dir=path.parent)

    def search(self, *, category=None, tags=(), query="", policy=None):
        """Return independent records ordered by ID, requiring all exact tags.

        Text search is case-insensitive over ID, description and tags. Policy and
        local-file checks always apply; an empty result is never a placeholder.
        """
        policy = policy if policy is not None else UsePolicy()
        if not isinstance(policy, UsePolicy):
            raise ValueError("policy must be UsePolicy")
        if category is not None and category not in CATEGORIES:
            raise ValueError(f"unknown category: {category}")
        if not isinstance(tags, (list, tuple)):
            raise ValueError("tags must be a sequence of strings")
        _strings(list(tags), "tags")
        if not isinstance(query, str):
            raise ValueError("query must be text")
        results = []
        for record in self._assets:
            text = " ".join([record["id"], record["description"], *record["tags"]]).casefold()
            if ((category is None or record["category"] == category)
                    and set(tags).issubset(record["tags"]) and query.casefold() in text
                    and policy.allows(record) and Path(record["path"]).is_file()):
                results.append(deepcopy(record))
        return results
