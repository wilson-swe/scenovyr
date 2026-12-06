"""Standalone output profiles and editable timing data. No Blender/TTS imports."""
from copy import deepcopy
from dataclasses import dataclass
import json
import math
from pathlib import Path
import re
from types import MappingProxyType


@dataclass(frozen=True)
class VideoProfile:
    width: int
    height: int
    fps: int = 30


PROFILES = MappingProxyType({
    "shorts": VideoProfile(1080, 1920),
    "shorts_preview": VideoProfile(540, 960),
    "landscape": VideoProfile(1920, 1080),
    "landscape_preview": VideoProfile(960, 540),
})


def apply_profile(scene, name):
    """Assign render settings to a scene-like object; return the selected profile."""
    try:
        profile = PROFILES[name]
    except (KeyError, TypeError):
        raise ValueError("unknown output profile: {!r}".format(name)) from None
    render = scene.render
    render.resolution_x, render.resolution_y = profile.width, profile.height
    render.resolution_percentage = 100
    render.fps, render.fps_base = profile.fps, 1.0
    render.pixel_aspect_x = render.pixel_aspect_y = 1.0
    render.use_border = render.use_crop_to_border = False
    return profile


def parse_timestamp(value):
    """Return finite nonnegative seconds from numbers, seconds strings or HH:MM:SS,mmm."""
    if isinstance(value, str):
        value = value.strip()
        if ":" in value:
            match = re.fullmatch(r"(\d{2,}):([0-5]\d):([0-5]\d)(?:[,.](\d{1,3}))?", value)
            if not match:
                raise ValueError("invalid subtitle timestamp")
            hours, minutes, seconds, fraction = match.groups()
            try:
                value = int(hours) * 3600 + int(minutes) * 60 + int(seconds)
                value += float("0." + (fraction or "0"))
            except (OverflowError, ValueError):
                raise ValueError("invalid subtitle timestamp") from None
        else:
            try:
                value = float(value)
            except (ValueError, OverflowError):
                raise ValueError("invalid seconds timestamp") from None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("timestamp must be numeric seconds or a timestamp string")
    try:
        seconds = float(value)
    except OverflowError:
        raise ValueError("timestamp must be finite and nonnegative") from None
    if not math.isfinite(seconds) or seconds < 0:
        raise ValueError("timestamp must be finite and nonnegative")
    return seconds


def _text(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("text must be a nonempty string")
    return value


def _provenance(value):
    if not isinstance(value, dict) or value.get("verified") is not True:
        raise ValueError("verified word timing requires explicit verified provenance")
    for key in ("method", "source"):
        _text(value.get(key))


def validate_events(document):
    """Return a normalized deep copy of a version-1 JSON document, or raise ValueError.

    Events may overlap and retain order; unknown JSON extension fields are preserved.
    Explicit means caller-authored, not verified. Only verified_word conveys verification.
    """
    if not isinstance(document, dict) or type(document.get("version")) is not int or document["version"] != 1:
        raise ValueError("event document requires version 1")
    if not isinstance(document.get("events"), list):
        raise ValueError("events must be a list")
    try:
        # Reject non-JSON extensions and nonfinite numbers, even in nested styles.
        json.dumps(document, allow_nan=False)
    except (ValueError, TypeError, OverflowError):
        raise ValueError("event document must contain finite JSON data") from None
    result = deepcopy(document)
    for event in result["events"]:
        if not isinstance(event, dict):
            raise ValueError("each event must be an object")
        event["start"] = parse_timestamp(event.get("start"))
        event["end"] = parse_timestamp(event.get("end"))
        if event["start"] >= event["end"]:
            raise ValueError("event requires start < end")
        _text(event.get("text"))
        for key in ("anchor", "style"):
            if key in event and not isinstance(event[key], dict):
                raise ValueError(key + " must be an object when supplied")
        source = event.setdefault("timing_source", "explicit")
        if source not in ("explicit", "estimated", "verified_word"):
            raise ValueError("unknown timing_source")
        if "verified" in event:
            raise ValueError("use timing_source and provenance, not a verified flag")
        if source == "verified_word":
            _provenance(event.get("provenance"))
        elif "provenance" in event:
            raise ValueError("provenance is reserved for verified_word timing")
    return result


def read_events(source):
    """Read and validate UTF-8 JSON from a path or an open text stream."""
    if hasattr(source, "read"):
        return validate_events(json.load(source))
    with Path(source).open(encoding="utf-8") as stream:
        return validate_events(json.load(stream))


def write_events(destination, document):
    """Validate before opening/writing; emit editable UTF-8 JSON to path or stream.

    Path writes overwrite existing content and are not atomic. Caller owns stream position.
    """
    encoded = json.dumps(validate_events(document), ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if hasattr(destination, "write"):
        destination.write(encoded)
    else:
        Path(destination).write_text(encoded, encoding="utf-8")


def _duration(value):
    duration = parse_timestamp(value)
    if duration <= 0:
        raise ValueError("audio duration must be positive")
    return duration


def estimate_word_events(text, duration_seconds):
    """Uniform word durations are a convenience estimate, NEVER verified alignment."""
    words = _text(text).split()
    duration = _duration(duration_seconds)
    return validate_events({"version": 1, "events": [
        {"start": duration * index / len(words),
         "end": duration * (index + 1) / len(words),
         "text": word, "timing_source": "estimated"}
        for index, word in enumerate(words)
    ]})


def narration_events(manifest, text, *, words=None, provenance=None):
    """Adapt a complete narration manifest plus separately supplied original text.

    No transcript or words are inferred from the manifest. Optional word events must
    have caller-attested verified provenance; this module cannot verify alignment itself.
    """
    _text(text)
    if not isinstance(manifest, dict) or manifest.get("status") != "complete":
        raise ValueError("narration manifest status must be complete")
    audio = manifest.get("audio")
    if not isinstance(audio, dict):
        raise ValueError("narration manifest requires audio.duration_seconds")
    duration = _duration(audio.get("duration_seconds"))
    if words is None:
        if provenance is not None:
            raise ValueError("provenance requires word events")
        events = [{"start": 0., "end": duration, "text": text, "timing_source": "estimated"}]
    else:
        _provenance(provenance)
        if not isinstance(words, list) or not words:
            raise ValueError("words must be a nonempty list of event objects")
        events = []
        for word in words:
            if not isinstance(word, dict):
                raise ValueError("word must be an event object")
            event = deepcopy(word)
            event.update(timing_source="verified_word", provenance=deepcopy(provenance))
            events.append(event)
    result = validate_events({"version": 1, "events": events})
    if any(event["end"] > duration for event in result["events"]):
        raise ValueError("event exceeds narration duration")
    return result
