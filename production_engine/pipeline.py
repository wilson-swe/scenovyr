"""Exclusive production transactions. Attempt markers deliberately survive failure."""
from contextvars import ContextVar
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess

from cinematic_audio.__main__ import read_json, write_json
from cinematic_audio.mixer import mix
from .config import ASSET_FILES, load_procedural_request, load_request, procedural_tone

BLENDER_HELP = 'Blender executable; defaults to BLENDERAI_BLENDER, then blender on PATH'
ADAPTER = Path(__file__).with_name('blender_adapter.py').resolve()
PROCEDURAL_ADAPTER = ADAPTER.with_name('procedural_adapter.py')
_blender_selection = ContextVar('blender_selection', default=None)


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def execute(arguments, log):
    """Foreground process with retained output; never a shell or implicit retry."""
    with Path(log).open('x', encoding='utf-8') as handle:
        handle.write(json.dumps([str(a) for a in arguments]) + '\n')
        handle.flush()
        selected = _blender_selection.get()
        environment = ({**os.environ, 'BLENDERAI_BLENDER': selected} if selected is not None else None)
        result = subprocess.run([str(a) for a in arguments], stdin=subprocess.DEVNULL,
                                stdout=handle, stderr=subprocess.STDOUT, check=False, env=environment)
    if result.returncode:
        raise ValueError('command failed; see ' + str(log))


def executable(value):
    result = shutil.which(value)
    if not result:
        raise ValueError('executable unavailable: ' + os.fspath(value))
    return result


def resolve_blender(value=None):
    """Select an operator-owned Blender program; never fall back from a bad override."""
    if value is None:
        value = _blender_selection.get()
    if value is None:
        value = os.environ.get('BLENDERAI_BLENDER') or None
    if value is not None:
        return os.path.abspath(executable(value))
    binary = shutil.which('blender')
    if binary is None:
        raise ValueError('Blender not found on PATH; use --blender or set BLENDERAI_BLENDER')
    return os.path.abspath(binary)


def _load_asset_request(path, blender):
    # Trusted visual probes performed during validation must use the same override.
    token = _blender_selection.set(blender)
    try:
        return load_request(path)
    finally:
        _blender_selection.reset(token)


def _run_blender(binary, command, run, log, procedural):
    adapter = PROCEDURAL_ADAPTER if procedural else ADAPTER
    # Blender-side request validation can also launch a trusted visual probe.
    token = _blender_selection.set(binary)
    try:
        execute([binary, '--background', '--factory-startup', '--disable-autoexec',
                 '--python-exit-code', '1', '--python', adapter, '--', command, str(run)], log)
    finally:
        _blender_selection.reset(token)


def run_path(value, new=False):
    path = Path(value).absolute()
    cwd = Path.cwd().resolve()
    if path.is_symlink() or any(p.is_symlink() for p in path.parents):
        raise ValueError('run path must not traverse symlinks')
    try:
        relative = path.resolve().relative_to(cwd)
    except ValueError:
        raise ValueError('run must be inside the integration working directory') from None
    if not relative.parts or any(part.startswith('.') for part in relative.parts):
        raise ValueError('run must be a non-hidden child directory')
    if new and (path.exists() or path.is_symlink()):
        raise ValueError('run directory already exists')
    if new and not path.parent.is_dir():
        raise ValueError('run parent must already exist')
    return path


def validate(path):
    config, timeline, limitations = load_request(path)
    from scripts.shorts_core import PROFILES
    profile = PROFILES[config['profile']]
    result = {'status': 'valid', 'version': 1, 'resolution': [profile.width, profile.height],
              'frames': round(config['duration'] * config['fps']),
              'audio_clips': len(timeline['clips']), 'limitations': limitations}
    if 'resources' in timeline:
        result['resources'] = timeline['resources']
    return result


