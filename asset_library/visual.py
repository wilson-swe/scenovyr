"""Operator-established Poly Haven bundles, never manifest-supplied approval.

The descriptor pins the operator's observed official downloads; it is NOT a
signature or remote provenance proof. Keep it outside untrusted import control.
Every use rehashes every dependency and runs our own bounded Blender importer.
"""
import copy
import hashlib
from pathlib import Path
import re
import subprocess
import tempfile

from asset_library import read_bytes, read_json, safe_path

ROLES = {'base_color', 'roughness', 'normal', 'metallic'}


def relative(value):
    if (not isinstance(value, str) or not value or '\\' in value or
            Path(value).is_absolute() or any(p in {'.', '..'} for p in value.split('/'))):
        raise ValueError('invalid visual relative path')
    return value


def bundle_at(root, bundle):
    """Preflight complete bounded bundle, including explicit basename remaps."""
    if (not isinstance(bundle, dict) or set(bundle) !=
            {'path', 'category', 'source_id', 'files', 'maps', 'references'}):
        raise ValueError('invalid visual bundle')
    source = bundle['source_id']
    if not isinstance(source, str) or not re.fullmatch('[a-z0-9_]{1,80}', source):
        raise ValueError('invalid provider asset')
    if bundle['category'] not in {'model', 'material', 'hdri'}:
        raise ValueError('unsupported visual category')
    files = bundle['files']
    if not isinstance(files, list) or not 1 <= len(files) <= 16:
        raise ValueError('invalid visual dependencies')
    paths, total = {}, 0
    for item in files:
        if not isinstance(item, dict) or set(item) != {'path', 'sha256', 'url'}:
            raise ValueError('invalid visual dependency')
        name = relative(item['path'])
        path = safe_path(root / name)
        suffix = path.suffix.lower()
        if suffix not in {'.fbx', '.hdr', '.exr', '.png', '.jpg', '.jpeg'} or name in paths:
            raise ValueError('unsupported or duplicate visual dependency')
        # Exact HTTPS provider URLs, no credentials, queries, redirects or encodings.
        url = item['url']
        if (not isinstance(url, str) or not re.fullmatch(
                r'https://dl\.polyhaven\.org/file/ph-assets/(Models|Textures|HDRIs)/[A-Za-z0-9_./-]+', url)
                or '..' in url or not url.rsplit('/', 1)[-1].startswith(source + '_')
                or Path(url).suffix.lower() != suffix):
            raise ValueError('unpermitted provider URL')
        data = read_bytes(path)
        if hashlib.sha256(data).hexdigest() != item['sha256']:
            raise ValueError('visual dependency hash mismatch')
        total += len(data)
        paths[name] = str(path)
    if total > 128 * 1024 * 1024 or relative(bundle['path']) not in paths:
        raise ValueError('incomplete or oversized visual bundle')
    maps, refs = bundle['maps'], bundle['references']
    if not isinstance(maps, dict) or set(maps) - ROLES or any(v not in paths for v in maps.values()):
        raise ValueError('invalid PBR maps')
    if (not isinstance(refs, dict) or any(not isinstance(k, str) or
            Path(k).name != k or '\\' in k or k in {'.', '..'} or v not in paths
            for k, v in refs.items())):
        raise ValueError('invalid dependency basename remap')
    if bundle['category'] == 'material' and not {'base_color', 'roughness', 'normal'} <= set(maps):
        raise ValueError('incomplete PBR bundle')
    expected = {'model': {'.fbx'}, 'material': {'.jpg', '.jpeg', '.png', '.exr'}, 'hdri': {'.hdr', '.exr'}}
    if Path(bundle['path']).suffix.lower() not in expected[bundle['category']]:
        raise ValueError('visual category format mismatch')
    return paths


def probe(root, bundle):
    """Only the observed result of our factory-startup script is authority."""
    from production_engine.pipeline import resolve_blender
    from scripts.free_audio_library import atomic_json
    blender = resolve_blender()
    script = Path(__file__).resolve().parents[1] / 'production_engine/visual_assets.py'
    with tempfile.TemporaryDirectory(prefix='visual-probe-') as scratch:
        request, result = Path(scratch).resolve() / 'input.json', Path(scratch).resolve() / 'result.json'
        atomic_json(request, dict(root=str(root), bundle=bundle))
        try:
            process = subprocess.run([blender, '--background', '--factory-startup', '--disable-autoexec',
                '--threads', '2', '--python-exit-code', '1', '--python', str(script), '--',
                str(request), str(result)], capture_output=True, text=True, timeout=90)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise ValueError('trusted Blender visual probe unavailable') from error
        if process.returncode or not result.is_file():
            raise ValueError('trusted Blender visual probe failed: ' + (process.stderr + process.stdout)[-2000:])
        return read_json(result)


class VisualLibrary:
    def __init__(self, *, trusted_visual_root, visual_bundles):
        self.root = safe_path(trusted_visual_root)
        self.descriptor = safe_path(visual_bundles)

    def validate(self, path, *, sha256, category, source):
        document = read_json(self.descriptor)
        if (not isinstance(document, dict) or set(document) != {'bundles'} or
                not isinstance(document['bundles'], list) or len(document['bundles']) > 64):
            raise ValueError('invalid operator visual descriptors')
        matches = [b for b in document['bundles'] if isinstance(b, dict) and
                   self.root / relative(b.get('path')) == safe_path(path)]
        if len(matches) != 1:
            raise ValueError('visual asset not uniquely pinned by operator')
        bundle = copy.deepcopy(matches[0])
        bundle_at(self.root, bundle)
        main = next(f for f in bundle['files'] if f['path'] == bundle['path'])
        if (main['sha256'] != sha256 or bundle['category'] != category or
                source != 'https://polyhaven.com/a/' + bundle['source_id']):
            raise ValueError('catalog differs from trusted visual bundle')
        result = probe(self.root, bundle)
        bundle_at(self.root, bundle)  # Probe did not race changed bytes.
        if result.get('ok') is not True:
            raise ValueError('visual import/decode failed')
        return dict(root=str(self.root), bundle=bundle, observed=result)
