"""Bounded offline inventory. Only independently established trusted caches confer eligibility."""
import argparse
import copy
from datetime import datetime, timezone
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import stat
import sys
import wave

MAX_BYTES = 25 * 1024 * 1024
MAX_JSON = 2 * 1024 * 1024
CATEGORIES = {'sound_effect', 'animation', 'model', 'material', 'hdri', 'image'}
FORMATS = {'wav', 'ogg', 'oga', 'mp3', 'flac', 'fbx', 'blend', 'png', 'jpg', 'jpeg', 'exr', 'hdr'}
REQUIRED = {'path', 'category', 'subcategory', 'name', 'tags', 'keywords', 'source', 'license',
            'attribution', 'scene_types'}
DERIVED = {'id', 'sha256', 'size', 'format', 'duration', 'dimensions', 'validation', 'imported_at'}
OPTIONAL = {'compatibility', 'quality', 'performance_cost', 'evidence', 'narrative_actions'}
STOP = set('find suitable for a an the on toward towards to of and character compatible'.split())


def text(value, empty=False):
    if (not isinstance(value, str) or len(value) > 2048 or
            (not empty and not value.strip()) or any(not c.isprintable() for c in value)):
        raise ValueError('invalid text')
    return value.strip()


def safe_path(path):
    path = Path(path).absolute()
    if '..' in path.parts or any(p.is_symlink() for p in [path, *path.parents]):
        raise ValueError('unsafe path')
    return path


