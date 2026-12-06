"""Offline Commons-cache trust boundary; legacy manifest policies stay separate."""
import json
import math
from pathlib import Path
import subprocess

from cinematic_audio.library import AssetLibrary, UsePolicy, CATEGORIES
from scripts import free_audio_library as free


def probe_audio(path, expected):
    """Bounded local-only probe and full decode, not header/signature guessing."""
    def run(arguments, message):
        try:
            result = subprocess.run(arguments, stdin=subprocess.DEVNULL, capture_output=True,
                                    text=True, timeout=20)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise ValueError(message) from error
        if result.returncode:
            raise ValueError(message)
        return result.stdout

    output = run(['ffprobe', '-v', 'error', '-protocol_whitelist', 'file,pipe',
                  '-show_streams', '-show_format', '-of', 'json', str(path)],
                 'cached audio probe failed')
    try:
        info = json.loads(output)
        streams = info['streams']
        duration = float(info['format']['duration'])
        if (len(streams) != 1 or streams[0]['codec_type'] != 'audio'
                or not math.isfinite(duration) or duration <= 0):
            raise ValueError()
    except (ValueError, KeyError, TypeError) as error:
        raise ValueError('cached audio requires one audio stream and finite positive duration') from error
    if abs(duration - expected) > .05:
        raise ValueError('cached audio duration differs from source metadata')
    run(['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-threads', '2',
         '-protocol_whitelist', 'file,pipe', '-i', str(path), '-map', '0:a:0',
         '-f', 'null', '-'], 'cached audio decode failed')
    return duration


def verified_library(document, manifest, root):
    """Verify EVERY record before constructing AssetLibrary, including unused assets.

    Receipts are trusted-local consistency records, not signatures or independent
    proof of ownership. Never infer approval from an arbitrary external manifest.
    """
    if not isinstance(document, dict) or set(document) != {'assets'} or not isinstance(document['assets'], list):
        raise ValueError('cache manifest requires an assets list')
    records = []
    for asset in document['assets']:
        try:
            path = Path(asset['path'])
            if not path.is_absolute() or path.parent.parent != root:
                raise ValueError()
            saved = free.read_receipt(Path(str(path) + '.json'), root)
            if (saved is None or isinstance(asset.get('duration'), bool)
                    or free.manifest([saved])['assets'][0] != asset):
                raise ValueError()
        except (ValueError, TypeError, KeyError, AttributeError):
            raise ValueError('cache manifest record does not match verified receipt') from None
        records.append(dict(asset, duration=probe_audio(path, asset['duration'])))
    return AssetLibrary(records, base_dir=manifest.parent)


def add_effects(timeline, effects, library):
    """Explicit semantic clips; existing cinematic events and mixer are untouched."""
    if not isinstance(effects, list):
        raise ValueError('effects must be a list')
    layers = {'ambience': 'ambience', 'environmental': 'ambience',
              'transitions': 'transition', 'suspense_effects': 'transition'}
    for effect in effects:
        if (not isinstance(effect, dict) or not {'category', 'start'} <= set(effect)
                or set(effect) - {'category', 'start', 'tags', 'mood'}):
            raise ValueError('effect has missing or unknown fields')
        category, start = effect['category'], effect['start']
        if not isinstance(category, str) or category not in CATEGORIES:
            raise ValueError('effect category must be a sound-effect category')
        if (isinstance(start, bool) or not isinstance(start, (int, float))
                or not math.isfinite(start) or not 0 <= start < timeline['duration']):
            raise ValueError('effect start must be within scene')
        tags = effect.get('tags', [])
        if (not isinstance(tags, list) or any(not isinstance(t, str) or not t.strip() for t in tags)
                or len(set(tags)) != len(tags)):
            raise ValueError('effect tags must be unique nonempty strings')
        tags = list(tags)
        if 'mood' in effect:
            mood = effect['mood']
            if not isinstance(mood, str) or not mood.strip():
                raise ValueError('effect mood must be nonempty text')
            if mood not in tags:
                tags.append(mood)
        matches = library.search(category=category, tags=tags, policy=UsePolicy(('CC0-1.0',)))
        if not matches:
            raise ValueError(f"No usable cached effect: {category} [{', '.join(tags)}]")
        asset = matches[0]
        if start + asset['duration'] > timeline['duration']:
            raise ValueError('effect exceeds scene bounds')
        timeline['clips'].append(dict(asset_id=asset['id'], path=asset['path'],
            layer=layers.get(category, 'foley'), start=start, duration=asset['duration'],
            loop=False, gain_db=0, fade_in=0, fade_out=0))
    timeline['clips'].sort(key=lambda clip: clip['start'])
