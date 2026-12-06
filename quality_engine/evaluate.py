"""Evaluate explicit measurements; never infer missing probe results."""

import copy
import json
import math
from pathlib import Path


EVALUATORS = {}


def register_evaluator(name, evaluator):
    """Register a callable(Context), without replacing an existing evaluator."""
    if not isinstance(name, str) or not name.strip() or name in EVALUATORS or not callable(evaluator):
        raise ValueError("Evaluator requires a unique nonempty name and callable")
    EVALUATORS[name] = evaluator


def _number(value, label, minimum=None, maximum=None, integer=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(label + " must be a finite number")
    try:
        finite = math.isfinite(value)
    except OverflowError:
        finite = False
    if not finite or (integer and not isinstance(value, int)):
        raise ValueError(label + " must be a finite" + (" integer" if integer else " number"))
    if minimum is not None and value < minimum or maximum is not None and value > maximum:
        raise ValueError(label + " out of range")
    return value


def _object(value, allowed, label, required=()):
    if not isinstance(value, dict) or set(value) - set(allowed) or set(required) - set(value):
        raise ValueError(label + " has missing or unknown fields")
    return value


def _json(value):
    """Reject non-JSON values, including non-finite nested provenance."""
    if value is None or isinstance(value, (str, bool)):
        return
    if isinstance(value, (int, float)):
        _number(value, "JSON number")
    elif isinstance(value, list):
        for item in value:
            _json(item)
    elif isinstance(value, dict) and all(isinstance(k, str) for k in value):
        for item in value.values():
            _json(item)
    else:
        raise ValueError("Evidence must contain only JSON values")


def _items(value, label):
    if not isinstance(value, list):
        raise ValueError(label + " must be an array")
    return value


def _interval(item):
    _object(item, ("start", "end"), "interval", ("start", "end"))
    _number(item["start"], "start", 0)
    _number(item["end"], "end", item["start"])
    if item["end"] == item["start"]:
        raise ValueError("interval end must exceed start")
    return item


class Context:
    """Extension seam: use check, metric and issue to preserve report invariants."""

    def __init__(self, evidence, video_id, version, preset):
        self.evidence = evidence
        self.preset = preset
        self.report = {
            "schema_version": "1.0", "video": {"id": video_id, "version": version},
            "issues": [], "metrics": {}, "checks": [], "provenance": {},
            "measurements": copy.deepcopy(evidence),
            "limitations": ["Technical checks do not establish cinematic quality or viewer preference.",
                            "Absent measurements are skipped; supplied provenance is not independently authenticated."],
            "subjective": {"status": "not_evaluated", "note": "Cinematic judgments require human review."},
            "comparison": None,
        }

    def section(self, name, fields):
        if name not in self.evidence:
            return {}
        section = self.evidence[name]
        _object(section, ["provenance"] + list(fields), name, ("provenance",))
        provenance = section["provenance"]
        if not isinstance(provenance, dict):
            raise ValueError(name + " requires provenance")
        for key in ("method", "source"):
            if not isinstance(provenance.get(key), str) or not provenance[key].strip():
                raise ValueError(name + " provenance requires method and source")
        # Registry compatibility compares top-level provenance exactly. Acquisition
        # identity and observed sample extent belong in measurements/issue evidence,
        # not the comparable measurement policy.
        comparable = {"method": provenance["method"]}
        if "policy" in provenance:
            if not isinstance(provenance["policy"], dict):
                raise ValueError(name + " provenance policy must be an object")
            comparable["policy"] = copy.deepcopy(provenance["policy"])
        self.report["provenance"][name] = comparable
        return section

    def check(self, name, status, reason):
        if any(not isinstance(v, str) or not v.strip() for v in (name, reason)):
            raise ValueError("Check name and reason must be nonempty strings")
        if status not in ("passed", "failed", "skipped") or any(c["name"] == name for c in self.report["checks"]):
            raise ValueError("Invalid or duplicate check: " + name)
        self.report["checks"].append({"name": name, "status": status, "reason": reason})

    def metric(self, name, value, unit, method, direction="lower"):
        if any(not isinstance(v, str) or not v.strip() for v in (name, unit, method)):
            raise ValueError("Metric name, unit and method must be nonempty strings")
        _number(value, name)
        if direction not in ("lower", "higher", "target", "informational") or name in self.report["metrics"]:
            raise ValueError("Invalid or duplicate metric: " + name)
        self.report["metrics"][name] = {"value": value, "unit": unit, "method": method, "direction": direction}

    def issue(self, code, measurement, provenance, fix, start=None, end=None, confidence=0.7):
        _number(confidence, "confidence", 0, 1)
        if any(not isinstance(v, str) or not v.strip() for v in (code, fix)):
            raise ValueError("Issue code and fix must be nonempty strings")
        if start is not None or end is not None:
            _number(start, "issue start", 0)
            _number(end, "issue end", start)
        self.report["issues"].append({
            "code": code, "severity": "warning", "evidence": {
                "measurement": copy.deepcopy(measurement), "provenance": copy.deepcopy(provenance)},
            "timecode": {"start": start, "end": end}, "confidence": confidence,
            "method": provenance["method"], "suggested_fix": fix,
        })

    def result(self, name, available, failures, reason="Measured against selected preset"):
        self.check(name, ("failed" if failures else "passed") if available else "skipped",
                   reason if available else "Required measurement not supplied")


def _video(ctx):
    section = ctx.section("video", ("width", "height", "fps", "duration", "video_codec", "audio_codec"))
    for field in ("width", "height", "fps", "duration"):
        if field in section:
            _number(section[field], field, 0, integer=field in ("width", "height"))
    for field in ("video_codec", "audio_codec"):
        if field in section and (not isinstance(section[field], str) or not section[field]):
            raise ValueError(field + " must be a nonempty string")
    tests = [
        ("resolution", "width" in section and "height" in section,
         lambda: section["width"] < ctx.preset["min_width"] or section["height"] < ctx.preset["min_height"],
         "Check render output dimensions."),
        ("fps", "fps" in section, lambda: not ctx.preset["min_fps"] <= section["fps"] <= ctx.preset["max_fps"],
         "Check frame-rate settings."),
        ("duration", "duration" in section, lambda: section["duration"] <= 0, "Check the exported duration."),
        ("video_codec", "video_codec" in section, lambda: section["video_codec"] not in ctx.preset["video_codecs"],
         "Review codec compatibility for the delivery target."),
        ("audio_codec", "audio_codec" in section, lambda: section["audio_codec"] not in ctx.preset["audio_codecs"],
         "Review audio codec compatibility."),
    ]
    for name, available, predicate, fix in tests:
        failed = available and predicate()
        ctx.result("video." + name, available, failed)
        if failed:
            ctx.issue("video." + name, {k: v for k, v in section.items() if k != "provenance"},
                      section["provenance"], fix, confidence=1)
    for field, unit, direction in [("width", "px", "higher"), ("height", "px", "higher"),
                                    ("fps", "fps", "informational"), ("duration", "s", "informational")]:
        if field in section:
            ctx.metric("video." + field, section[field], unit, section["provenance"]["method"], direction)


def _interval_check(ctx, section, field, code, threshold, fix):
    if field not in section:
        ctx.result(code, False, False)
        return
    intervals = [_interval(item) for item in _items(section[field], field)]
    # Union overlapping intervals so durations never double-count a measured span.
    merged = []
    for item in sorted(intervals, key=lambda i: i["start"]):
        if merged and item["start"] <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], item["end"])
        else:
            merged.append([item["start"], item["end"]])
    failures = 0
    for start, end in merged:
        if end - start >= threshold:
            failures += 1
            ctx.issue(code, {"start": start, "end": end}, section["provenance"], fix, start, end)
    ctx.metric(code, sum(end - start for start, end in merged), "s", section["provenance"]["method"])
    ctx.result(code, True, failures)


