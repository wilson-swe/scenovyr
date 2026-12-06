"""Additive, conservative discovery; production engine remains independent."""
import argparse
import itertools
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit

from scripts import free_audio_library as free
from . import browser

TYPES = {'model_3d', 'pbr_texture', 'hdri', 'sound_effect',
         'visual_reference', 'asset_metadata'}
AUDIO = {'sound_effect'}
FIELDS = {'asset_type', 'keywords', 'desired_style', 'target_format', 'allowed_licenses',
          'commercial_use', 'max_file_size', 'search_budget', 'download_budget'}


def text(value, limit=160, empty=False):
    return (isinstance(value, str) and len(value) <= limit and (empty or bool(value.strip()))
            and all(c.isprintable() for c in value))


def validate(value):
    if not isinstance(value, dict) or set(value) != FIELDS:
        return False
    def integer(key, low, high):
        return type(value[key]) is int and low <= value[key] <= high
    return (isinstance(value['asset_type'], str) and value['asset_type'] in TYPES
            and isinstance(value['keywords'], list) and 1 <= len(value['keywords']) <= 5
            and all(text(word) for word in value['keywords'])
            and text(value['desired_style'], empty=True)
            and not free.requests_music(*value['keywords'], value['desired_style'])
            and isinstance(value['target_format'], str)
            and re.fullmatch(r'[a-z0-9]{1,12}', value['target_format']) is not None
            and isinstance(value['allowed_licenses'], list) and 1 <= len(value['allowed_licenses']) <= 8
            and all(text(license, 64) for license in value['allowed_licenses'])
            and type(value['commercial_use']) is bool
            and integer('max_file_size', 1, free.MAX_BYTES)
            and integer('search_budget', 0, 3) and integer('download_budget', 0, free.MAX_BYTES))


def matches(item, request):
    # Reuse exact legacy license/provenance/type gate; only add request constraints.
    return (free.decision(item) == 'approved' and 'CC0-1.0' in request['allowed_licenses']
            and item['size'] <= request['max_file_size']
            and Path(urlsplit(item['url']).path).suffix == '.' + request['target_format'])


def result(item, validation, path=None):
    value = dict(title=item['title'][:160], source=item['source'][:1024], validation=validation)
    if path is not None:
        value['path'] = path
    return value


def local(request, root, limit):
    if root is None:
        return []
    from production_engine.audio_assets import probe_audio
    root = Path(root)
    if root.is_symlink():
        raise ValueError('Invalid cache root')
    root = root.resolve()
    found = []
    # A hard ceiling on inspected receipts and decoded assets; no recursive scan.
    receipts = itertools.chain.from_iterable((root / name).glob('*.json')
                                             for name in sorted(free.CATEGORIES))
    for receipt in itertools.islice(receipts, 100):
        saved = free.read_receipt(receipt, root)
        if not saved:
            continue
        item = saved['candidate']
        haystack = (item['title'] + ' ' + ' '.join(item['tags'])).casefold()
        terms = request['keywords'] + ([request['desired_style']] if request['desired_style'] else [])
        if not matches(item, request) or not all(term.casefold() in haystack for term in terms):
            continue
        try:
            probe_audio(Path(saved['path']), item['duration'])
        except (ValueError, OSError):
            continue
        found.append(result(item, 'verified_local_audio', saved['path']))
        if len(found) >= limit:
            break
    return found


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # Never echo user-supplied argument values, paths or contact details.
        raise ValueError('Invalid arguments')


