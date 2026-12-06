"""Reuse Commons receipt/hash/probe boundary, never metadata-only file claims."""
from copy import deepcopy
import os
from pathlib import Path

from cinematic_audio.library import UsePolicy, CATEGORIES
from production_engine.audio_assets import verified_library
from scripts import free_audio_library as free

from .planning import tokens

POLICY = UsePolicy(('CC0-1.0',))


class VerifiedAssets:
    """Local Commons cache handle, reverified on every public search/ranking call.

    This does not certify ownership: receipts are trusted-local consistency data.
    CC-BY remains unsupported by the existing acquisition trust boundary.
    """
    def __init__(self, root):
        self.root = Path(root).resolve()

    def assets(self):
        records = {}
        for receipt in sorted(self.root.glob('*/*.json')):
            # Historical musical media is retained on disk, never loaded.
            if receipt.parent.name == 'music':
                continue
            saved = free.read_receipt(receipt, self.root)
            if saved is None or saved['candidate']['category'] == 'music':
                raise ValueError('cache receipt or audio integrity check failed')
            # Same ID deduplication and deterministic precedence as existing CLI.
            records.setdefault('commons-' + saved['candidate']['id'], saved)
        document = free.manifest([records[key] for key in sorted(records)])
        return verified_library(document, self.root / 'manifest.json', self.root).search(policy=POLICY)


def load_cache(root):
    """Verify receipts, hashes, probe AND full decode; missing cache is empty.

    Rebuild metadata through free.manifest in memory; do not mutate shared manifests.
    Any invalid sidecar fails closed, including unused records.
    """
    library = VerifiedAssets(root)
    library.assets()
    return library


def rank_assets(cue, library):
    """Rank same-category verified CC0 assets with stable ID tie-breaking.

    Quality comes only from declared clean/noisy tags; absence is explicitly
    unknown. Decode compatibility is verified, not a claim of artistic quality.
    """
    from cinematic_audio.library import finite_number
    if not isinstance(library, VerifiedAssets):
        raise ValueError('library must come from load_cache')
    if (not isinstance(cue, dict) or not isinstance(cue.get('category'), str)
            or cue['category'] not in CATEGORIES or cue['category'] == 'music'):
        raise ValueError('cue requires a supported category')
    finite_number(cue.get('duration'), 'cue duration', positive=True)
    if (not isinstance(cue.get('tags', []), list)
            or any(not isinstance(t, str) for t in cue.get('tags', []))
            or not isinstance(cue.get('mood', ''), str)):
        raise ValueError('invalid cue tags or mood')
    desired = tokens(' '.join(cue.get('tags', [])))
    ranked = []
    for asset in library.assets():
        if asset['category'] != cue['category'] or not POLICY.allows(asset):
            continue
        words = tokens(' '.join([asset['description'], *asset['tags']]))
        relevance = len(desired & words) / max(1, len(desired))
        mood = tokens(cue.get('mood', ''))
        quality = 'clean' in words and 'noisy' not in words
        context = tokens(cue.get('description', ''))
        context_overlap = len(context & words) / max(1, len(context))
        scores = dict(semantic=round(35 * relevance + 5 * context_overlap, 4), category=20,
                      mood=10 if mood and mood & words else 0,
                      duration=round(10 * min(asset['duration'], cue['duration']) /
                                     max(asset['duration'], cue['duration']), 4),
                      technical=10, quality=5 if quality else 0, license=5)
        status = 'selected' if relevance >= .34 else 'weak'
        explanation = (f"{status} semantic overlap {len(desired & words)}/{len(desired)}; "
                       'category exact; duration ratio scored; probe/decode verified; CC0 eligible; '
                       + ('declared clean quality tag' if quality else 'quality unknown or not declared clean'))
        ranked.append(dict(asset=deepcopy(asset), score=round(sum(scores.values()), 4),
                           scores=scores, status=status, explanation=explanation))
    return sorted(ranked, key=lambda r: (-r['score'], r['asset']['id']))


def acquire_assets(document, root, *, max_searches=2, max_downloads=1, max_bytes=free.MAX_BYTES):
    """Explicit opt-in acquisition, never called by plan_audio.

    At most four searches (two API calls each), two fresh details calls and two
    download attempts. Fresh approved metadata is required; no retry/pagination.
    Contact is inherited only here, never returned or included in errors.
    """
    from .planning import plan_audio
    for value, upper in [(max_searches, 4), (max_downloads, 2), (max_bytes, free.MAX_BYTES)]:
        if type(value) is not int or not 0 <= value <= upper:
            raise ValueError('acquisition budgets must be bounded nonnegative integers')
    library = load_cache(root)
    initial = plan_audio(document, library)
    report = dict(status='missing', searches=0, downloads=0, bytes=0, errors=[], plan=initial)
    pending = [c for c in initial['cues'] if c['status'] != 'selected']
    if not pending:
        report['status'] = 'complete'
        return report
    if not max_searches or not max_downloads or not max_bytes:
        return report
    try:
        provider = free.Commons(os.environ.get('BLENDERAI_COMMONS_CONTACT', ''))
        seen = set()
        attempts = 0
        for cue in pending:
            key = (cue['category'], tuple(cue['tags']))
            if key in seen:
                continue
            seen.add(key)
            if report['searches'] >= max_searches or attempts >= max_downloads:
                break
            report['searches'] += 1
            candidates = provider.discover(' '.join(cue['tags']), cue['category'])
            # Provider returns at most 10. Do not import external candidate files.
            for candidate in candidates[:10]:
                if free.decision(candidate) != 'approved':
                    continue
                if candidate['size'] > max_bytes - report['bytes']:
                    continue
                attempts += 1
                pages = provider.details([int(candidate['id'])])
                if len(pages) != 1 or str(pages[0].get('pageid')) != candidate['id']:
                    raise free.ApprovalRequired('source unavailable')
                fresh = free.normalize(pages[0], cue['category'])
                # Never label an unknown sound with desired tags to inflate rank.
                if free.decision(fresh) != 'approved':
                    raise ValueError('fresh source metadata not approved')
                if fresh['size'] > max_bytes - report['bytes']:
                    raise ValueError('fresh source exceeds remaining budget')
                saved = free.cache(fresh, root, provider.get)
                # The source may have a valid signature but not actual media.
                verified_library(free.manifest([saved]), Path(root).resolve() / 'manifest.json',
                                 Path(root).resolve())
                report['downloads'] += 1
                report['bytes'] += fresh['size']
                break
        report['plan'] = plan_audio(document, load_cache(root))
        report['status'] = ('complete' if all(c['status'] == 'selected' for c in report['plan']['cues'])
                            else 'missing')
    except (ValueError, OSError, KeyError, TypeError, AttributeError, IndexError):
        # Do not copy provider errors: they may contain an operator contact.
        report['errors'].append('acquisition unavailable; no retry')
    return report