def _visual(ctx):
    section = ctx.section("visual", ("black_intervals", "freeze_intervals", "cuts"))
    _interval_check(ctx, section, "black_intervals", "visual.black", ctx.preset["black_seconds"],
                    "Review black intervals; intentional fades may be valid.")
    _interval_check(ctx, section, "freeze_intervals", "visual.freeze", ctx.preset["freeze_seconds"],
                    "Inspect repeated frames; a still shot may be intentional.")
    if "cuts" not in section:
        ctx.result("visual.cut", False, False)
        return
    failures = 0
    for cut in _items(section["cuts"], "cuts"):
        _object(cut, ("time", "score"), "cut", ("time", "score"))
        _number(cut["time"], "cut time", 0)
        _number(cut["score"], "cut score", 0, 1)
        if cut["score"] >= ctx.preset["cut_score"]:
            failures += 1
            ctx.issue("visual.cut", cut, section["provenance"],
                      "Review this discontinuity against the intended edit; a cut is not inherently a defect.",
                      cut["time"], cut["time"], confidence=0.5)
    ctx.metric("visual.cut", failures, "count", section["provenance"]["method"])
    ctx.result("visual.cut", True, failures)


def _audio(ctx):
    section = ctx.section("audio", ("peak_dbfs", "rms_dbfs", "silence_intervals", "offset_seconds"))
    _interval_check(ctx, section, "silence_intervals", "audio.silence", ctx.preset["silence_seconds"],
                    "Review silence against the intended soundtrack.")
    for field, code, unit, predicate, value_fn, fix in [
        ("peak_dbfs", "clipping", "dBFS", lambda v: v >= ctx.preset["peak_dbfs"], lambda v: v,
         "Inspect clipped samples and lower gain before encoding."),
        ("rms_dbfs", "loudness", "dB", lambda v: not ctx.preset["min_rms_dbfs"] <= v <= ctx.preset["max_rms_dbfs"],
         lambda v: max(ctx.preset["min_rms_dbfs"] - v, v - ctx.preset["max_rms_dbfs"], 0),
         "Adjust gain after listening; RMS is not integrated LUFS."),
        ("offset_seconds", "sync", "s", lambda v: abs(v) > ctx.preset["sync_seconds"], abs,
         "Review stream timestamps and perceptual synchronization."),
    ]:
        name = "audio." + code
        if field not in section:
            ctx.result(name, False, False)
            continue
        value = _number(section[field], field, maximum=0 if field.endswith("dbfs") else None)
        failed = predicate(value)
        # Loudness metric is distance outside preset band, not a monotonic raw RMS.
        method = section["provenance"]["method"]
        if code == "loudness":
            method += ":band=" + str(ctx.preset["min_rms_dbfs"]) + "," + str(ctx.preset["max_rms_dbfs"])
        ctx.metric(name, value_fn(value), unit, method)
        ctx.result(name, True, failed)
        if failed:
            ctx.issue(name, {field: value}, section["provenance"], fix)