def build(path, run, blender=None, *, procedural=False):
    if procedural:
        path = Path(path)
        config = load_procedural_request(path)
        tone = path.with_name('tone.wav')
        if tone.is_symlink() or not tone.is_file() or tone.read_bytes() != procedural_tone():
            raise ValueError('procedural tone does not match the prepared demo')
        timeline = {'duration': config['duration'], 'format': 'landscape', 'clips': [
            {'path': str(tone.resolve()), 'start': 0, 'duration': config['duration'], 'layer': 'effects'}]}
        inputs = [path.resolve(), tone.resolve()]
        limitations = ['Generated geometry and synthetic tone only; no external assets or narration.']
    else:
        config, timeline, limitations = _load_asset_request(path, blender)
        inputs = [Path(path).resolve(), Path(config['audio']['manifest']),
                  *(Path(c['path']) for c in timeline['clips'])]
        if 'resources' in config and 'catalog' in config['resources']:
            inputs.append(Path(config['resources']['catalog']))
        inputs.extend(Path(config['asset_root']) / n for n in ASSET_FILES)
    target = run_path(run, new=True)
    # Outputs cannot contain any source or live in original asset bundles.
    if any(target.resolve() == p or target.resolve() in p.parents for p in inputs):
        raise ValueError('run cannot contain inputs')
    binary = resolve_blender(blender)
    target.mkdir()  # Atomic reservation; no parents, overwrite or force mode.
    try:
        write_json(target / 'request.json', config)
        write_json(target / 'timeline.json', timeline)
        write_json(target / 'inputs.json', {str(p): digest(p) for p in inputs})
        write_json(target / 'limitations.json', limitations)
        _run_blender(binary, 'build', target, target / 'build.log', procedural)
        if not (target / 'scene.blend').is_file() or not (target / 'composition.json').is_file():
            raise ValueError('Blender did not produce static scene and composition evidence')
        built = {'scene_sha256': digest(target / 'scene.blend'), 'blender': binary,
                 'request_sha256': digest(target / 'request.json')}
        if procedural:
            built.update(route='procedural', timeline_sha256=digest(target / 'timeline.json'),
                         inputs_sha256=digest(target / 'inputs.json'))
        write_json(target / 'built.json', built)
        return {'status': 'built', 'run': str(target), 'rendered': False, 'limitations': limitations}
    except (OSError, ValueError) as error:
        write_json(target / 'build-error.json', {'error': str(error)})
        raise


def check_built(run, *, procedural=False):
    built = read_json(run / 'built.json')
    if built.get('route') != ('procedural' if procedural else None):
        raise ValueError('run belongs to a different production route')
    if digest(run / 'scene.blend') != built['scene_sha256'] or digest(run / 'request.json') != built['request_sha256']:
        raise ValueError('built scene or request changed')
    if procedural and (digest(run / 'timeline.json') != built['timeline_sha256'] or
                       digest(run / 'inputs.json') != built['inputs_sha256']):
        raise ValueError('built procedural timeline or input record changed')
    return built


def preview(run, *, procedural=False):
    run = run_path(run)
    built = check_built(run, procedural=procedural)
    if (run / 'preview-attempt.json').exists():
        raise ValueError('preview already attempted; no automatic retry')
    write_json(run / 'preview-attempt.json', {'scene_sha256': built['scene_sha256']})
    _run_blender(built['blender'], 'preview', run, run / 'preview.log', procedural)
    if not (run / 'preview.png').is_file():
        raise ValueError('preview did not produce a frame')
    result = {'status': 'preview_ready', 'sha256': digest(run / 'preview.png'),
              'scene_sha256': built['scene_sha256']}
    write_json(run / 'preview.json', result)
    return result


def approve_preview(run, sha256, *, procedural=False):
    run = run_path(run)
    built = check_built(run, procedural=procedural)
    info = read_json(run / 'preview.json')
    if sha256 != info['sha256'] or sha256 != digest(run / 'preview.png') or info['scene_sha256'] != built['scene_sha256']:
        raise ValueError('preview hash does not match built scene and frame')
    result = {**info, 'status': 'preview_approved'}
    write_json(run / 'preview-approved.json', result)
    return result


