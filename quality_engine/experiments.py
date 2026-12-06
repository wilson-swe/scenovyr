"""Conservative experiment evidence over the L3 dictionary seam (stdlib only).

No evaluator import, production mutation, cinematic score, or promotion mechanism.
The caller selects the baseline and a dedicated, trusted local evidence root.
"""
import hashlib
import json
import math
import os
from pathlib import Path
import re


_SEVERITIES = {"info": 0, "warning": 1, "error": 2, "critical": 3}
_DIRECTIONS = {"lower": -1, "higher": 1, "lower_is_better": -1,
               "higher_is_better": 1, "minimize": -1, "maximize": 1,
               "informational": 0, "target": 0}
_STATUSES = {"pass": 2, "passed": 2, "fail": 1, "failed": 1,
             "skip": 0, "skipped": 0, "unavailable": 0, "not_available": 0,
             "unsupported": 0, "error": 0}


def _json_value(value):
    """Reject non-JSON and nonfinite data everywhere, including metadata."""
    if value is None or isinstance(value, (str, bool, int)):
        return
    if isinstance(value, float) and math.isfinite(value):
        return
    if isinstance(value, list):
        for item in value:
            _json_value(item)
        return
    if isinstance(value, dict) and all(isinstance(k, str) for k in value):
        for item in value.values():
            _json_value(item)
        return
    raise ValueError("Evidence must contain only finite JSON values")


def _text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(label + " must be a nonempty string")