def _subtitles(ctx):
    section = ctx.section("subtitles", ("cues",))
    if "cues" not in section:
        for name in ("timing", "readability", "safe_zone"):
            ctx.result("subtitles." + name, False, False)
        return
    cues = _items(section["cues"], "cues")
    duration = ctx.evidence.get("video", {}).get("duration")
    failures = dict(timing=0, readability=0, safe_zone=0)
    all_boxes = True
    previous_end = 0
    for cue in cues:
        _object(cue, ("start", "end", "text", "x", "y", "width", "height"), "cue", ("start", "end", "text"))
        _interval({"start": cue["start"], "end": cue["end"]})
        if not isinstance(cue["text"], str):
            raise ValueError("cue text must be a string")
        for key in ("x", "y", "width", "height"):
            if key in cue:
                _number(cue[key], "cue " + key, 0, 1)
        has_box = all(k in cue for k in ("x", "y", "width", "height"))
        all_boxes = all_boxes and has_box
        span = cue["end"] - cue["start"]
        margin = ctx.preset["safe_margin"]
        bad = {
            "timing": duration is not None and (cue["end"] > duration or cue["start"] < previous_end),
            "readability": span < ctx.preset["subtitle_min_seconds"] or len(cue["text"]) / span > ctx.preset["subtitle_cps"],
            "safe_zone": has_box and (cue["x"] < margin or cue["y"] < margin or
                                     cue["x"] + cue["width"] > 1 - margin or
                                     cue["y"] + cue["height"] > 1 - margin),
        }
        previous_end = max(previous_end, cue["end"])
        for name, failed in bad.items():
            if failed:
                failures[name] += 1
                ctx.issue("subtitles." + name, cue, section["provenance"],
                          "Review subtitle " + name + " against delivery requirements.", cue["start"], cue["end"])
    for name in failures:
        available = (name != "timing" or duration is not None) and (name != "safe_zone" or all_boxes)
        # Partial boxes cannot certify full safe-zone coverage, even if some issues were detected.
        ctx.result("subtitles." + name, available, failures[name])
        if available:
            ctx.metric("subtitles." + name, failures[name], "count", section["provenance"]["method"])


def _animation(ctx):
    section = ctx.section("animation", ("discontinuities", "foot_sliding"))
    for field, code, magnitude, threshold in [
        ("discontinuities", "continuity", "magnitude", "continuity_distance"),
        ("foot_sliding", "foot_contact", "distance", "foot_slide_distance"),
    ]:
        name = "animation." + code
        if field not in section:
            ctx.result(name, False, False)
            continue
        failures = 0
        maximum = 0
        for item in _items(section[field], field):
            required = ("time", magnitude) if field == "discontinuities" else ("start", "end", magnitude)
            _object(item, required, field, required)
            _number(item[magnitude], magnitude, 0)
            if field == "discontinuities":
                start = end = _number(item["time"], "animation time", 0)
            else:
                _interval({"start": item["start"], "end": item["end"]})
                start, end = item["start"], item["end"]
            maximum = max(maximum, item[magnitude])
            if item[magnitude] > ctx.preset[threshold]:
                failures += 1
                ctx.issue(name, item, section["provenance"],
                          "Inspect scene-space transforms and planted-foot constraints.", start, end)
        ctx.metric(name, maximum, "m", section["provenance"]["method"])
        ctx.result(name, True, failures)


