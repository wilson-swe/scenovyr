"""Reproducible synthetic technical fixtures plus a copy of existing narration."""
import hashlib
import math
from pathlib import Path
import shutil
import struct
import wave

from . import AssetLibrary, UsePolicy, load_narration, mix

FIXTURE_LICENSE = 'synthetic-technical-fixture'
RESTRICTION = 'technical-only'
CREDIT = 'Locally generated sine fixtures for technical testing; NOT real Foley or environmental recordings.'


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def tone(path, duration, frequency, *, pulse=False):
    """Deterministic PCM, not a claim of a recorded environmental sound."""
    rate = 24000
    samples = []
    count = round(duration * rate)
    for index in range(count):
        t = index / rate
        envelope = min(1, t / .02, (duration - t) / .04)
        if pulse:
            envelope *= .3 + .7 * math.exp(-4 * t / duration)
        samples.append(struct.pack('<h', round(5000 * envelope * math.sin(2 * math.pi * frequency * t))))
    # The whole demo directory is new and exclusively owned by this invocation.
    with Path(path).open('xb') as handle:
        with wave.open(handle, 'wb') as stream:
            stream.setparams((1, 2, rate, 0, 'NONE', 'not compressed'))
            stream.writeframes(b''.join(samples))


def create_demo(narration_path, output_dir, metadata_path=None):
    from .__main__ import new_outputs, schedule_scene, write_json

    folder = Path(output_dir).resolve()
    new_outputs([output_dir], [narration_path, *([metadata_path] if metadata_path else [])])
    voice = load_narration(narration_path, metadata_path)
    if voice['duration'] > 5:
        raise ValueError('6-second demo requires narration no longer than 5 seconds')
    source = Path(voice['path'])
    before = digest(source)
    metadata_before = digest(metadata_path) if metadata_path else None
    # Validate original audio/metadata before making the exclusive new directory.
    folder.mkdir()
    with (folder / 'narration.wav').open('xb') as target, source.open('rb') as original:
        shutil.copyfileobj(original, target)
    # Only the audio facts/activity needed by the adapter; no TTS configuration copied.
    metadata = {'status': 'complete', 'audio': {'duration_seconds': voice['duration'],
                                             'sample_rate': voice['sample_rate'], 'frames': voice['frames']},
                'segments': voice['intervals']}
    write_json(folder / 'narration-metadata.json', metadata)
    assets = []
    definitions = [
        ('environment', 'environmental', ['wind'], 1, 170),
        ('step', 'footsteps', [], .6, 330),
        ('handle', 'doors', ['handle'], .6, 440),
        ('hinge', 'doors', ['hinge'], .6, 550),
        ('unlock', 'metallic_impacts', ['unlock'], .6, 660),
        ('reveal', 'suspense_effects', ['reveal'], .6, 880),
    ]
    for identifier, category, tags, duration, frequency in definitions:
        filename = 'synthetic-' + identifier + '.wav'
        tone(folder / filename, duration, frequency, pulse=True)
        assets.append(dict(id='synthetic-' + identifier, path=filename, category=category,
                           tags=tags, duration=duration, description=CREDIT,
                           source='Local deterministic Python sine generator; no external assets',
                           license=FIXTURE_LICENSE, attribution=CREDIT, restrictions=[RESTRICTION]))
    write_json(folder / 'manifest.json', {'assets': assets})
    scene = dict(duration=6, format='shorts',
                 narration=[dict(path='narration.wav', metadata='narration-metadata.json', start=1)],
                 events=[dict(type='outdoor', start=0, end=6, environment='wind', gain_db=-30, fade_in=.2, fade_out=.3),
                         dict(type='walking', start=.1, end=.9, contacts=[.1, .7], gain_db=-22),
                         dict(type='door', start=4, gain_db=-22),
                         dict(type='safe_unlock', start=4.6, gain_db=-22),
                         dict(type='reveal', start=5.3, gain_db=-22, fade_out=.15)])
    write_json(folder / 'scene.json', scene)
    policy = UsePolicy((FIXTURE_LICENSE,), (RESTRICTION,))
    timeline, _ = schedule_scene(scene, folder, AssetLibrary.from_manifest(folder / 'manifest.json'), policy)
    write_json(folder / 'timeline.json', timeline)
    report = mix(timeline, folder / 'master.m4a')
    write_json(folder / 'report.json', report)
    after = digest(source)
    metadata_after = digest(metadata_path) if metadata_path else None
    if before != after or metadata_before != metadata_after:
        raise ValueError('source changed during demo; inspect source preservation')
    result = dict(output_dir=str(folder), source_sha256_before=before, source_sha256_after=after,
                  source_metadata_sha256_before=metadata_before, source_metadata_sha256_after=metadata_after,
                  fixture_notice=CREDIT,
                  files=[str(p) for p in sorted(folder.iterdir()) if p.is_file()])
    write_json(folder / 'provenance.json', result)
    return result
