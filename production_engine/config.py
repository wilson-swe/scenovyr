"""Versioned request boundary. Validation reads local inputs but never writes."""
from copy import deepcopy
from io import BytesIO
import math
from pathlib import Path
import struct
import wave

from cinematic_audio.__main__ import read_json, schedule_scene
from cinematic_audio.library import AssetLibrary, UsePolicy
from scripts.shorts_core import PROFILES
from scripts.shorts_camera import PRESET_Z_FRACTIONS
from scripts.shorts_production import adapt_events

ASSET_FILES = (
    'assets/industrial-vault-v1/manifest.json',
    'assets/industrial-vault-v1/library.blend',
    'assets/characters/mixamo-mannequin-v1/manifest.json',
    'assets/characters/mixamo-mannequin-v1/library.blend',
    'assets/animations/mixamo-animation-catalog-v1/catalog.json',
    'assets/animations/mixamo-animation-catalog-v1/library.blend',
    'projects/phase6-walking-quality/demo-v2/reusable.blend',
)


def fields(value, required, optional=(), label='request'):
    if not isinstance(value, dict) or set(required) - set(value) or set(value) - set(required) - set(optional):
        raise ValueError(label + ' has missing or unknown fields')


def number(value, message, low=0, high=60, inclusive=False):
    if (isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value)
            or not (low <= value <= high if inclusive else low < value <= high)):
        raise ValueError(message)
    return value


def coordinate(value):
    if not isinstance(value, list) or len(value) != 3:
        raise ValueError('coordinates require three finite numbers')
    for item in value:
        number(item, 'coordinates require three finite numbers', -10000, 10000, True)
    return value


def file_at(value, base):
    if not isinstance(value, str) or not value.strip():
        raise ValueError('input path must be nonempty text')
    path = (base / value).resolve()
    if any(part.startswith('.') for part in Path(value).parts if part not in ('.', '..', '.worktrees')):
        raise ValueError('hidden input paths are not supported')
    if not path.is_file():
        raise ValueError('input unavailable: ' + str(path))
    return path