def _number(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(label + " must be a finite number")
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError(label + " must be a finite number")


def _report(report):
    _json_value(report)
    if not isinstance(report, dict) or report.get("schema_version") != "1.0":
        raise ValueError("Expected L3 report schema_version '1.0'")
    video = report.get("video")
    if not isinstance(video, dict):
        raise ValueError("Missing video identity")
    for key in ("id", "version"):
        _text(video.get(key), "video." + key)
    metrics = report.get("metrics")
    if not isinstance(metrics, dict):
        raise ValueError("metrics must be a mapping")
    for name, metric in metrics.items():
        _text(name, "metric name")
        if not isinstance(metric, dict):
            raise ValueError("metric must be an object")
        _number(metric.get("value"), "metric value")
        for field in ("unit", "method"):
            _text(metric.get(field), "metric " + field)
        if not isinstance(metric.get("direction"), str) or metric["direction"] not in _DIRECTIONS:
            raise ValueError("Unknown metric direction")
    checks = report.get("checks")
    if not isinstance(checks, list):
        raise ValueError("checks must be a list")
    names = set()
    for check in checks:
        if not isinstance(check, dict):
            raise ValueError("check must be an object")
        _text(check.get("name"), "check name")
        if check["name"] in names:
            raise ValueError("Duplicate check name")
        names.add(check["name"])
        if not isinstance(check.get("status"), str) or check["status"] not in _STATUSES:
            raise ValueError("Unknown check status")
        _text(check.get("reason"), "check reason")
    issues = report.get("issues")
    if not isinstance(issues, list):
        raise ValueError("issues must be a list")
    for issue in issues:
        if not isinstance(issue, dict):
            raise ValueError("issue must be an object")
        for key in ("code", "method", "suggested_fix"):
            _text(issue.get(key), "issue " + key)
        if not isinstance(issue.get("severity"), str) or issue["severity"] not in _SEVERITIES:
            raise ValueError("Unknown issue severity")
        if not issue.get("evidence"):
            raise ValueError("Issue must include producer-supplied evidence")
        _number(issue.get("confidence"), "issue confidence")
        if not 0 <= issue["confidence"] <= 1:
            raise ValueError("Issue confidence must be between 0 and 1")
        if "timecode" not in issue:
            raise ValueError("Missing issue timecode (use null for global issues)")
        timecode = issue["timecode"]
        if timecode is not None:
            if not isinstance(timecode, dict):
                raise ValueError("timecode must be an object or null")
            if set(("start", "end")) <= set(timecode) and timecode["start"] is None and timecode["end"] is None:
                continue  # L3 spelling for a global (non-temporal) issue.
            for key in ("start", "end"):
                _number(timecode.get(key), "timecode " + key)
            if not 0 <= timecode["start"] <= timecode["end"]:
                raise ValueError("Invalid issue timecode interval")
    return report


def _metadata_matches(before, after):
    return all((key in before) == (key in after) and before.get(key) == after.get(key)
               for key in ("policy", "provenance"))


def _issue_nonworse(old, new):
    """Do not infer a direction for arbitrary changed producer evidence."""
    if old["code"] != new["code"] or old["method"] != new["method"]:
        return False
    if not _metadata_matches(old, new) or old["evidence"] != new["evidence"]:
        return False
    if _SEVERITIES[new["severity"]] > _SEVERITIES[old["severity"]]:
        return False
    # Lower confidence is not evidence that a defect went away.
    if old["confidence"] != new["confidence"]:
        return False
    a, b = old["timecode"], new["timecode"]
    if a is None or b is None or a["start"] is None or b["start"] is None:
        return a == b
    return a["start"] <= b["start"] <= b["end"] <= a["end"]


def _match_issues(before, after):
    """Bipartite matching prevents one old issue covering multiple new defects."""
    owners = {}

    def assign(new_index, visited):
        for old_index, old in enumerate(before):
            if old_index in visited or not _issue_nonworse(old, after[new_index]):
                continue
            visited.add(old_index)
            if old_index not in owners or assign(owners[old_index], visited):
                owners[old_index] = new_index
                return True
        return False

    matched = all(assign(i, set()) for i in range(len(after)))
    return matched, owners


def compare(before, after):
    """Return measured nonregression, never automatic production approval.

    Malformed/nonfinite evidence raises ValueError. Well-formed but incompatible
    pairs return a rejected decision with explicit reasons. Inputs are not changed.
    """
    _report(before)
    _report(after)
    regressions, improvements = [], []
    if before["video"]["id"] != after["video"]["id"]:
        regressions.append("Different video identifiers")
    if before["video"]["version"] == after["video"]["version"]:
        regressions.append("Comparison requires distinct video versions")
    if not _metadata_matches(before, after):
        regressions.append("Report policy/provenance differs or is missing")
    measured = bool(before["metrics"])
    for name, old in before["metrics"].items():
        new = after["metrics"].get(name)
        if new is None:
            regressions.append("Missing metric: " + name)
            continue
        if any(old[k] != new[k] for k in ("unit", "method", "direction")) or not _metadata_matches(old, new):
            regressions.append("Incompatible metric: " + name)
            continue
        direction = _DIRECTIONS[old["direction"]]
        if new["value"] != old["value"]:
            if direction == 0:
                regressions.append("Changed nonmonotonic metric cannot establish nonregression: " + name)
            else:
                improved = (new["value"] > old["value"]) == (direction == 1)
                (improvements if improved else regressions).append("Metric: " + name)
    new_checks = {c["name"]: c for c in after["checks"]}
    for old in before["checks"]:
        name = old["name"]
        new = new_checks.get(name)
        measured = measured or _STATUSES[old["status"]] > 0
        if new is None:
            regressions.append("Missing check: " + name)
            continue
        if old.get("method") != new.get("method") or not _metadata_matches(old, new):
            regressions.append("Incompatible check: " + name)
        a, b = _STATUSES[old["status"]], _STATUSES[new["status"]]
        if b < a:
            regressions.append("Reduced coverage or worsened check: " + name)
        elif a > 0 and b > a:
            improvements.append("Check: " + name)
    for name, check in new_checks.items():
        if name not in {c["name"] for c in before["checks"]} and _STATUSES[check["status"]] == 1:
            regressions.append("New failed check: " + name)
    if not measured:
        regressions.append("No baseline measurements or executed checks")
    matched, owners = _match_issues(before["issues"], after["issues"])
    if not matched:
        regressions.append("New, worsened, or incompatible issue evidence")
    else:
        if len(after["issues"]) < len(before["issues"]):
            improvements.append("Resolved issues")
        for old_index, new_index in owners.items():
            old, new = before["issues"][old_index], after["issues"][new_index]
            if old["severity"] != new["severity"] or old["timecode"] != new["timecode"]:
                improvements.append("Reduced issue: " + old["code"])
    accepted = not regressions
    improved = accepted and bool(improvements)
    return {"schema_version": "1.0", "accepted": accepted, "improved": improved,
            "status": "rejected" if not accepted else "improved" if improved else "unchanged",
            "regressions": regressions, "improvements": improvements,
            "production_approved": False,
            "meaning": "Measured nonregression only; producer-supplied evidence, not independent verification or cinematic judgment"}


def proposals(report):
    """Suggest only fixes attached to measured defects; never claim tested success."""
    _report(report)
    return [{"code": issue["code"], "severity": issue["severity"],
             "suggested_fix": issue["suggested_fix"],
             "evidence": json.loads(_bytes(issue).decode("utf-8")),
             "tested_scope": [], "requires_approval": True,
             "independently_verified": False} for issue in report["issues"]]


def _bytes(value):
    _json_value(value)
    return (json.dumps(value, sort_keys=True, indent=2, ensure_ascii=True, allow_nan=False) + "\n").encode("utf-8")


def _root_path(root):
    if not isinstance(root, (str, os.PathLike)) or not os.fspath(root):
        raise ValueError("An explicit experiment root is required")
    path = Path(os.path.abspath(root))
    for component in (path,) + tuple(path.parents):
        if component.is_symlink():
            raise ValueError("Experiment root must not traverse symlinks")
    if not path.parent.is_dir():
        raise ValueError("Experiment root parent must already exist")
    if path.exists() and not path.is_dir():
        raise ValueError("Experiment root must be a directory")
    return path


def record_experiment(root, experiment_id, before, after, hypothesis, scope):
    """Create one new immutable-by-API experiment directory; never overwrite.

    Each record has canonical JSON snapshots with SHA-256 byte hashes. Rejected
    candidates retain the caller's before snapshot as baseline. No mutable global
    baseline pointer exists: callers must choose their previously accepted input.
    A root must be local and trusted; concurrent hostile filesystem mutation is
    outside this API's threat model. Partial I/O failure is retained, not deleted;
    that ID remains reserved and must never be reused.
    """
    if not isinstance(experiment_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", experiment_id):
        raise ValueError("Invalid experiment ID; use 1-128 letters, digits, dots, underscores or hyphens")
    _text(hypothesis, "hypothesis")
    if not isinstance(scope, dict):
        raise ValueError("scope must be a JSON object")
    _json_value(scope)
    result = compare(before, after)
    root = _root_path(root)
    snapshots = {"before": _bytes(before), "after": _bytes(after)}
    record = {"schema_version": "1.0", "experiment_id": experiment_id,
              "video_id": before["video"]["id"], "hypothesis": hypothesis,
              "scope": scope, "tested_scope": scope if result["improved"] else {},
              "comparison": result, "production_approved": False,
              "baseline_version": (after if result["accepted"] else before)["video"]["version"],
              "baseline_snapshot": "after" if result["accepted"] else "before",
              "snapshots": {label: {"path": label + ".json", "sha256": hashlib.sha256(data).hexdigest()}
                            for label, data in snapshots.items()},
              "evidence_authority": "producer-supplied; hashes establish byte identity, not truth",
              "successful_fix": {"hypothesis": hypothesis, "tested_scope": scope}
                                if result["improved"] else None}
    payload = _bytes(record)
    root.mkdir(exist_ok=True)
    directory = root / experiment_id
    directory.mkdir()  # Atomic reservation; existing directories/files/symlinks fail closed.
    for label, data in list(snapshots.items()) + [("record", payload)]:
        path = directory / (label + ".json")
        with path.open("xb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        path.chmod(0o444)
    # Return detached JSON data, not aliases to caller-owned scope/evidence.
    return json.loads(payload)
