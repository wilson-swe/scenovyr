"""Bounded Commons discovery, CC0 verification and offline effects/ambience; music unsupported."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import tempfile
from datetime import datetime, timezone
from urllib.parse import unquote, urlencode, urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler

API = 'https://commons.wikimedia.org/w/api.php'
CC0 = 'https://creativecommons.org/publicdomain/zero/1.0/'
POLICY = 'https://www.mediawiki.org/wiki/Wikimedia_APIs/Access_policy'
REUSE = 'https://commons.wikimedia.org/wiki/Commons:Reusing_content_outside_Wikimedia/technical'
CATEGORIES = {'ambience', 'footsteps', 'doors', 'metallic_impacts',
              'suspense_effects', 'transitions', 'environmental'}
MAX_BYTES = 25 * 1024 * 1024
SUFFIXES = {'.ogg', '.oga', '.wav', '.mp3', '.flac'}


def requests_music(*values):
    """Reject explicit music terminology, not an audio-content classifier."""
    return any(isinstance(value, str) and re.search(
        r'(?<!\w)(?:music|musical|soundtrack|background_music|música|musica)(?!\w)',
        value, re.IGNORECASE) for value in values)


def require_category(category):
    if not isinstance(category, str) or category not in CATEGORIES:
        raise ValueError('Unsupported audio request')


class ApprovalRequired(ValueError):
    """The candidate is not eligible for unattended download."""


def allowed_url(url, host, prefix):
    try:
        p = urlsplit(url)
        decoded = unquote(p.path)
        return (isinstance(url, str) and not any(c.isspace() or ord(c) < 32 for c in url)
                and p.scheme == 'https' and p.netloc == host and not p.username
                and p.path.startswith(prefix) and not p.fragment and not p.query
                and '\\' not in decoded and not any(s in {'.', '..'} for s in decoded.split('/')))
    except (TypeError, ValueError, AttributeError):
        return False


def upload_url(url):
    if not allowed_url(url, 'upload.wikimedia.org', '/wikipedia/commons/'):
        return False
    path = urlsplit(url).path
    # Only original files in Commons' hashed storage; no thumbnails, redirects,
    # encoded separators, traversal or other Wikimedia projects.
    return (re.fullmatch(r'/wikipedia/commons/[0-9a-f]/[0-9a-f]{2}/[^/]+', path) is not None
            and re.search(r'%2f|%5c|%25', path, re.IGNORECASE) is None
            and Path(path).suffix.lower() in SUFFIXES)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ApprovalRequired('Redirect refused; review download permissions manually')


class Commons:
    def __init__(self, contact):
        if not contact or '\n' in contact or '\r' in contact:
            raise ValueError('A descriptive operator contact is required')
        self.agent = 'BlenderAI-FreeAudio/1.0 (' + contact + ')'
        self.opener = build_opener(NoRedirect())

    def get(self, url):
        api_url = (isinstance(url, str) and url.startswith(API + '?')
                   and not any(c.isspace() or ord(c) < 32 for c in url)
                   and not urlsplit(url).fragment)
        if not (api_url or upload_url(url)):
            raise ApprovalRequired('Non-official endpoint refused')
        with self.opener.open(Request(url, headers={'User-Agent': self.agent}), timeout=20) as response:
            data = response.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise ValueError('Response exceeds 25 MiB limit')
        return data

    def api(self, **params):
        body = json.loads(self.get(API + '?' + urlencode(dict(
            action='query', format='json', maxlag=5, **params))))
        if 'error' in body:
            raise ApprovalRequired('Commons API refused request: ' + str(body['error'].get('code')))
        return list(body.get('query', {}).get('pages', {}).values())

    def details(self, ids):
        return self.api(pageids='|'.join(str(i) for i in ids), prop='imageinfo',
                        iiprop='url|size|sha1|mime|mediatype|metadata|extmetadata', iiextmetadatalanguage='en')

    def discover(self, query, category):
        require_category(category)
        if requests_music(query):
            raise ValueError('Unsupported audio request')
        # Single bounded batch; no scraping, pagination, or harvesting.
        pages = self.api(generator='search', gsrsearch=query + ' filetype:audio',
                         gsrnamespace=6, gsrlimit=10)
        ids = [p['pageid'] for p in pages if 'pageid' in p]
        return [normalize(p, category) for p in self.details(ids)] if ids else []


def duration_from(info):
    # TimedMediaHandler exposes duration in imageinfo.metadata, not an
    # imageinfo.duration field. Ogg and getID3-backed handlers differ in key.
    values = []
    for entry in info.get('metadata', []):
        if entry.get('name') in {'length', 'playtime_seconds'}:
            try:
                value = float(entry['value'])
            except (ValueError, TypeError, KeyError):
                return None
            if isinstance(entry['value'], bool) or not math.isfinite(value) or value <= 0:
                return None
            values.append(value)
    return values[0] if values and len(set(values)) == 1 else None


def normalize(page, category):
    infos = page.get('imageinfo') or [{}]
    info = infos[0]
    meta = info.get('extmetadata', {})

    def value(key):
        return meta.get(key, {}).get('value')

    license_url = value('LicenseUrl')
    # Exact metadata identities only: this never requests an HTTP license URL.
    if license_url in ('//creativecommons.org/publicdomain/zero/1.0/',
                       'http://creativecommons.org/publicdomain/zero/1.0/deed.en'):
        license_url = CC0
    original_url = info.get('url', '')
    if isinstance(original_url, str):
        base, separator, query = original_url.partition('?')
        # Commons imageinfo's observed tracking suffix is not a fetch endpoint.
        # Keep the transport whitelist strict and preserve the raw page below.
        if (separator and '#' not in original_url
                and query == 'utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=original'
                and upload_url(base)):
            original_url = base
    restrictions = [value(k) for k in ('Restrictions', 'LicenseRestrictions') if value(k)]
    return dict(id=str(page.get('pageid', '')), title=page.get('title', ''),
                source=info.get('descriptionurl', ''), url=original_url,
                license_url=license_url, license_name=value('LicenseShortName'),
                attribution_required={'true': True, 'false': False}.get(value('AttributionRequired')),
                restrictions='; '.join(restrictions),
                artist=value('Artist') or '', tags=[], category=category,
                duration=duration_from(info), size=info.get('size'),
                media_type=info.get('mediatype'), mime=info.get('mime'),
                evidence={'api': API, 'page': page, 'sha1': info.get('sha1'),
                          'download_policy': POLICY, 'reuse_policy': REUSE})


def decision(item):
    """Whitelist unambiguous CC0 records from a fresh API result; not legal advice.

    Evidence is a consistency record, not a signature. Only Commons.details()
    establishes provenance at download time; never import external candidates.
    """
    try:
        evidence = item.get('evidence', {})
        canonical = normalize(evidence['page'], item.get('category'))
        # Caller-assigned category and descriptive tags are the only editable
        # fields. A copied API marker alone cannot override license metadata.
        if any(item.get(k) != v for k, v in canonical.items() if k not in {'tags', 'evidence'}):
            return 'approval_required'
        duration, size = item.get('duration'), item.get('size')
        tags = item.get('tags', [])
        valid = (item.get('license_url') == CC0 and item.get('license_name') == 'CC0'
                 and re.fullmatch(r'[1-9][0-9]*', item.get('id', ''))
                 and item.get('title', '').startswith('File:')
                 and allowed_url(item.get('source'), 'commons.wikimedia.org', '/wiki/File:')
                 and upload_url(item.get('url'))
                 and item.get('media_type') == 'AUDIO'
                 and item.get('mime') in {'audio/ogg', 'application/ogg', 'audio/wav', 'audio/x-wav',
                                          'audio/mpeg', 'audio/flac', 'audio/x-flac'}
                 and item.get('attribution_required') is False and item.get('restrictions') == ''
                 and item.get('category') in CATEGORIES
                 and not requests_music(item.get('title'), *tags)
                 and isinstance(tags, list) and all(isinstance(t, str) and t.strip() for t in tags)
                 and isinstance(duration, (int, float)) and not isinstance(duration, bool)
                 and math.isfinite(duration) and duration > 0
                 and isinstance(size, int) and not isinstance(size, bool) and 0 < size <= MAX_BYTES
                 and evidence.get('api') == API and evidence.get('download_policy') == POLICY
                 and evidence.get('reuse_policy') == REUSE
                 and evidence.get('sha1') == canonical['evidence']['sha1']
                 and re.fullmatch(r'[0-9a-f]{40}', evidence.get('sha1', '')))
        return 'approved' if valid else 'approval_required'
    except (KeyError, TypeError, ValueError, AttributeError, IndexError):
        return 'approval_required'


def atomic_json(path, value):
    atomic_bytes(path, (json.dumps(value, indent=2, sort_keys=True) + '\n').encode())


def atomic_bytes(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        name = temp.name
        temp.write(data)
    try:
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def cache_path(item, root):
    require_category(item['category'])
    folder = Path(root).resolve() / item['category']
    path = folder / ('commons-' + item['id'] + Path(urlsplit(item['url']).path).suffix.lower())
    if folder.is_symlink() or path.is_symlink() or Path(str(path) + '.json').is_symlink():
        raise ValueError('Symlink cache entry refused')
    return path


def verify_bytes(item, data):
    if len(data) != item['size'] or not 0 < len(data) <= MAX_BYTES:
        raise ValueError('Audio size differs from verified source metadata')
    if hashlib.sha1(data).hexdigest() != item['evidence']['sha1']:
        raise ValueError('Audio digest differs from verified source metadata')
    suffix = Path(urlsplit(item['url']).path).suffix.lower()
    signatures = {'.ogg': b'OggS', '.oga': b'OggS', '.wav': b'RIFF', '.flac': b'fLaC'}
    if suffix in signatures and not data.startswith(signatures[suffix]):
        raise ValueError('Downloaded bytes do not match the audio format')
    if suffix == '.wav' and data[8:12] != b'WAVE':
        raise ValueError('Downloaded bytes do not match WAVE format')
    if suffix == '.mp3' and not (data.startswith(b'ID3') or
                                len(data) >= 2 and data[0] == 255 and data[1] & 0xe0 == 0xe0):
        raise ValueError('Downloaded bytes do not match MP3 format')


def read_receipt(receipt, root, expected=None):
    """Reuse only bounded local bytes at the canonical path, never receipt paths."""
    try:
        if (receipt.parent.parent != Path(root).resolve() or receipt.parent.is_symlink()
                or receipt.is_symlink() or receipt.stat().st_size > MAX_BYTES):
            return None
        saved = json.loads(receipt.read_text())
        item = saved['candidate']
        if decision(item) != 'approved' or (expected is not None and item != expected):
            return None
        path = cache_path(item, root)
        if receipt != Path(str(path) + '.json') or saved['path'] != str(path):
            return None
        if not path.is_file() or path.stat().st_size != item['size']:
            return None
        data = path.read_bytes()
        verify_bytes(item, data)
        if saved['sha256'] != hashlib.sha256(data).hexdigest():
            return None
        return saved
    except (ValueError, OSError, KeyError, TypeError):
        return None


def cache(item, root, fetch):
    if decision(item) != 'approved':
        raise ApprovalRequired('License or automated-download permission uncertain; ask for approval; no download')
    path = cache_path(item, root)
    receipt = Path(str(path) + '.json')
    saved = read_receipt(receipt, root, item)
    if saved:
        return saved
    data = fetch(item['url'])
    verify_bytes(item, data)
    saved = dict(candidate=item, path=str(path), sha256=hashlib.sha256(data).hexdigest(),
                 verified_at=datetime.now(timezone.utc).isoformat(),
                 approval='CC0-only official Commons API policy v1', license_url=CC0, id=item['id'])
    atomic_bytes(path, data)
    atomic_json(receipt, saved)
    return saved


def _adopt_verified_bytes(item, source, root, sha256):
    """Adopt authorized browser bytes after fresh API metadata, never a receipt import.

    The CLI obtains item from Commons.details(), exactly as download does. Neither
    an external candidate JSON nor a trusted flag is accepted. Decode an immutable
    bounded snapshot before cache() writes anything; media is never fetched here.
    """
    from asset_library import read_bytes, safe_path
    from production_engine.audio_assets import probe_audio
    if decision(item) != 'approved':
        raise ApprovalRequired('License or automated-download permission uncertain; ask for approval; no download')
    data = read_bytes(source)
    if not isinstance(sha256, str) or not re.fullmatch(r'[0-9a-f]{64}', sha256) or hashlib.sha256(data).hexdigest() != sha256:
        raise ValueError('Authorized download SHA256 mismatch')
    verify_bytes(item, data)
    root = safe_path(root)
    path = cache_path(item, root)
    receipt = Path(str(path) + '.json')
    # Adoption cannot repair/overwrite an inconsistent existing cache entry.
    if (path.exists() or receipt.exists()) and read_receipt(receipt, root, item) is None:
        raise ValueError('Existing cache entry conflicts with authorized download')
    with tempfile.TemporaryDirectory(prefix='audio-adopt-') as scratch:
        snapshot = Path(scratch) / path.name
        snapshot.write_bytes(data)
        probe_audio(snapshot, item['duration'])
    return cache(item, root, lambda url: data)


def manifest(records):
    """Exact cinematic_audio.library schema; evidence remains in sidecar receipts."""
    records = list(records)
    for record in records:
        require_category(record['candidate']['category'])
    return {'assets': [dict(id='commons-' + r['candidate']['id'], path=r['path'],
                           description=r['candidate']['title'], tags=r['candidate'].get('tags', []),
                           duration=r['candidate']['duration'], category=r['candidate']['category'],
                           source=r['candidate']['source'], license='CC0-1.0', attribution='',
                           restrictions=[]) for r in records]}


def select(assets, scene):
    """Offline exact category/tags matching. No inferred or implicit substitution."""
    require_category(scene.get('category'))
    if requests_music(*scene.get('tags', [])):
        raise ValueError('Unsupported audio request')
    matches = [a for a in assets if not requests_music(a.get('description'), a.get('title'), *a.get('tags', []))
               and a.get('category') == scene.get('category')
               and set(scene.get('tags', [])).issubset(a.get('tags', [])) and Path(a['path']).is_file()]
    return sorted(matches, key=lambda a: a['id'])[0] if matches else None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--contact', help='Descriptive contact URL/email required for network requests')
    sub = parser.add_subparsers(dest='command', required=True)
    search = sub.add_parser('discover', help='Search official Commons API; metadata only, no audio download')
    search.add_argument('query')
    search.add_argument('--category', choices=sorted(CATEGORIES), required=True)
    download = sub.add_parser('download', help='Reverify one Commons page ID and cache only approved CC0 audio')
    download.add_argument('page_id', type=int)
    download.add_argument('--category', choices=sorted(CATEGORIES), required=True)
    download.add_argument('--tag', action='append', default=[], help='Descriptive tag, including mood; repeatable')
    download.add_argument('--root', type=Path, default=Path('audio-library'))
    adoption = sub.add_parser('adopt', help='Verify fresh official CC0 metadata and fully decode an authorized local download; no media download')
    adoption.add_argument('page_id', type=int)
    adoption.add_argument('source', type=Path, help='Authorized local recording, not a receipt or manifest')
    adoption.add_argument('--sha256', required=True, help='Expected SHA256 of the authorized downloaded bytes')
    adoption.add_argument('--category', choices=sorted(CATEGORIES), required=True)
    adoption.add_argument('--tag', action='append', default=[], help='Observed descriptive tag; repeatable')
    adoption.add_argument('--root', type=Path, required=True, help='Operator-established cache destination')
    choose = sub.add_parser('select', help='Offline scene JSON {category,tags} matching; explicit unavailable')
    choose.add_argument('manifest', type=Path)
    choose.add_argument('scene', type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == 'select':
            assets = json.loads(args.manifest.read_text())['assets']
            result = select(assets, json.loads(args.scene.read_text()))
            print(json.dumps({'status': 'available' if result else 'unavailable', 'asset': result}))
            return 0 if result else 3
        if requests_music(args.query if args.command == 'discover' else '', *getattr(args, 'tag', [])):
            raise ValueError('Unsupported audio request')
        provider = Commons(args.contact)
        if args.command == 'discover':
            results = provider.discover(args.query, args.category)
            print(json.dumps([dict(candidate=r, status=decision(r)) for r in results], indent=2))
            return 0
        pages = provider.details([args.page_id])
        if len(pages) != 1 or str(pages[0].get('pageid')) != str(args.page_id):
            raise ApprovalRequired('Source file unavailable; no substitute selected')
        item = normalize(pages[0], args.category)
        item['tags'] = sorted(set(args.tag))
        root = args.root.resolve()
        saved = (_adopt_verified_bytes(item, args.source, args.root, args.sha256) if args.command == 'adopt'
                 else cache(item, root, provider.get))
        # Rebuild only from consistent receipts under this root. IDs are unique
        # even when the same Commons file has been assigned multiple categories.
        records = {'commons-' + saved['candidate']['id']: saved}
        for path in sorted(root.glob('*/*.json')):
            record = read_receipt(path, root)
            if record:
                records.setdefault('commons-' + record['candidate']['id'], record)
        atomic_json(root / 'manifest.json', manifest([records[k] for k in sorted(records)]))
        print(json.dumps({'status': 'available', 'asset': manifest([saved])['assets'][0]}))
        return 0
    except (ValueError, OSError, KeyError, TypeError, AttributeError, IndexError) as exc:
        print(json.dumps({'status': 'approval_required' if isinstance(exc, ApprovalRequired) else 'unavailable',
                          'message': str(exc)}))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
