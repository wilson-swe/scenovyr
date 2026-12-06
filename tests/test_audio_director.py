"""Offline trust-boundary and public planning tests; tones are not artistic assets."""
import copy
import hashlib
import json
import math
from pathlib import Path
import struct
import tempfile
import unittest
import wave
from unittest.mock import patch

from scripts import free_audio_library as free


def production():
    return {'version': 1, 'scenes': [dict(id='safe', start=3, duration=8,
        description='A mysterious discovery in a warehouse', environment='warehouse',
        tone='mysterious', actions=[dict(kind='walking', start=0, duration=2, contacts=3)],
        events=[dict(kind='safe_open', start=3, duration=1),
                dict(kind='reveal', start=6, duration=1)],
        narration=[dict(start=1, duration=3, text='La caja se abre.')],
        transition='cut')]}


class DirectorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='audio-director-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        wav = self.root / 'tone.wav'
        with wave.open(str(wav), 'wb') as out:
            out.setparams((1, 2, 8000, 0, 'NONE', 'not compressed'))
            out.writeframes(b''.join(struct.pack('<h', int(2000 * math.sin(i * math.pi / 20)))
                                     for i in range(8000)))
        self.data = wav.read_bytes()
        self.cache = self.root / 'cache'

    def page(self, number=42, title='Metal safe opening'):
        return {'pageid': number, 'title': 'File:' + title + '.wav', 'imageinfo': [{
            'descriptionurl': 'https://commons.wikimedia.org/wiki/File:Tone.wav',
            'url': 'https://upload.wikimedia.org/wikipedia/commons/a/ab/Tone.wav',
            'size': len(self.data), 'sha1': hashlib.sha1(self.data).hexdigest(),
            'mediatype': 'AUDIO', 'mime': 'audio/wav',
            'metadata': [{'name': 'length', 'value': '1'}],
            'extmetadata': {k: {'value': v} for k, v in {
                'LicenseUrl': free.CC0, 'LicenseShortName': 'CC0',
                'AttributionRequired': 'false', 'Restrictions': ''}.items()}}]}

    def save(self, category='doors', tags=None, number=42, title='Metal safe opening'):
        item = free.normalize(self.page(number, title), category)
        item['tags'] = tags or []
        return free.cache(item, self.cache, lambda url: self.data)

    def test_structured_mapping_absolute_timing_narration_transition(self):
        from audio_director import plan_audio
        result = plan_audio(production())
        self.assertEqual(result['version'], 1)
        self.assertEqual(result['duration'], 11)
        self.assertEqual(result['narration'], [dict(scene_id='safe', start=4, duration=3,
                                                   text='La caja se abre.')])
        cues = result['cues']
        self.assertEqual([c['start'] for c in cues if c['category'] == 'footsteps'], [3, 3 + 2/3, 3 + 4/3])
        self.assertEqual({c['category'] for c in cues},
                         {'footsteps', 'doors', 'ambience', 'metallic_impacts', 'transitions'})
        self.assertEqual(next(c['start'] for c in cues if c['category'] == 'doors'), 6)
        self.assertEqual(next(c['start'] for c in cues if c['category'] == 'metallic_impacts'), 9)
        self.assertTrue(all(c['start'] + c['duration'] <= 11 for c in cues))
        self.assertTrue(all(c['status'] == 'missing' and c['asset'] is None for c in cues))
        self.assertTrue(all(c['reason'] for c in cues))
        self.assertEqual(result, plan_audio(production()))

    def test_schema_rejects_nonfinite_out_of_bounds_unknown_and_unbounded_contacts(self):
        from audio_director import plan_audio
        cases = []
        for field, value in [('duration', float('nan')), ('start', float('inf')),
                             ('duration', True), ('duration', 0), ('unknown', 'x')]:
            item = production()
            item['scenes'][0][field] = value
            cases.append(item)
        for changes in [dict(start=-1), dict(start=7, duration=2), dict(contacts=0),
                        dict(contacts=65), dict(contacts=True), dict(kind='unknown')]:
            item = production()
            item['scenes'][0]['actions'][0].update(changes)
            cases.append(item)
        item = production()
        item['version'] = True
        cases.append(item)
        item = production()
        item['scenes'].append(copy.deepcopy(item['scenes'][0]))
        cases.append(item)
        for item in cases:
            with self.subTest(item=item), self.assertRaises(ValueError):
                plan_audio(item)
        boundary = production()
        boundary['scenes'][0]['actions'][0]['contacts'] = 64
        self.assertEqual(sum(c['category'] == 'footsteps' for c in plan_audio(boundary)['cues']), 64)

    def test_semantic_ranking_explanations_weak_missing_and_metadata(self):
        from audio_director import load_cache, plan_audio, rank_assets
        self.save(tags=['metal', 'safe', 'clean'])
        self.save(number=43, title='Unrelated birds')
        library = load_cache(self.cache)
        result = plan_audio(production(), library)
        door = next(c for c in result['cues'] if c['category'] == 'doors')
        self.assertEqual(door['status'], 'selected')
        self.assertEqual(door['asset']['id'], 'commons-42')
        self.assertTrue(Path(door['asset']['path']).is_absolute())
        self.assertEqual(door['asset']['source'], self.page()['imageinfo'][0]['descriptionurl'])
        self.assertEqual(door['asset']['attribution'], '')
        self.assertEqual(door['asset']['license'], 'CC0-1.0')
        ranked = rank_assets(door, library)
        self.assertEqual([r['asset']['id'] for r in ranked], ['commons-42', 'commons-43'])
        self.assertEqual(set(ranked[0]['scores']),
                         {'semantic', 'category', 'mood', 'duration', 'technical', 'quality', 'license'})
        self.assertGreater(ranked[0]['scores']['semantic'], ranked[1]['scores']['semantic'])
        self.assertEqual(ranked[0]['scores']['technical'], 10)
        self.assertEqual(ranked[0]['scores']['license'], 5)
        self.assertEqual(ranked[0]['scores']['quality'], 5)
        self.assertEqual(ranked[1]['scores']['quality'], 0)
        self.assertTrue(ranked[0]['explanation'])
        self.assertEqual(rank_assets(door, library), ranked)
        self.assertNotIn('music', {c['category'] for c in result['cues']})
        other = production()
        other['scenes'][0]['events'] = [dict(kind='door_open', start=1, duration=1)]
        other['scenes'][0]['description'] = 'Birds'
        weak_cache = self.root / 'weak'
        self.cache = weak_cache
        self.save(title='Unrelated birds')
        weak = next(c for c in plan_audio(other, load_cache(weak_cache))['cues'] if c['category'] == 'doors')
        self.assertEqual(weak['status'], 'weak')
        self.assertIn('weak', weak['reason'])

    def test_cache_reuse_receipt_hash_probe_and_missing_files(self):
        from audio_director import load_cache, plan_audio
        saved = self.save()
        with patch.object(free.Commons, 'get', side_effect=AssertionError('network forbidden')):
            first = plan_audio(production(), load_cache(self.cache))
            self.assertEqual(first, plan_audio(production(), load_cache(self.cache)))
        audio = Path(saved['path'])
        audio.write_bytes(b'broken')
        with self.assertRaises(ValueError):
            load_cache(self.cache)
        audio.write_bytes(self.data)
        receipt = Path(str(audio) + '.json')
        original = receipt.read_bytes()
        receipt.write_text('{}')
        with self.assertRaises(ValueError):
            load_cache(self.cache)
        receipt.write_bytes(original)
        self.data = b'RIFFxxxxWAVEgarbage'
        self.save(number=44)
        with self.assertRaisesRegex(ValueError, 'probe'):
            load_cache(self.cache)

    def test_uncertain_noncommercial_license_rejected_without_fetch(self):
        from audio_director import acquire_assets, load_cache
        for license_name in ['CC BY-NC', 'unknown']:
            page = self.page()
            page['imageinfo'][0]['extmetadata']['LicenseShortName']['value'] = license_name
            item = free.normalize(page, 'doors')
            with patch.dict('os.environ', {'BLENDERAI_COMMONS_CONTACT': 'operator.invalid'}), \
                    patch.object(free.Commons, 'discover', return_value=[item]), \
                    patch.object(free.Commons, 'get') as fetch:
                report = acquire_assets(production(), self.cache, max_searches=1)
            self.assertEqual(report['downloads'], 0)
            self.assertEqual(report['status'], 'missing')
            fetch.assert_not_called()
            self.assertEqual(load_cache(self.cache).assets(), [])

    def test_optional_acquisition_budget_fresh_details_and_cache_first(self):
        from audio_director import acquire_assets
        # Reduce this production to exactly one door cue.
        item = production()
        item['scenes'][0].update(description='safe', environment='', tone='', actions=[],
                                  events=[dict(kind='safe_open', start=0, duration=1)], transition='none')
        with patch.dict('os.environ', {'BLENDERAI_COMMONS_CONTACT': 'operator.invalid'}), \
                patch.object(free.Commons, 'discover', return_value=[free.normalize(self.page(), 'doors')]) as discover, \
                patch.object(free.Commons, 'details', return_value=[self.page()]) as details, \
                patch.object(free.Commons, 'get', return_value=self.data) as fetch:
            report = acquire_assets(item, self.cache, max_searches=1, max_downloads=1,
                                    max_bytes=len(self.data))
            self.assertEqual((report['searches'], report['downloads'], report['status']), (1, 1, 'complete'))
            self.assertEqual((discover.call_count, details.call_count, fetch.call_count), (1, 1, 1))
            again = acquire_assets(item, self.cache, max_searches=1, max_downloads=1)
            self.assertEqual((again['searches'], again['downloads']), (0, 0))
            self.assertEqual((discover.call_count, details.call_count, fetch.call_count), (1, 1, 1))
        self.cache = self.root / 'budget'
        with patch.dict('os.environ', {'BLENDERAI_COMMONS_CONTACT': 'operator.invalid'}), \
                patch.object(free.Commons, 'discover', return_value=[free.normalize(self.page(), 'doors')]), \
                patch.object(free.Commons, 'details', return_value=[self.page()]), \
                patch.object(free.Commons, 'get') as fetch:
            report = acquire_assets(item, self.cache, max_searches=1, max_bytes=1)
            self.assertEqual(report['downloads'], 0)
            fetch.assert_not_called()
        for kwargs in [dict(max_searches=5), dict(max_downloads=3), dict(max_bytes=True)]:
            with self.assertRaises(ValueError):
                acquire_assets(item, self.cache, **kwargs)

    def test_offline_default_and_no_contact_in_results_or_provider_errors(self):
        from audio_director import acquire_assets, plan_audio
        marker = 'PRIVATE_CONTACT_SENTINEL'
        with patch.dict('os.environ', {'BLENDERAI_COMMONS_CONTACT': marker}), \
                patch.object(free, 'Commons', side_effect=AssertionError('no implicit network')):
            self.assertNotIn(marker, json.dumps(plan_audio(production())))
        with patch.dict('os.environ', {'BLENDERAI_COMMONS_CONTACT': marker}), \
                patch.object(free.Commons, 'discover', side_effect=OSError(marker)) as discover:
            report = acquire_assets(production(), self.cache, max_searches=1)
            self.assertEqual(discover.call_count, 1)
            self.assertNotIn(marker, json.dumps(report))
            self.assertEqual(report['errors'], ['acquisition unavailable; no retry'])

    def test_canonical_source_ids_and_unspecified_contacts_are_not_measured(self):
        from audio_director import plan_audio
        item = production()
        item['scenes'][0]['actions'][0].update(id='walk-1')
        del item['scenes'][0]['actions'][0]['contacts']
        item['scenes'][0]['events'][0]['id'] = 'safe-1'
        result = plan_audio(item)
        walk = next(c for c in result['cues'] if c['category'] == 'footsteps')
        self.assertEqual(walk['source_event_id'], 'walk-1')
        self.assertEqual(walk['timing'], 'semantic')
        self.assertIn('contacts unspecified', walk['reason'])
        self.assertEqual(sum(c['category'] == 'footsteps' for c in result['cues']), 1)
        self.assertEqual(next(c['source_event_id'] for c in result['cues'] if c['category'] == 'doors'), 'safe-1')

    def test_ambience_ranking_duration_mood_and_quality(self):
        from audio_director import load_cache, plan_audio
        self.save('ambience', ['warehouse', 'mysterious', 'clean'], title='Warehouse ambience')
        result = plan_audio(production(), load_cache(self.cache))
        cue = next(c for c in result['cues'] if c['category'] == 'ambience')
        self.assertEqual(cue['status'], 'selected')
        self.assertTrue(cue['loop'])
        self.assertEqual(cue['duration'], 8)
        self.assertIn('declared', cue['reason'])

    def test_legacy_music_cache_is_not_loaded_or_acquired(self):
        from audio_director import acquire_assets, load_cache, rank_assets
        folder = self.cache / 'music'
        folder.mkdir(parents=True)
        receipt = folder / 'legacy.wav.json'
        receipt.write_text('{obsolete receipt}')
        before = receipt.read_bytes()
        with patch.object(free, 'read_receipt', side_effect=AssertionError('music must not load')), \
                patch.object(free, 'Commons', side_effect=AssertionError('no network')):
            library = load_cache(self.cache)
            self.assertEqual(library.assets(), [])
            with self.assertRaisesRegex(ValueError, 'supported category'):
                rank_assets(dict(category='music', duration=1), library)
            report = acquire_assets({'version': 1, 'scenes': [dict(
                id='quiet', start=0, duration=1, description='mysterious discovery',
                tone='tense')]}, self.cache)
        self.assertEqual((report['status'], report['searches'], report['downloads'],
                          report['bytes'], report['errors']), ('complete', 0, 0, 0, []))
        self.assertEqual(report['plan']['cues'], [])
        self.assertEqual(report['plan']['warnings'], [])
        self.assertEqual(receipt.read_bytes(), before)

    def test_discovery_is_a_timed_nonmusical_effect(self):
        from audio_director import plan_audio
        item = production()
        item['scenes'][0]['events'] = [dict(kind='discovery', start=2, duration=1)]
        result = plan_audio(item)
        effect = next(c for c in result['cues'] if c['source_event_id'] is None
                      and c['reason'].startswith('discovery;'))
        self.assertEqual((effect['category'], effect['start'], effect['duration'], effect['loop']),
                         ('suspense_effects', 5, 1, False))
        self.assertNotIn('music', {c['category'] for c in result['cues']})


if __name__ == '__main__':
    unittest.main()
