"""Deterministic structured-event scheduling, independent of audio rendering."""
import math
from pathlib import Path

from .library import finite_number


def _gain(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError("gain_db must be finite")
    return value


def _options(options):
    if not isinstance(options, dict):
        raise ValueError("clip options must be an object")
    return dict(gain_db=_gain(options.get("gain_db", 0)),
                fade_in=finite_number(options.get("fade_in", 0), "fade_in"),
                fade_out=finite_number(options.get("fade_out", 0), "fade_out"))


def build_timeline(library, *, duration, format="shorts", events=(), narration=(),
                   policy=None):
    """Build a JSON-serializable timeline; see docs/audio-library.md for schemas.

    Narration intervals are ducking inputs, not a claim of word alignment. No
    audio is modified. Effects must fit; narration is never silently truncated.
    """
    finite_number(duration, "scene duration", positive=True)
    if format not in ("shorts", "landscape"):
        raise ValueError("format must be shorts or landscape")
    result = dict(duration=duration, format=format, clips=[], narration_intervals=[],
                  attributions=[], warnings=[])

    def bounds(start, length):
        finite_number(start, "start")
        finite_number(length, "clip duration", positive=True)
        if start + length > duration:
            raise ValueError("clip exceeds scene bounds")

    def clip(asset_id, path, layer, start, length, options, loop=False):
        bounds(start, length)
        opts = _options(options)
        if opts["fade_in"] + opts["fade_out"] > length:
            raise ValueError("fades exceed clip duration")
        result["clips"].append(dict(asset_id=asset_id, path=str(Path(path).resolve()),
                                    layer=layer, start=start, duration=length, loop=loop, **opts))

    def select(category, tags):
        matches = library.search(category=category, tags=tags, policy=policy)
        if not matches:
            result["warnings"].append(f"No usable asset: {category} [{', '.join(tags)}]")
            return None
        return matches[0]

    def effect(category, tags, layer, start, options, length=None, loop=False):
        selected = select(category, tags)
        if selected is None:
            return
        clip(selected["id"], selected["path"], layer, start,
             selected["duration"] if length is None else length, options, loop)
        attribution = selected["attribution"]
        if attribution and attribution not in result["attributions"]:
            result["attributions"].append(attribution)

    for index, item in enumerate(narration):
        if not isinstance(item, dict):
            raise ValueError("narration item must be an object")
        path = item.get("path")
        if not isinstance(path, str) or not path.strip() or not Path(path).is_file():
            raise ValueError("narration path must reference an existing local file")
        start, length = item.get("start"), item.get("duration")
        clip(f"narration-{index}", path, "narration", start, length, item)
        result["narration_intervals"].append([start, start + length])

    for event in events:
        if not isinstance(event, dict):
            raise ValueError("event must be an object")
        kind = event.get("type")
        start = finite_number(event.get("start"), "event start")
        if start >= duration:
            raise ValueError("event start must be within scene")
        _options(event)
        if kind == "walking":
            end = finite_number(event.get("end"), "walking end")
            if not start < end <= duration:
                raise ValueError("walking end must follow start within scene")
            if ("contacts" in event) == ("cadence" in event):
                raise ValueError("walking requires exactly one of contacts or cadence")
            if "contacts" in event:
                contacts = event["contacts"]
                if not isinstance(contacts, list) or not contacts:
                    raise ValueError("contacts must be a nonempty list")
                previous = None
                for contact in contacts:
                    finite_number(contact, "contact time")
                    if not start <= contact < end or (previous is not None and contact <= previous):
                        raise ValueError("contacts must be increasing within [start, end)")
                    previous = contact
            else:
                cadence = finite_number(event["cadence"], "cadence seconds per step", positive=True)
                count = math.ceil((end - start) / cadence)
                if count > 100000:
                    raise ValueError("walking exceeds 100000 contacts; split the scene")
                contacts = (start + i * cadence for i in range(count) if start + i * cadence < end)
            for contact in contacts:
                effect("footsteps", [], "foley", contact, event)
        elif kind == "door":
            effect("doors", ["handle"], "foley", start, event)
            effect("doors", ["hinge"], "foley", start, event)
        elif kind == "safe_unlock":
            effect("metallic_impacts", ["unlock"], "foley", start, event)
        elif kind == "reveal":
            effect("suspense_effects", ["reveal"], "transition", start, event)
        elif kind == "outdoor":
            end = finite_number(event.get("end"), "outdoor end")
            if not start < end <= duration:
                raise ValueError("outdoor end must follow start within scene")
            environment = event.get("environment", "wind")
            if environment not in ("wind", "birds", "city"):
                raise ValueError("environment must be wind, birds, or city")
            effect("environmental", [environment], "ambience", start, event, end - start, True)
        else:
            raise ValueError(f"unknown event type: {kind}")
    result["clips"].sort(key=lambda item: item["start"])
    result["narration_intervals"].sort()
    result["attributions"] = sorted(set(result["attributions"]))
    return result
