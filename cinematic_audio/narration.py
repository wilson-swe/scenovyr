"""Read existing PCM WAV narration bundles without generating or changing audio."""
import json
import math
import wave
from pathlib import Path


def load_narration(wav_path, manifest_path=None, *, segments=None):
    """Return path, WAV facts, unmodified metadata and utterance intervals (not words).

    Explicit segments are [start, end] pairs in seconds relative to this WAV.
    Otherwise manifest ``segments`` pairs are used, or the whole WAV is active.
    """
    path = Path(wav_path).resolve(strict=True)
    with wave.open(str(path), 'rb') as stream:
        frames, rate = stream.getnframes(), stream.getframerate()
        channels = stream.getnchannels()
    duration = frames / rate
    if not frames:
        raise ValueError('Narration WAV is empty')
    metadata = {} if manifest_path is None else json.loads(Path(manifest_path).read_bytes())
    if metadata.get('status', 'complete') != 'complete':
        raise ValueError('Narration manifest must be complete')
    audio = metadata.get('audio', {})
    for key, actual, tolerance in (('duration_seconds', duration, 1 / rate),
                                    ('sample_rate', rate, 0), ('frames', frames, 0)):
        if key in audio:
            if isinstance(audio[key], bool) or not isinstance(audio[key], (int, float)):
                raise ValueError('Narration metadata must contain JSON numbers')
            value = float(audio[key])
            if not math.isfinite(value) or abs(value - actual) > tolerance:
                raise ValueError('Narration manifest disagrees with WAV: ' + key)
    intervals = segments if segments is not None else metadata.get('segments', [[0, duration]])
    result = []
    for pair in intervals:
        if len(pair) != 2:
            raise ValueError('Segments must be [start, end] pairs')
        if any(isinstance(value, bool) or not isinstance(value, (int, float)) for value in pair):
            raise ValueError('Narration times must be JSON numbers')
        start, end = map(float, pair)
        if not all(map(math.isfinite, (start, end))) or not 0 <= start < end <= duration:
            raise ValueError('Narration segment is outside WAV duration')
        result.append([start, end])
    return {'path': str(path), 'duration': duration, 'sample_rate': rate,
            'frames': frames, 'channels': channels, 'metadata': metadata,
            'intervals': result}