def produce(run, *, procedural=False):
    run = run_path(run)
    if not (run / 'preview-approved.json').is_file():
        raise ValueError('preview approval required before production')
    built = check_built(run, procedural=procedural)
    approved = read_json(run / 'preview-approved.json')
    if approved['sha256'] != digest(run / 'preview.png') or approved['scene_sha256'] != built['scene_sha256']:
        raise ValueError('approved preview no longer matches scene')
    if procedural:
        preview_record = read_json(run / 'preview.json')
        if preview_record['status'] != 'preview_ready' or approved != {**preview_record, 'status': 'preview_approved'}:
            raise ValueError('approved preview no longer matches scene')
    if (run / 'production-attempt.json').exists():
        raise ValueError('production already attempted; no automatic retry')
    if procedural:
        config = load_procedural_request(run / 'request.json')
        timeline = read_json(run / 'timeline.json')
    else:
        config, timeline, _ = _load_asset_request(run / 'request.json', built['blender'])
    for path, expected in read_json(run / 'inputs.json').items():
        if digest(path) != expected:
            raise ValueError('input changed since build: ' + path)
    ffmpeg = executable('ffmpeg')
    executable('ffprobe')
    write_json(run / 'production-attempt.json', {'scene_sha256': built['scene_sha256']})
    try:
        run.joinpath('frames').mkdir()
        _run_blender(built['blender'], 'render', run, run / 'render.log', procedural)
        expected = round(config['duration'] * config['fps'])
        if {p.name for p in (run / 'frames').iterdir()} != {f'{i:06d}.png' for i in range(1, expected + 1)}:
            raise ValueError('frame sequence is incomplete or contains unexpected outputs')
        audio_report = mix(timeline, run / 'master.m4a')
        write_json(run / 'audio-report.json', audio_report)
        execute([ffmpeg, '-nostdin', '-hide_banner', '-n', '-threads', '2', '-filter_threads', '2',
                 '-framerate', str(config['fps']), '-start_number', '1', '-i', run / 'frames/%06d.png',
                 '-i', run / 'master.m4a', '-map', '0:v:0', '-map', '1:a:0', '-t', str(config['duration']),
                 '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-crf', '20', '-c:a', 'copy',
                 '-movflags', '+faststart', run / 'production.mp4'], run / 'encode.log')
        execute([ffmpeg, '-nostdin', '-v', 'error', '-xerror', '-i', run / 'production.mp4',
                 '-map', '0:v:0', '-map', '0:a:0', '-f', 'null', '-'], run / 'decode.log')
        write_json(run / 'produced.json', {'status': 'produced', 'mp4_sha256': digest(run / 'production.mp4'),
                                          'full_decode': True})
        return {'status': 'produced', 'mp4': str(run / 'production.mp4'), 'full_decode': True}
    except (OSError, ValueError) as error:
        write_json(run / 'production-error.json', {'error': str(error), 'retry_allowed': False})
        raise


def evaluate_run(run):
    from quality_engine.evaluate import evaluate
    from quality_engine.experiments import record_experiment
    from quality_engine.media import measure_media
    run = run_path(run)
    if (run / 'quality.json').exists() or (run / 'history').exists():
        raise ValueError('quality evidence already exists')
    produced = read_json(run / 'produced.json')
    if digest(run / 'production.mp4') != produced['mp4_sha256']:
        raise ValueError('produced MP4 changed')
    config = read_json(run / 'request.json')
    evidence = measure_media(run / 'production.mp4', max_seconds=min(10, config['duration']), timeout=30)
    from scripts.shorts_core import PROFILES
    profile = PROFILES[config['profile']]
    video = evidence['video']
    if (video.get('width'), video.get('height'), video.get('fps'), video.get('video_codec'), video.get('audio_codec')) != (
            profile.width, profile.height, config['fps'], 'h264', 'aac') or abs(video.get('duration', 0) - config['duration']) > .1:
        raise ValueError('MP4 does not match requested dimensions, rate, duration or codecs')
    composition = read_json(run / 'composition.json')
    for section in ('subtitles', 'animation'):
        if section in composition:
            evidence[section] = composition[section]
    report = evaluate(evidence, 'integration-demo', 'production')
    report['limitations'].extend(read_json(run / 'limitations.json'))
    write_json(run / 'evidence.json', evidence)
    write_json(run / 'quality.json', report)
    # An intentionally unmeasured baseline is not an improvement claim.
    baseline = evaluate({}, 'integration-demo', 'unmeasured')
    record_experiment(run / 'history', 'initial-production', baseline, report,
                      'Establish first integrated technical evidence, not a quality improvement.',
                      {'profile': config['profile'], 'duration': config['duration']})
    return {'status': 'evaluated', 'report': str(run / 'quality.json'),
            'failed_checks': [c['name'] for c in report['checks'] if c['status'] == 'failed'],
            'subjective': report['subjective'], 'production_approved': False}