def read_bytes(path, limit=MAX_BYTES):
    """No symlinks, FIFOs or devices; descriptor-relative traversal prevents link races."""
    path = safe_path(path)
    fd = os.open(path.anchor, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in path.parts[1:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        file_fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        with os.fdopen(file_fd, 'rb') as stream:
            before = os.fstat(stream.fileno())
            if not stat.S_ISREG(before.st_mode) or not 0 < before.st_size <= limit:
                raise ValueError('unsafe size or file type')
            data = stream.read(limit + 1)
            after = os.fstat(stream.fileno())
            if len(data) != before.st_size or (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                raise ValueError('file changed during read')
            return data
    except OSError as error:
        raise ValueError('unreadable regular file') from error
    finally:
        os.close(fd)


def read_json(path):
    return json.loads(read_bytes(path, MAX_JSON))


def inspect(data, suffix):
    if data.startswith((b'PK\x03\x04', b'PK\x05\x06', b'\x1f\x8b', b'7z\xbc\xaf\x27\x1c', b'Rar!')):
        raise ValueError('archive refused')
    if suffix != 'wav':
        signatures = dict(png=(b'\x89PNG\r\n\x1a\n',), jpg=(b'\xff\xd8\xff',), jpeg=(b'\xff\xd8\xff',),
                          fbx=(b'Kaydara FBX Binary  \x00\x1a\x00',), blend=(b'BLENDER',),
                          ogg=(b'OggS',), oga=(b'OggS',), flac=(b'fLaC',),
                          mp3=(b'ID3', b'\xff\xfb', b'\xff\xf3', b'\xff\xf2'),
                          hdr=(b'#?RADIANCE', b'#?RGBE'), exr=(b'\x76\x2f\x31\x01',))
        if not data.startswith(signatures.get(suffix, ())):
            raise ValueError('format header mismatch')
        return None, 'unverified'  # Signatures do not establish structural validity or safety.
    try:
        with wave.open(io.BytesIO(data), 'rb') as wav:
            frames, rate, channels, width = wav.getnframes(), wav.getframerate(), wav.getnchannels(), wav.getsampwidth()
            if not frames or not 1 <= channels <= 8 or not 1 <= width <= 4 or not 1 <= rate <= 384000:
                raise ValueError('unsupported WAV')
            if len(wav.readframes(frames)) != frames * channels * width:
                raise ValueError('truncated WAV')
            return frames / rate, 'valid_wav'
    except (wave.Error, EOFError) as error:
        raise ValueError('invalid WAV') from error


class Catalog:
    """Immutable-copy results; transactional ingest, no media copying or network.

    Optional operator-established visual bundles run isolated Blender probes;
    ordinary manifests remain inventory only and never authorize media loading.

    trusted_audio_root is an operator-configured prior official-download cache,
    NEVER a directory supplied by an external manifest/browser. Receipts are local
    consistency evidence, not signatures. Do not point this at untrusted imports.
    """
    def __init__(self, root, *, trusted_audio_root=None, animation_catalog=None,
                 trusted_visual_root=None, visual_bundles=None):
        self.root = safe_path(root)
        self.trusted_audio_root = safe_path(trusted_audio_root) if trusted_audio_root else None
        self.animation_catalog = safe_path(animation_catalog) if animation_catalog else None
        if bool(trusted_visual_root) != bool(visual_bundles):
            raise ValueError('trusted visual root and operator bundles required together')
        self.visual = None
        if trusted_visual_root:
            from .visual import VisualLibrary
            self.visual = VisualLibrary(trusted_visual_root=trusted_visual_root, visual_bundles=visual_bundles)
        self._assets = {}

    def _path(self, relative):
        text(relative)
        path = Path(relative)
        if path.is_absolute() or '..' in path.parts or '\\' in relative:
            raise ValueError('relative media path required')
        return safe_path(self.root / path)

    def _record(self, record):
        if not isinstance(record, dict) or not REQUIRED <= set(record) or set(record) - REQUIRED - OPTIONAL - DERIVED:
            raise ValueError('invalid metadata fields')
        value = copy.deepcopy(record)
        if 'validation' in value and value['validation'] != dict(license='unverified', technical='valid_wav' if Path(str(value['path'])).suffix.lower() == '.wav' else 'unverified', compatibility='unknown'):
            raise ValueError('validation is derived, not an approval input')
        for key in ['path', 'category', 'subcategory', 'name', 'source', 'license', 'attribution']:
            value[key] = text(value[key], empty=key == 'attribution')
        if value['category'] not in CATEGORIES:
            raise ValueError('invalid category')
        for key in ['tags', 'keywords', 'scene_types'] + (['narrative_actions'] if 'narrative_actions' in value else []):
            if not isinstance(value[key], list) or len(value[key]) > 64:
                raise ValueError('invalid terms')
            value[key] = sorted({text(word).casefold() for word in value[key]})
        from scripts.free_audio_library import requests_music
        if value['category'] == 'sound_effect' and requests_music(
                value['name'], value['subcategory'], *value['tags'], *value['keywords'],
                *value.get('narrative_actions', [])):
            raise ValueError('invalid category')
        for key in ['compatibility', 'quality', 'evidence']:
            value.setdefault(key, {})
            if not isinstance(value[key], dict):
                raise ValueError('invalid metadata object')
        cost = value.setdefault('performance_cost', 0)
        if type(cost) not in (int, float) or not math.isfinite(cost) or not 0 <= cost <= 1:
            raise ValueError('invalid performance cost')
        if len(json.dumps(value, allow_nan=False).encode()) > 16384:
            raise ValueError('metadata too large')
        path = self._path(value['path'])
        suffix = path.suffix.lower().lstrip('.')
        if suffix not in FORMATS:
            raise ValueError('unsupported format')
        data = read_bytes(path)
        digest = hashlib.sha256(data).hexdigest()
        identity = 'sha256:' + digest
        if value.get('sha256', digest) != digest or value.get('id', identity) != identity:
            raise ValueError('digest mismatch')
        duration, technical = inspect(data, suffix)
        value.update(id=identity, sha256=digest, size=len(data), format=suffix, duration=duration,
                     dimensions=None, validation=dict(license='unverified', technical=technical, compatibility='unknown'))
        value['imported_at'] = text(value.get('imported_at', datetime.now(timezone.utc).isoformat()))
        return value

    def ingest(self, document):
        if (not isinstance(document, dict) or set(document) != {'assets'} or
                not isinstance(document['assets'], list) or len(document['assets']) > 1000):
            raise ValueError('invalid manifest')
        pending, ids = dict(self._assets), []
        for record in document['assets']:
            value = self._record(record)
            identity = value['id']
            if identity in pending:
                omit = {'path', 'imported_at', 'validation'}
                if {k: v for k, v in value.items() if k not in omit} != {k: v for k, v in pending[identity].items() if k not in omit}:
                    raise ValueError('duplicate content has conflicting metadata')
            else:
                pending[identity] = value
            ids.append(identity)
        if len(pending) > 1000:
            raise ValueError('catalog limit exceeded')
        self._assets = pending
        return ids

    def document(self):
        return {'assets': copy.deepcopy([self._assets[k] for k in sorted(self._assets)])}

    @classmethod
    def from_file(cls, path, root, **options):
        catalog = cls(root, **options)
        catalog.ingest(read_json(path))
        return catalog

    def save(self, path):
        # Reuse the existing canonical atomic JSON writer; no parallel writers supported.
        from scripts.free_audio_library import atomic_json
        document = self.document()
        if len(json.dumps(document).encode()) > MAX_JSON:
            raise ValueError('catalog too large')
        atomic_json(safe_path(path), document)

    def _validated(self, value):
        value = copy.deepcopy(value)
        path = self._path(value['path'])
        data = read_bytes(path)
        if hashlib.sha256(data).hexdigest() != value['sha256']:
            raise ValueError('cached digest mismatch')
        _, technical = inspect(data, value['format'])
        value['validation'] = dict(license='unverified', technical=technical, compatibility='unknown')
        if self.animation_catalog and value['category'] == 'animation':
            for clip in read_json(self.animation_catalog).get('clips', []):
                result = clip.get('compatibility', {})
                if (clip.get('source', {}).get('sha256') == value['sha256'] and
                        result.get('names_and_parents_match') is True and
                        result.get('evaluated', {}).get('finite') is True and clip.get('skeleton', {}).get('bones') == 65):
                    value['validation']['compatibility'] = 'catalog_evaluated_not_retarget_proof'
                    value['compatibility'] = {k: copy.deepcopy(clip.get(k)) for k in ['skeleton', 'duration', 'motion', 'compatibility']}
        if self.trusted_audio_root and value['category'] == 'sound_effect' and technical == 'valid_wav':
            from scripts import free_audio_library as free
            receipt = Path(str(path) + '.json')
            # Preflight BEFORE legacy receipt reads (which otherwise follow parent links).
            read_bytes(receipt, MAX_JSON)
            saved = free.read_receipt(receipt, self.trusted_audio_root)
            if saved and saved['sha256'] == value['sha256'] and abs(saved['candidate']['duration'] - value['duration']) <= .05:
                if saved['candidate']['category'] == value['subcategory']:
                    value.update(license='CC0-1.0', attribution='', source=saved['candidate']['source'],
                                 evidence=copy.deepcopy(saved['candidate']['evidence']))
                    value['validation']['license'] = 'verified_commons_receipt'
        if (self.trusted_audio_root and value['category'] == 'sound_effect'
                and value['format'] in {'ogg', 'oga', 'mp3', 'flac'}):
            from .audio import AudioLibrary
            metadata = AudioLibrary(trusted_audio_root=self.trusted_audio_root).validate_catalog_audio(
                path, sha256=value['sha256'], subcategory=value['subcategory'])
            value.update(metadata)
            value['validation'].update(license='verified_commons_receipt',
                                       technical='existing_full_probe_and_decode')
        if self.visual and value['category'] in {'model', 'material', 'hdri'}:
            binding = self.visual.validate(path, sha256=value['sha256'],
                category=value['category'], source=value['source'])
            value['validation'].update(license='operator_pinned_polyhaven_cc0',
                technical='blender_full_decode_import', compatibility='bounded_blender_import')
            value['visual_binding'] = binding
        return value

    def inspect(self, identity):
        """Revalidate inventory without asserting eligibility; unknown IDs fail explicitly."""
        if identity not in self._assets:
            raise ValueError('unknown asset ID')
        return self._validated(self._assets[identity])

    def _eligible(self, original):
        """One evidence gate shared by legacy search and exact selection."""
        value = self._validated(original)
        if (value['validation']['license'] == 'unverified' or
                value['validation']['technical'] not in {'valid_wav', 'existing_full_probe_and_decode', 'blender_full_decode_import'}):
            return None
        return value

    def select(self, need, *, discovery=None, limit=5):
        """Exact structured needs; offline fallback proposals, never acquisition."""
        from .selection import select
        return select(self, need, discovery=discovery, limit=limit)

    def search(self, query, *, category=None, scene_types=(), limit=5):
        text(query)
        if category is not None and category not in CATEGORIES or type(limit) is not int or not 1 <= limit <= 20:
            raise ValueError('invalid search')
        if not isinstance(scene_types, (tuple, list)) or len(scene_types) > 64:
            raise ValueError('invalid scene types')
        scenes = {text(item).casefold() for item in scene_types}
        terms = set(re.findall(r'[a-z0-9]+', query.casefold())) - STOP
        from scripts.free_audio_library import requests_music
        if requests_music(query):
            return dict(status='missing', assets=[])
        ranked = []
        for original in self._assets.values():
            if category and original['category'] != category:
                continue
            if requests_music(original['name'], original['subcategory'], *original['tags'], *original['keywords']):
                continue
            haystack = ' '.join([original['name'], original['subcategory'], *original['tags'], *original['keywords'], *original['scene_types']])
            words = set(re.findall(r'[a-z0-9]+', haystack.casefold()))
            relevance = len(terms & words) / max(1, len(terms))
            if relevance < .5 or not scenes.issubset(original['scene_types']):
                continue
            try:
                value = self._eligible(original)
            except (ValueError, OSError, KeyError, TypeError):
                continue
            if value is None:
                continue
            ranked.append(((-relevance, value['performance_cost'], value['size'], value['id']), value))
        assets = [value for _, value in sorted(ranked)[:limit]]
        return dict(status='available' if assets else 'missing', assets=assets)


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError('invalid arguments')


def main(argv=None):
    parser = Parser(description='Offline local catalog. Manual imports remain quarantined; music is unsupported; no network or Blender import. See docs/ASSET_LIBRARY.md.')
    parser.add_argument('--root', required=True, help='Read-only media root; manifest paths must be relative')
    parser.add_argument('--catalog', required=True, help='Persistent JSON catalog (import writes only this file)')
    parser.add_argument('--trusted-audio-root', help='Operator-trusted prior Commons cache ONLY; compressed audio requires existing ffprobe/full ffmpeg decode; never an external import folder')
    parser.add_argument('--animation-catalog', help='Existing trusted animation catalog; sampled compatibility only, not rights')
    commands = parser.add_subparsers(dest='command', required=True)
    load = commands.add_parser('import', help='Register bounded manual manifest; no media copying or automatic approval')
    load.add_argument('manifest')
    commands.add_parser('list', help='List inventory, including unverified candidates; not an eligibility claim')
    search = commands.add_parser('search', help='Eligible local-only search; missing exits 3, no acquisition fallback')
    search.add_argument('query')
    search.add_argument('--category', choices=sorted(CATEGORIES))
    search.add_argument('--limit', type=int, default=5, help='1..20')
    select = commands.add_parser('select', help='Exact structured JSON need: local, procedural proposal, opt-in discovery proposal, missing; no execution')
    select.add_argument('need', help='JSON with category, subcategory, actions, tags, scene_types, technical; all constraints required')
    select.add_argument('--discovery-request', help='Optional existing metadata-only discovery request JSON; proposal only, requires later authorization')
    select.add_argument('--limit', type=int, default=5, help='1..20 local results')
    try:
        args = parser.parse_args(argv)
        options = dict(trusted_audio_root=args.trusted_audio_root, animation_catalog=args.animation_catalog)
        path = safe_path(args.catalog)
        catalog = Catalog.from_file(path, args.root, **options) if path.exists() else Catalog(args.root, **options)
        if args.command == 'import':
            ids = catalog.ingest(read_json(args.manifest))
            catalog.save(path)
            result = dict(status='registered', ids=ids)
        elif args.command == 'list':
            result = catalog.document()
        elif args.command == 'select':
            result = catalog.select(read_json(args.need), limit=args.limit,
                                    discovery=read_json(args.discovery_request) if args.discovery_request else None)
        else:
            result = catalog.search(args.query, category=args.category, limit=args.limit)
        print(json.dumps(result, sort_keys=True, allow_nan=False))
        return 3 if result.get('status') == 'missing' else 0
    except (ValueError, OSError, KeyError, TypeError, RecursionError):
        print('error: invalid catalog request', file=sys.stderr)
        return 2
