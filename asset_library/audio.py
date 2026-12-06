"""Offline bridge to the existing receipt/decode/ranking and director contracts."""
from copy import deepcopy
import io
import itertools
from pathlib import Path
import wave

from asset_library import MAX_JSON, read_bytes, safe_path
from audio_director import assets as existing
from audio_director.planning import plan_audio, validate_production
from cinematic_audio.library import finite_number
from scripts import free_audio_library as free


class AudioLibrary:
    """Operator-established prior Commons cache ONLY, never an external import root.

    Receipts are unsigned consistency records, not independent provenance proof.
    No approval flag, acquisition call, browser or network path exists here.
    An invalid sidecar fails the whole cache closed, just as load_cache does.
    """
    def __init__(self, *, trusted_audio_root):
        self.root = safe_path(trusted_audio_root)
        self.library = self._load()

    def _load(self):
        # Bound and no-follow preflight before invoking legacy readers/decoders.
        receipts = list(itertools.islice((receipt for receipt in self.root.glob('*/*.json')
            if receipt.parent.name not in {'music', 'background_music'}), 1001))
        if len(receipts) > 1000:
            raise ValueError('audio cache receipt limit exceeded')
        for receipt in receipts:
            read_bytes(receipt, MAX_JSON)
            saved = free.read_receipt(receipt, self.root)
            if saved is None:
                raise ValueError('cache receipt or audio integrity check failed')
            read_bytes(Path(saved['path']))
        return existing.load_cache(self.root)

    def _metadata(self, asset):
        path = safe_path(asset['path'])
        receipt = Path(str(path) + '.json')
        read_bytes(receipt, MAX_JSON)
        saved = free.read_receipt(receipt, self.root)
        if saved is None:
            raise ValueError('audio evidence changed')
        canonical = free.manifest([saved])['assets'][0]
        # verified_library replaces source duration with probed duration, within
        # its existing .05s tolerance. All other canonical metadata stays exact.
        if abs(canonical['duration'] - asset['duration']) > .05:
            raise ValueError('audio evidence changed')
        canonical['duration'] = asset['duration']
        if canonical != asset:
            raise ValueError('audio evidence changed')
        item = saved['candidate']
        rate = channels = None
        if path.suffix.lower() == '.wav':
            with wave.open(io.BytesIO(read_bytes(path)), 'rb') as stream:
                rate, channels = stream.getframerate(), stream.getnchannels()
        else:
            # Preserve known source technical metadata; absence is not inferred.
            metadata = item['evidence']['page']['imageinfo'][0].get('metadata', [])
            def integer(names):
                values = [m.get('value') for m in metadata if m.get('name') in names]
                try:
                    numbers = [int(v) for v in values if not isinstance(v, bool) and str(v).isdigit()]
                    return numbers[0] if len(numbers) == len(values) and numbers and len(set(numbers)) == 1 and numbers[0] > 0 else None
                except (ValueError, TypeError):
                    return None
            rate = integer({'sample_rate', 'samplerate'})
            channels = integer({'channels', 'audio_channels'})
        return dict(title=item['title'], creator=item['artist'] or None,
            original_url=item['url'], source=item['source'], source_provider='Wikimedia Commons',
            license='CC0-1.0', license_evidence=deepcopy(item['evidence']), commercial_use=True,
            attribution_required=False, attribution='', duration=asset['duration'],
            format=path.suffix.lower().lstrip('.'), sample_rate=rate, channels=channels,
            intended_cinematic_use=item['category'], mood=None, event_category=item['category'],
            tags=deepcopy(item['tags']), sha256=saved['sha256'], imported_at=saved.get('verified_at'),
            technical_validation='existing_full_probe_and_decode',
            technical_metadata_source='decoded_wav' if path.suffix.lower() == '.wav' else 'source_metadata_or_unknown')

    def validate_catalog_audio(self, path, *, sha256, subcategory):
        """Bridge one Catalog record to freshly verified cache bytes, not a report.

        The existing probe returns duration only. Compressed sample rate/channels
        therefore remain unknown; source metadata is never measured compatibility.
        """
        path = safe_path(path)
        for asset in self.library.assets():
            if safe_path(asset['path']) != path:
                continue
            metadata = self._metadata(asset)
            if metadata['sha256'] != sha256 or asset['category'] != subcategory:
                raise ValueError('catalog audio does not match verified cache')
            return dict(duration=asset['duration'], source=metadata['source'],
                        license=metadata['license'], attribution=metadata['attribution'],
                        evidence=deepcopy(metadata['license_evidence']))
        raise ValueError('catalog audio is not in verified cache')

    def search(self, cue):
        """Existing deterministic ranking; only selected candidates are available.

        Weak matches remain visible as candidates but never imply availability.
        Bytes, receipts, license and full decode are checked on every call.
        """
        if not isinstance(cue, dict):
            raise ValueError('invalid audio cue')
        free.require_category(cue.get('category'))
        if free.requests_music(cue.get('description'), cue.get('mood'), *cue.get('tags', [])):
            raise ValueError('Unsupported audio request')
        self.library = self._load()
        ranked = existing.rank_assets(cue, self.library)
        for candidate in ranked:
            candidate['metadata'] = self._metadata(candidate['asset'])
        return dict(status='available' if any(c['status'] == 'selected' for c in ranked) else 'missing',
                    candidates=ranked)