def main(argv=None):
    parser = Parser(description='Read one JSON request from stdin. Required fields: ' +
                    ', '.join(sorted(FIELDS)) + '. Music is unsupported. See docs/ASSET_DISCOVERY.md for units and caps.')
    parser.add_argument('--contact', help='Explicit public operator contact for Commons API; never auto-read env')
    parser.add_argument('--root', help='Explicit dedicated Commons cache root; omit to skip local lookup')
    parser.add_argument('--browser', action='store_true', help='Opt in to Commons public-page discovery; no downloads')
    parser.add_argument('--download-page-id', help='Explicit fresh Commons audio page ID; requires root and budgets')
    parser.add_argument('--max-results', type=int, default=5, help='1..10 (default 5)')
    parser.add_argument('--timeout-ms', type=int, default=10000, help='Browser deadline 1000..15000')
    parser.add_argument('--max-requests', type=int, default=20, help='Browser HTTP request cap 1..30')
    usage = dict(search_calls=0, downloaded_bytes=0)
    def emit(status, message, results=None, code=0):
        document = dict(status=status, message=message, results=results or [], usage=usage)
        encoded = json.dumps(document)
        if len(encoded.encode()) > 65536:
            encoded = json.dumps(dict(status='rejected', message='Response limit exceeded', results=[], usage=usage))
            code = 2
        print(encoded)
        return code
    try:
        args = parser.parse_args(argv)
        raw = sys.stdin.read(8193)
        request = json.loads(raw) if len(raw) <= 8192 else None
        if (not validate(request) or not 1 <= args.max_results <= 10
                or not 1000 <= args.timeout_ms <= 15000 or not 1 <= args.max_requests <= 30):
            return emit('rejected', 'Invalid request', code=2)
    except (ValueError, TypeError, RecursionError):
        return emit('rejected', 'Invalid request', code=2)

    audio = request['asset_type'] in AUDIO
    category = 'environmental'
    try:
        if args.download_page_id is not None:
            # Reserve worst-case transfer BEFORE any provider call. Browser output cannot enter here.
            if (not audio or args.browser or not args.root or not args.contact
                    or not re.fullmatch(r'[1-9][0-9]{0,11}', args.download_page_id)
                    or request['search_budget'] < 1
                    or request['download_budget'] < free.MAX_BYTES
                    or request['desired_style']):
                return emit('rejected', 'Download requires explicit audio approval and sufficient budgets', code=2)
            provider = free.Commons(args.contact)
            usage['search_calls'] = 1
            pages = provider.details([int(args.download_page_id)])
            if len(pages) != 1 or str(pages[0].get('pageid')) != args.download_page_id:
                return emit('rejected', 'Fresh compatible Commons audio unavailable', code=2)
            item = free.normalize(pages[0], category)
            if not matches(item, request):
                return emit('rejected', 'Fresh compatible Commons audio unavailable', code=2)
            root = Path(args.root)
            if root.is_symlink():
                return emit('rejected', 'Invalid cache root', code=2)
            # cache reuses canonical receipt paths, license gate, byte checks and integrity.
            def fetch(url):
                data = provider.get(url)
                usage['downloaded_bytes'] += len(data)
                return data
            saved = free.cache(item, root.resolve(), fetch)
            return emit('available', 'Commons cache bytes verified; production decode/import is separate',
                        [result(item, 'verified_commons_cache', saved['path'])])

        if audio:
            results = local(request, args.root, args.max_results)
            if results:
                return emit('available', 'Verified local audio', results)
            if args.contact and request['search_budget'] >= 2:
                provider = free.Commons(args.contact)
                usage['search_calls'] = 2  # discover makes at most search + details; reserve both.
                query = ' '.join(request['keywords'] + ([request['desired_style']] if request['desired_style'] else []))
                items = provider.discover(query, category)
                results = [result(item, 'metadata_only') for item in items[:10] if matches(item, request)]
                if results:
                    return emit('candidates', 'API metadata only; style/relevance and bytes not validated',
                                results[:args.max_results])
        if args.browser and usage['search_calls'] < request['search_budget']:
            # For audio with an API budget, API is always attempted first. No fallback on exceptions.
            if audio and usage['search_calls'] != 2:
                return emit('rejected', 'API-first audio search requires contact and a two-call budget', code=2)
            usage['search_calls'] += 1
            query = ' '.join(request['keywords'] + ([request['desired_style']] if request['desired_style'] else []))
            candidates = browser.discover(query, max_results=args.max_results,
                                          timeout_ms=args.timeout_ms, max_requests=args.max_requests)
            if candidates:
                return emit('candidates', 'Untrusted page links; license, size, format and compatibility unknown',
                            [dict(item, validation='untrusted_browser_candidate') for item in candidates])
        return emit('unavailable' if audio else 'unsupported',
                    'No compatible verified asset; browser may be unavailable; no substitute or import', code=3)
    except (ValueError, OSError, KeyError, TypeError, AttributeError, IndexError):
        # API errors/refusals are terminal, not a reason to evade policy with a browser.
        return emit('rejected', 'Provider failed or refused; no fallback', code=2)
