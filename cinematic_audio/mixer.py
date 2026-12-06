"""Independent, bounded-thread FFmpeg audio mastering. No asset discovery or TTS."""
import json
import math
import re
import subprocess
import tempfile
from pathlib import Path

LAYERS = ('narration', 'ambience', 'effects', 'foley', 'transition')


def _number(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(name + ' must be a JSON number')
    value = float(value)
    if not math.isfinite(value):
        raise ValueError(name + ' must be finite')
    return value


def _run(arguments):
    result = subprocess.run(arguments, capture_output=True, text=True)
    if result.returncode:
        raise ValueError('Audio command failed: ' + result.stderr[-3000:])
    return result


def _ffmpeg(*arguments):
    return _run(['ffmpeg', '-nostdin', '-hide_banner', '-threads', '2',
                 '-filter_threads', '2', '-filter_complex_threads', '2', *arguments])


def _probe(path):
    info = json.loads(_run(['ffprobe', '-v', 'error', '-show_streams', '-show_format',
                            '-of', 'json', str(path)]).stdout)
    streams = [s for s in info['streams'] if s['codec_type'] == 'audio']
    if len(streams) != 1:
        raise ValueError('Expected exactly one audio stream')
    return streams[0], _number(float(info['format']['duration']), 'source duration')


def _metrics(path, target, peak):
    result = _ffmpeg('-i', str(path), '-af',
                     f'loudnorm=I={target}:TP={peak}:LRA=11:print_format=json',
                     '-f', 'null', '-')
    matches = re.findall(r'\{[^{}]*"input_i"[^{}]*\}', result.stderr)
    if not matches:
        raise ValueError('Missing loudness metrics')
    metrics = json.loads(matches[-1])
    for key in ('input_i', 'input_tp', 'input_lra', 'input_thresh', 'target_offset'):
        metrics[key] = _number(float(metrics[key]), key)
    return metrics


def mix(timeline, output, *, base_dir=None, layer_gains=None,
        duck_db=-14, target_lufs=-16, true_peak_db=-2):
    """Export a NEW .m4a; return measured encoded facts and mastering warnings.

    Clip and layer gains are dB. Source narration must fit whole (no looping or
    trimming). Overlapping clips with complementary fades form crossfades.
    Explicit narration_intervals override whole-clip activity for ambience ducking.
    """
    output = Path(output).absolute()
    if output.exists():
        raise FileExistsError(output)
    if output.suffix.lower() != '.m4a':
        raise ValueError('Output must be .m4a')
    duration = _number(timeline['duration'], 'duration')
    if duration <= 0 or timeline.get('format') not in ('shorts', 'landscape'):
        raise ValueError('Positive duration and shorts/landscape format required')
    target = _number(target_lufs, 'target_lufs')
    peak = _number(true_peak_db, 'true_peak_db')
    duck = _number(duck_db, 'duck_db')
    if not -24 <= target <= -14 or not -9 <= peak <= -2 or not -60 <= duck <= 0:
        raise ValueError('Mastering settings outside conservative range')
    gains = dict(layer_gains or {})
    if set(gains) - set(LAYERS):
        raise ValueError('Unknown layer gain')
    gains = {key: _number(value, 'layer gain') for key, value in gains.items()}
    base = Path(base_dir or Path.cwd())
    clips, voice = [], []
    for original in timeline['clips']:
        clip = dict(original)
        path = Path(clip['path'])
        clip['path'] = (base / path).resolve(strict=True)
        if clip['path'] == output.resolve():
            raise ValueError('Output cannot be an input')
        if not isinstance(clip.get('loop', False), bool):
            raise ValueError('loop must be boolean')
        if clip['layer'] not in LAYERS:
            raise ValueError('Unknown layer')
        for key, default in (('start', 0), ('duration', None), ('gain_db', 0),
                             ('fade_in', 0), ('fade_out', 0)):
            clip[key] = _number(clip.get(key, default), key)
        start, length = clip['start'], clip['duration']
        if start < 0 or length <= 0 or start + length > duration + 1e-8:
            raise ValueError('Clip outside timeline')
        if any(not 0 <= clip[key] <= length for key in ('fade_in', 'fade_out')):
            raise ValueError('Fade outside clip')
        _, source_length = _probe(clip['path'])
        if clip['layer'] == 'narration':
            if clip.get('loop') or abs(length - source_length) > 1 / 48000:
                raise ValueError('Narration must not be trimmed or looped')
            voice.append([start, start + length])
        elif not clip.get('loop') and length > source_length + 1 / 48000:
            raise ValueError('Clip exceeds source without loop')
        # Decode and measure each input, not just the sum: silence/nonfinite is invalid.
        _metrics(clip['path'], target, peak)
        clips.append(clip)
    if not clips:
        raise ValueError('At least one audible clip required')
    intervals = []
    for pair in timeline.get('narration_intervals', voice):
        if len(pair) != 2:
            raise ValueError('Narration intervals must be pairs')
        start, end = (_number(value, 'narration interval') for value in pair)
        if not 0 <= start < end <= duration:
            raise ValueError('Narration interval outside timeline')
        intervals.append([start, end])
    arguments, filters = [], []
    for index, clip in enumerate(clips):
        if clip.get('loop'):
            arguments += ['-stream_loop', '-1']
        arguments += ['-i', str(clip['path'])]
        chain = (f'[{index}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,'
                 f'atrim=duration={clip["duration"]},asetpts=PTS-STARTPTS,'
                 f'volume={clip["gain_db"] + gains.get(clip["layer"], 0)}dB')
        if clip['layer'] == 'ambience' and intervals:
            # 50 ms attack ahead of voice and 150 ms recovery; max prevents double ducking.
            envelopes = [f'max(0,min(1,min((t-({a}-0.05))/0.05,({b}+0.15-t)/0.15)))'
                         for a, b in ((a - clip['start'], b - clip['start']) for a, b in intervals)]
            envelope = envelopes[0]
            for item in envelopes[1:]:
                envelope = f'max({envelope},{item})'
            chain += f",volume='pow(10,({duck})*({envelope})/20)':eval=frame"
        for key, kind in (('fade_in', 'in'), ('fade_out', 'out')):
            if clip[key]:
                start = 0 if kind == 'in' else clip['duration'] - clip[key]
                chain += f',afade=t={kind}:st={start}:d={clip[key]}'
        chain += f',adelay={clip["start"] * 1000}:all=1[c{index}]'
        filters.append(chain)
    filters.append(''.join(f'[c{i}]' for i in range(len(clips))) +
                   f'amix=inputs={len(clips)}:normalize=0:dropout_transition=0,'
                   f'apad,atrim=duration={duration}[mix]')
    # Intermediates use system temporary storage and clean up on failure.
    with tempfile.TemporaryDirectory(prefix='audio-mix-') as scratch:
        raw, encoded = Path(scratch) / 'mix.wav', Path(scratch) / 'encoded.m4a'
        _ffmpeg(*arguments, '-filter_complex', ';'.join(filters), '-map', '[mix]',
                '-t', str(duration), '-c:a', 'pcm_f32le', '-threads', '2', str(raw))
        measured = _metrics(raw, target, peak)
        # Linear normalization avoids the loudnorm dynamic limiter. If gain would exceed
        # the ceiling, lower the requested LUFS instead of silently compressing dynamics.
        safe_target = min(target, measured['input_i'] + peak - measured['input_tp'] - 1.5)
        attenuation = min(0, -1 - measured['input_i'], -1 - measured['input_tp'])
        norm = (f'volume={attenuation}dB,'
                f'loudnorm=I={max(-70, safe_target)}:TP={peak}:LRA=50:linear=true:'
                f'measured_I={measured["input_i"] + attenuation}:'
                f'measured_TP={measured["input_tp"] + attenuation}:'
                f'measured_LRA={measured["input_lra"]}:'
                f'measured_thresh={measured["input_thresh"] + attenuation}:'
                'offset=0:print_format=json')
        if safe_target < target - 0.1:
            # A sparse transient can trigger loudnorm's dynamic fallback despite
            # linear=true. Apply the measured constant gain directly in that case.
            norm = f'volume={safe_target - measured["input_i"]}dB'
        render = _ffmpeg('-i', str(raw), '-af', norm, '-ar', '48000', '-ac', '2',
                        '-c:a', 'aac', '-b:a', '192k', '-threads', '2', str(encoded))
        stream, actual_duration = _probe(encoded)
        final = _metrics(encoded, target, peak)
        _ffmpeg('-v', 'error', '-xerror', '-i', str(encoded), '-f', 'null', '-')
        if (stream['codec_name'] != 'aac' or int(stream['sample_rate']) != 48000
                or stream.get('channel_layout') != 'stereo' or stream['channels'] != 2
                or abs(actual_duration - duration) > 0.1
                or final['input_tp'] > peak + 0.2):
            raise ValueError('Encoded output failed format/duration/peak validation: '
                             f'duration={actual_duration}, peak={final["input_tp"]}')
        warnings = list(timeline.get('warnings', []))
        if safe_target < target - 0.1:
            warnings.append('Peak headroom requires lower loudness; dynamics preserved instead of limiting.')
        dynamic = '"normalization_type" : "dynamic"' in render.stderr
        if dynamic:
            warnings.append('FFmpeg used dynamic loudnorm; limiting/dynamic alteration is possible.')
        if abs(final['input_i'] - target) > 1:
            warnings.append('Encoded loudness differs from requested target by more than 1 LU.')
        report = {'output': str(output), 'duration': actual_duration, 'sample_rate': 48000,
                  'channels': 2, 'channel_layout': stream['channel_layout'], 'codec': 'aac',
                  'integrated_lufs': final['input_i'], 'true_peak_dbfs': final['input_tp'],
                  'target_lufs': target, 'effective_target_lufs': safe_target,
                  'dynamic_normalization': dynamic, 'full_decode': True,
                  'narration_intervals': intervals, 'attributions': timeline.get('attributions', []),
                  'warnings': warnings}
        # Exclusive creation only after validation; never overwrite a concurrent output.
        with output.open('xb') as destination, encoded.open('rb') as source:
            import shutil
            shutil.copyfileobj(source, destination)
    return report