def _resources(ctx):
    section = ctx.section("resources", ("render_seconds", "peak_memory_mb"))
    for field, name, unit, threshold in [("render_seconds", "render_time", "s", "render_seconds"),
                                         ("peak_memory_mb", "memory", "MB", "memory_mb")]:
        code = "resources." + name
        if field not in section:
            ctx.result(code, False, False)
            continue
        value = _number(section[field], field, 0)
        failed = value > ctx.preset[threshold]
        ctx.metric(code, value, unit, section["provenance"]["method"])
        ctx.result(code, True, failed)
        if failed:
            ctx.issue(code, {field: value}, section["provenance"], "Profile resource use before changing render settings.", confidence=1)


def _compare(report, previous):
    if not isinstance(previous, dict) or previous.get("schema_version") != "1.0":
        raise ValueError("Previous report must use schema_version 1.0")
    video = previous.get("video")
    if not isinstance(video, dict) or any(not isinstance(video.get(k), str) or not video[k].strip() for k in ("id", "version")):
        raise ValueError("Previous report requires a video id and version")
    metrics = previous.get("metrics")
    if not isinstance(metrics, dict):
        raise ValueError("Previous report requires a metrics mapping")
    for name, metric in metrics.items():
        _object(metric, ("value", "unit", "method", "direction"), "previous metric", ("value", "unit", "method", "direction"))
        _number(metric["value"], "previous metric " + name)
        if any(not isinstance(metric[k], str) or not metric[k] for k in ("unit", "method")) or metric["direction"] not in ("lower", "higher", "target", "informational"):
            raise ValueError("Invalid previous metric metadata")
    if video.get("id") != report["video"]["id"] or video.get("version") == report["video"]["version"]:
        raise ValueError("Comparison requires identical video id and distinct versions")
    result = {"previous_version": video.get("version"), "metrics": {}}
    for name, current in report["metrics"].items():
        old = previous.get("metrics", {}).get(name)
        if not old or any(old.get(k) != current[k] for k in ("unit", "method", "direction")):
            result["metrics"][name] = {"trend": "not_comparable"}
            continue
        delta = current["value"] - _number(old.get("value"), "previous metric")
        direction = current["direction"]
        trend = "unchanged" if delta == 0 else "not_assessed"
        if delta and direction in ("lower", "higher"):
            trend = "improved" if (delta < 0) == (direction == "lower") else "regressed"
        result["metrics"][name] = {"previous": old["value"], "current": current["value"], "delta": delta, "trend": trend}
    result["missing_metrics"] = sorted(set(previous.get("metrics", {})) - set(report["metrics"]))
    return result


def evaluate(evidence, video_id, version, previous=None):
    """Return a JSON-compatible L3 report from explicit, provenance-bearing evidence."""
    for label, value in (("video_id", video_id), ("version", version)):
        if not isinstance(value, str) or not value.strip():
            raise ValueError(label + " must be a nonempty string")
    _object(evidence, ("preset", "video", "visual", "audio", "subtitles", "animation", "resources"), "evidence")
    _json(evidence)
    evidence = copy.deepcopy(evidence)
    presets = json.loads(Path(__file__).with_name("presets.json").read_text(encoding="utf-8"))
    selected = evidence.get("preset", "default")
    if not isinstance(selected, str) or selected not in presets:
        raise ValueError("Unknown quality preset")
    preset = presets[selected]
    if "extends" in preset:
        preset = {**presets[preset["extends"]], **preset}
    ctx = Context(evidence, video_id, version, preset)
    ctx.report["policy"] = {"preset": selected, "thresholds": copy.deepcopy(preset)}
    for evaluator in tuple(EVALUATORS.values()):
        evaluator(ctx)
    if previous is not None:
        _json(previous)
        ctx.report["comparison"] = _compare(ctx.report, previous)
    return ctx.report


for _name, _evaluator in [("video", _video), ("visual", _visual), ("audio", _audio),
                           ("subtitles", _subtitles), ("animation", _animation), ("resources", _resources)]:
    register_evaluator(_name, _evaluator)
