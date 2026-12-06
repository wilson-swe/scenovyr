"""Optional bounded FFmpeg adapter. No render, inference, or production imports."""

import array
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import sys

from .evaluate import _number


_FLOAT = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?"


def _run(args, timeout):
    try:
        result = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True,
                                timeout=timeout, check=False, shell=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError("Media tool failed or exceeded timeout") from exc
    if result.returncode:
        detail = result.stderr.decode("utf-8", errors="replace")[-1000:]
        raise ValueError("Media tool rejected input: " + detail)
    return result


def _finite(value, label):
    if isinstance(value, bool):
        raise ValueError("Invalid media " + label)
    try:
        value = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("Invalid media " + label) from exc
    return _number(value, label)


def _rate(value):
    if not isinstance(value, str):
        raise ValueError("Missing media frame rate")
    parts = value.split("/")
    if len(parts) == 2:
        numerator, denominator = (_finite(p, "frame rate") for p in parts)
        if denominator == 0:
            raise ValueError("Invalid media frame rate denominator")
        return numerator / denominator
    return _finite(value, "frame rate")


def _events(log, start_key, end_key, cap):
    """Close unfinished intervals at sample end (not full media duration)."""
    events = re.finditer(r"(?:" + start_key + "|" + end_key + r"):\s*(" + _FLOAT + ")", log)
    intervals = []
    start = None
    for event in events:
        value = min(cap, max(0, _finite(event.group(1), "event time")))
        if event.group(0).startswith(start_key):
            start = value
        elif start is not None:
            if value > start:
                intervals.append({"start": start, "end": value})
            start = None
    if start is not None and cap > start:
        intervals.append({"start": start, "end": cap})
    return intervals


def _pcm_measurements(data, rate):
    samples = array.array("h")
    if len(data) % 2:
        raise ValueError("Truncated PCM output")
    samples.frombytes(data)
    if sys.byteorder != "little":
        samples.byteswap()
    if not samples:
        return {}
    peak = max(abs(s) for s in samples) / 32768
    rms = math.sqrt(sum((s / 32768) ** 2 for s in samples) / len(samples))
    intervals = []
    start = None
    # Consecutive samples below -50 dBFS; short zero crossings are ignored.
    for index, sample in enumerate(samples):
        if abs(sample) / 32768 < 10 ** (-50 / 20):
            if start is None:
                start = index
        elif start is not None:
            if (index - start) / rate >= 0.1:
                intervals.append({"start": start / rate, "end": index / rate})
            start = None
    if start is not None and (len(samples) - start) / rate >= 0.1:
        intervals.append({"start": start / rate, "end": len(samples) / rate})
    return {"peak_dbfs": 20 * math.log10(max(peak, 1e-6)),
            "rms_dbfs": 20 * math.log10(max(rms, 1e-6)), "silence_intervals": intervals}