def translate_contacts(document, contacts=None):
    """Actual contact times are scene-relative seconds, keyed by walking event ID.

    None preserves legacy behavior. A supplied mapping must cover EVERY walking
    event (1..64 strictly increasing times inside its interval). No count-based
    interpolation occurs. First contact retains the original ID for anchors.
    """
    production = validate_production(document)
    if contacts is None:
        return production, {}
    if not isinstance(contacts, dict):
        raise ValueError('contact mapping required')
    expected = {e.get('id') for s in production['scenes'] for key in ('actions', 'events')
                for e in s.get(key, []) if e['kind'] == 'walking'}
    if None in expected or set(contacts) != expected:
        raise ValueError('contacts must cover identified walking events exactly')
    absolute = {}
    for scene in production['scenes']:
        for key in ('actions', 'events'):
            if key not in scene:
                continue
            entries = []
            for event in scene[key]:
                if event['kind'] != 'walking':
                    entries.append(event)
                    continue
                times = contacts[event['id']]
                if not isinstance(times, list) or not 1 <= len(times) <= 64:
                    raise ValueError('actual contacts require 1..64 timestamps')
                previous = -1
                end = event['start'] + event['duration']
                for time in times:
                    finite_number(time, 'contact time')
                    if not event['start'] <= time < end or time <= previous:
                        raise ValueError('contact times must be ordered inside walking interval')
                    previous = time
                absolute[event['id']] = [scene['start'] + time for time in times]
                for index, time in enumerate(times):
                    entry = dict(event, start=time,
                        duration=min(.25, (times[index + 1] if index + 1 < len(times) else end) - time),
                        id=event['id'] if index == 0 else f"{event['id']}:contact-{index + 1}")
                    entry.pop('contacts', None)  # One explicit event, never heuristic spacing.
                    entries.append(entry)
            scene[key] = entries
    # Reuse all existing bounds, ID collision, schema and per-scene event limits.
    return validate_production(production), absolute


def select_audio(document, *, trusted_audio_root, contacts=None, propose=False):
    """Return mixer-ready production plus the unchanged director cue-plan schema.

    Reports are NOT mixer authority: pass result['production'] to build_timeline
    or mix_audio. The existing mixer revalidates/reselects and may skip overlaps.
    No media is acquired, even when a future acquisition proposal is requested.
    """
    if type(propose) is not bool:
        raise ValueError('propose must be boolean')
    production, absolute = translate_contacts(document, contacts)
    cache = AudioLibrary(trusted_audio_root=trusted_audio_root)
    plan = plan_audio(production, cache.library)
    missing = list(dict.fromkeys(c['source_event_id'] or c['id'] for c in plan['cues']
                                 if c['status'] != 'selected'))
    metadata = {c['asset']['id']: cache._metadata(c['asset']) for c in plan['cues'] if c['asset']}
    proposal = None
    if missing and propose:
        proposal = dict(executor='audio_director.assets.acquire_assets', requires_authorization=True,
                        production=deepcopy(production), max_searches=2, max_downloads=1,
                        max_bytes=free.MAX_BYTES, executed=False)
    return dict(production=production, plan=plan, metadata=metadata, missing=missing,
                contact_events=absolute, frame_perfect_measured=False, acquisition_proposal=proposal)