def validate_request(document, base_dir):
    """Return normalized request, scheduled timeline and explicit limitations.

    Resolution is delegated to shorts_core; narration measurement and all event
    scheduling are delegated to cinematic_audio. Unknown fields fail closed.
    """
    fields(document, ('version', 'asset_root', 'profile', 'duration', 'fps', 'engine',
                      'environment', 'character', 'camera', 'overlays', 'audio'),
           ('narrative', 'station_story', 'composition', 'resources'))
    for variant in ('station_story', 'narrative'):
        if variant in document:
            raise ValueError(f'{variant} is unavailable in this alpha; '
                             'use a generic user-asset request or the procedural demo')
    if 'composition' in document:
        raise ValueError('composition requires station_story and accepted_station')
    if type(document['version']) is not int or document['version'] != 1:
        raise ValueError('request requires version 1')
    config = deepcopy(document)
    if not isinstance(config['profile'], str) or config['profile'] not in PROFILES:
        raise ValueError('unknown output profile')
    duration = number(config['duration'], 'duration must be within (0, 60]')
    if type(config['fps']) is not int or config['fps'] != 30:
        raise ValueError('movement requires fps 30')
    if not math.isclose(duration * 30, round(duration * 30), abs_tol=1e-8):
        raise ValueError('duration must contain an integral number of frames')
    if config['engine'] != 'BLENDER_EEVEE_NEXT':
        raise ValueError('engine must be BLENDER_EEVEE_NEXT')
    character = config['character']
    fields(character, ('id', 'animation', 'start', 'destination', 'idle_tail'), label='character')
    if character['id'] != 'CH_MixamoMannequin' or character['animation'] not in ('walking', 'running', 'idle'):
        raise ValueError('unsupported character or animation')
    start, end = coordinate(character['start']), coordinate(character['destination'])
    if abs(start[2] - end[2]) > 1e-6:
        raise ValueError('vertical locomotion is unsupported')
    if character['animation'] == 'idle' and start != end:
        raise ValueError('idle requires identical start and destination')
    number(character['idle_tail'], 'idle_tail must be nonnegative and shorter than duration',
           0, duration, True)
    if character['idle_tail'] >= duration:
        raise ValueError('idle_tail must be nonnegative and shorter than duration')
    camera = config['camera']
    fields(camera, ('preset', 'lens_mm'), label='camera')
    if not isinstance(camera['preset'], str) or camera['preset'] not in PRESET_Z_FRACTIONS:
        raise ValueError('unknown camera preset')
    number(camera['lens_mm'], 'lens_mm must be within (0, 200]', 0, 200)
    environment = config['environment']
    fields(environment, ('assets',), label='environment')
    if not isinstance(environment['assets'], list) or not environment['assets']:
        raise ValueError('environment requires a nonempty assets list')
    base = Path(base_dir).resolve()
    if not isinstance(config['asset_root'], str) or not config['asset_root'].strip():
        raise ValueError('asset_root must be a local directory')
    root = (base / config['asset_root']).resolve()
    config['asset_root'] = str(root)
    for name in ASSET_FILES:
        file_at(name, root)
    ids = {item['collection'] for item in read_json(root / ASSET_FILES[0])['assets']}
    for asset in environment['assets']:
        fields(asset, ('id', 'location'), label='environment asset')
        if not isinstance(asset['id'], str) or asset['id'] not in ids:
            raise ValueError('unknown environment asset')
        coordinate(asset['location'])
    fields(config['overlays'], ('version', 'events'), label='overlays')
    normalized, _ = adapt_events(config['overlays'])
    if any(event['end'] > duration for event in normalized['events']):
        raise ValueError('overlay exceeds duration')
    config['overlays'] = normalized
    audio = config['audio']
    fields(audio, ('manifest', 'narration', 'events', 'allow_technical_placeholders'),
           ('technical_placeholder', 'provenance', 'metadata', 'cache_root', 'effects'), label='audio')
    if type(audio['allow_technical_placeholders']) is not bool or type(audio.get('technical_placeholder', False)) is not bool:
        raise ValueError('placeholder flags must be boolean')
    audio['manifest'] = str(file_at(audio['manifest'], base))
    audio['narration'] = str(file_at(audio['narration'], root))
    if 'metadata' in audio:
        audio['metadata'] = str(file_at(audio['metadata'], root))
    # Technical sources require explicit opt-in and provenance, even when unused.
    manifest = Path(audio['manifest'])
    raw_library = read_json(manifest)
    technical = audio.get('technical_placeholder', False) or any(
        'synthetic' in str(a).casefold() or 'placeholder' in str(a).casefold()
        for a in raw_library.get('assets', []))
    if technical and (not audio['allow_technical_placeholders'] or
                      not isinstance(audio.get('provenance'), str) or not audio['provenance'].strip()):
        raise ValueError('technical placeholders require opt-in and provenance')
    cached = 'cache_root' in audio
    if not cached and 'effects' in audio:
        raise ValueError('effects require cache_root')
    if cached:
        from .audio_assets import verified_library
        if not isinstance(audio['cache_root'], str) or not audio['cache_root'].strip():
            raise ValueError('cache_root must be nonempty text')
        # Preserve provenance when build saves request.json in another directory.
        audio['cache_root'] = str((base / audio['cache_root']).resolve())
        library = verified_library(raw_library, manifest, Path(audio['cache_root']))
    else:
        library = AssetLibrary.from_manifest(manifest)
    narration = {'path': audio['narration']}
    if 'metadata' in audio:
        narration['metadata'] = audio['metadata']
    scene = {'duration': duration, 'format': 'landscape' if config['profile'].startswith('landscape') else 'shorts',
             'narration': [narration], 'events': audio['events']}
    policy = UsePolicy()
    if technical:
        policy = UsePolicy((*policy.approved_licenses, 'synthetic-technical-fixture'), ('technical-only',))
    if cached:
        policy = UsePolicy(('CC0-1.0',))
    timeline, _ = schedule_scene(scene, root, library, policy)
    if cached:
        from .audio_assets import add_effects
        if timeline['warnings']:
            raise ValueError(timeline['warnings'][0])
        add_effects(timeline, audio.get('effects', []), library)
    limitations = list(timeline['warnings'])
    if technical:
        limitations.append('TECHNICAL PLACEHOLDER audio: ' + audio['provenance'])
    limitations.extend(['Word timing is caller-authored, not verified alignment.',
                        'Scene fitting samples are not collision or foot-slide certification.',
                        'Narration is reused; optional generate-narration is separate and never implicitly invoked.'])
    if 'resources' in config:
        from .resources import consume
        config['resources'], resource_limits = consume(config['resources'], base, timeline)
        limitations.extend(resource_limits)
    return config, timeline, limitations


def load_request(path):
    from quality_engine.__main__ import load
    return validate_request(load(path), Path(path).resolve().parent)


def procedural_settings():
    """The bundled Signal Bench preset has no caller-selected files or plugins."""
    return dict(version=1, preset='signal-bench', duration=2, fps=12, resolution=[360, 202])


def load_procedural_request(path):
    from quality_engine.__main__ import load
    if path.is_symlink() or not path.is_file():
        raise ValueError('procedural request must be a regular file')
    document = load(path)
    expected = procedural_settings()
    fields(document, expected, label='procedural request')
    if (document != expected or any(type(document[k]) is not type(v) for k, v in expected.items())
            or any(type(n) is not int for n in document['resolution'])):
        raise ValueError('procedural request requires the prepared demo settings')
    return document


def procedural_tone():
    """Stable mono PCM16: integer triangle wave with short symmetric fades."""
    rate, frequency = 24000, 440
    count = rate * procedural_settings()['duration']
    fade = rate // 20
    samples = bytearray()
    for index in range(count):
        phase = index * frequency % rate
        envelope = min(index, count - 1 - index, fade)
        amplitude = (rate - 4 * abs(phase - rate // 2)) * 6000 * envelope
        samples.extend(struct.pack('<h', amplitude // (rate * fade)))
    output = BytesIO()
    with wave.open(output, 'wb') as wav:
        wav.setparams((1, 2, rate, 0, 'NONE', 'not compressed'))
        wav.writeframes(samples)
    return output.getvalue()