def measure_media(path, *, max_seconds=3, timeout=10, max_bytes=25_000_000):
    """Measure a small local file, sampling at most ten seconds from its start.

    At most three subprocesses, each with its own timeout (maximum 30 seconds).
    Input <=25 MB, <=4096 pixels per dimension, <=120 FPS. Video analysis is
    downsampled to 160x90 at 10 FPS; audio to mono PCM at 8 kHz. Nothing is written.
    Missing streams and unavailable timestamps are omitted, never invented.
    """
    _number(max_seconds, "max_seconds", 0.1, 10)
    _number(timeout, "timeout", 0.1, 30)
    _number(max_bytes, "max_bytes", 1, 25_000_000, integer=True)
    try:
        path = Path(path).resolve(strict=True)
        if not path.is_file() or path.stat().st_size > max_bytes:
            raise ValueError("Media must be a regular file within max_bytes")
    except (OSError, TypeError) as exc:
        raise ValueError("Media path must identify an existing local file") from exc
    ffprobe, ffmpeg = shutil.which("ffprobe"), shutil.which("ffmpeg")
    if not ffprobe or not ffmpeg:
        raise ValueError("Optional ffprobe and ffmpeg executables are required")
    probe = _run([ffprobe, "-v", "error", "-max_alloc", "67108864",
                  "-protocol_whitelist", "file,pipe", "-show_entries",
                  "format=duration:stream=codec_type,codec_name,width,height,avg_frame_rate,start_time,duration",
                  "-of", "json", str(path)], timeout)
    try:
        metadata = json.loads(probe.stdout)
        if not isinstance(metadata, dict) or not isinstance(metadata.get("format", {}), dict):
            raise ValueError("Invalid metadata")
        streams = metadata["streams"]
        if not isinstance(streams, list) or any(not isinstance(s, dict) for s in streams):
            raise ValueError("Invalid streams")
    except (ValueError, KeyError, TypeError) as exc:
        raise ValueError("Invalid ffprobe JSON") from exc
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    source = str(path)
    result = {"video": {"provenance": {
        "source": source, "method": "ffprobe-stream-metadata-v1",
        "limitations": ["Container and stream metadata, not a full decode verification."]}}}
    info = result["video"]
    duration = metadata.get("format", {}).get("duration")
    if duration not in (None, "N/A"):
        info["duration"] = _number(_finite(duration, "duration"), "duration", 0)
    sample_seconds = min(max_seconds, info.get("duration", max_seconds))
    if sample_seconds <= 0:
        raise ValueError("Cannot sample empty media")
    if video:
        for field in ("width", "height"):
            info[field] = _number(video.get(field), field, 1, 4096, integer=True)
        fps = _rate(video.get("avg_frame_rate"))
        info["fps"] = _number(fps, "fps", 0.01, 120)
        if isinstance(video.get("codec_name"), str) and video["codec_name"]:
            info["video_codec"] = video["codec_name"]
    if audio and isinstance(audio.get("codec_name"), str) and audio["codec_name"]:
        info["audio_codec"] = audio["codec_name"]
    common = [ffmpeg, "-nostdin", "-hide_banner", "-v", "info", "-max_alloc", "67108864",
              "-threads", "1", "-protocol_whitelist", "file,pipe", "-i", str(path),
              "-t", str(sample_seconds)]
    if video:
        filters = ("setpts=PTS-STARTPTS,scale=160:90,fps=10,"
                   "blackdetect=d=0.1:pix_th=0.1,freezedetect=n=-50dB:d=0.3,scdet=t=40")
        decoded = _run(common + ["-map", "0:v:0", "-an", "-sn", "-dn", "-vf", filters,
                                 "-filter_threads", "1", "-f", "null", "-"], timeout)
        log = decoded.stderr.decode("utf-8", errors="replace")
        cuts = []
        for match in re.finditer(r"lavfi\.scd\.score:\s*(" + _FLOAT + r"),\s*lavfi\.scd\.time:\s*(" + _FLOAT + ")", log):
            score, time = (_finite(v, "scene cut") for v in match.groups())
            cuts.append({"time": max(0, min(time, sample_seconds)), "score": max(0, min(score / 100, 1))})
        result["visual"] = {
            "provenance": {"source": source, "method": "ffmpeg-black-freeze-scd-160x90-10fps-v1",
                           "sampled_seconds": sample_seconds,
                           "policy": {"max_seconds": max_seconds, "width": 160, "height": 90, "fps": 10},
                           "limitations": ["Only the initial sampled window; 100ms temporal resolution.",
                                           "Downsampling may hide small defects; fades, stills and cuts can be intentional."]},
            "black_intervals": _events(log, "black_start", "black_end", sample_seconds),
            "freeze_intervals": _events(log, "freeze_start", "freeze_end", sample_seconds),
            "cuts": cuts,
        }
    if audio:
        rate = 8000
        decoded = _run(common + ["-v", "error", "-map", "0:a:0", "-vn", "-sn", "-dn",
                                 "-ac", "1", "-ar", str(rate), "-acodec", "pcm_s16le", "-f", "s16le", "-"], timeout)
        if len(decoded.stdout) > math.ceil(sample_seconds * rate) * 2 + 4096:
            raise ValueError("PCM output exceeded sample budget")
        measurements = _pcm_measurements(decoded.stdout, rate)
        if measurements:
            measurements["provenance"] = {
                "source": source, "method": "ffmpeg-mono-s16le-8000hz-v1",
                "sampled_seconds": len(decoded.stdout) / (rate * 2),
                "policy": {"max_seconds": max_seconds, "sample_rate": rate, "channels": 1},
                "limitations": ["Mono downmix can hide channel-specific clipping or cancellation.",
                                "RMS is not LUFS or true peak; dBFS is floored at -120.",
                                "Stream start offset is not perceptual lip-sync evidence."]}
            if video and audio.get("start_time") not in (None, "N/A") and video.get("start_time") not in (None, "N/A"):
                measurements["offset_seconds"] = _finite(audio["start_time"], "audio start") - _finite(video["start_time"], "video start")
            result["audio"] = measurements
    return result
