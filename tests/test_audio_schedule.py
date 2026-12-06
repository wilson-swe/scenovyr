from pathlib import Path
import tempfile
import unittest

from cinematic_audio.library import AssetLibrary, UsePolicy
from cinematic_audio.schedule import build_timeline
from test_audio_library import asset


class ScheduleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='audio-test-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.records = [asset(self.root, name, category, tags) for name, category, tags in [
            ('step', 'footsteps', ['walking']), ('handle', 'doors', ['handle']),
            ('hinge', 'doors', ['hinge']), ('lock', 'metallic_impacts', ['unlock']),
            ('riser', 'suspense_effects', ['reveal']), ('wind', 'environmental', ['wind'])]]
        self.lib = AssetLibrary(self.records, base_dir=self.root)

    def timeline(self, **kwargs):
        return build_timeline(self.lib, duration=10, **kwargs)

    def test_structured_examples_and_exact_contract(self):
        result = self.timeline(events=[
            dict(type='walking', start=0, end=2, cadence=0.5),
            dict(type='door', start=2), dict(type='safe_unlock', start=3),
            dict(type='reveal', start=4), dict(type='outdoor', start=5, end=10, environment='wind')])
        self.assertEqual(set(result), {'duration', 'format', 'clips', 'narration_intervals', 'attributions', 'warnings'})
        self.assertEqual([(c['asset_id'], c['start']) for c in result['clips']],
                         [('step', 0), ('step', .5), ('step', 1), ('step', 1.5),
                          ('handle', 2), ('hinge', 2), ('lock', 3), ('riser', 4), ('wind', 5)])
        self.assertTrue(result['clips'][-1]['loop'])
        self.assertEqual(result['clips'][-1]['duration'], 5)
        self.assertEqual(result['clips'][-1]['layer'], 'ambience')
        self.assertTrue(all(c['layer'] == 'foley' for c in result['clips'][:7]))
        self.assertEqual(result['clips'][7]['layer'], 'transition')
        self.assertEqual(set(result['clips'][0]), {'asset_id', 'path', 'layer', 'start', 'duration', 'gain_db', 'fade_in', 'fade_out', 'loop'})
        self.assertTrue(all(Path(c['path']).is_absolute() for c in result['clips']))
        self.assertEqual(result['warnings'], [])

    def test_explicit_contacts_and_overlap_crossfade(self):
        result = self.timeline(events=[dict(type='walking', start=1, end=3, contacts=[1, 2.2]),
                                      dict(type='reveal', start=2, fade_in=.5, fade_out=.5)])
        self.assertEqual([c['start'] for c in result['clips']], [1, 2, 2.2])
        self.assertEqual(result['clips'][1]['fade_out'], .5)

    def test_narration_timing_and_no_automatic_background(self):
        narration = [dict(path=str(self.root / 'step.wav'), start=1, duration=2)]
        result = build_timeline(self.lib, duration=10, format='landscape', narration=narration)
        self.assertEqual(result['clips'], [dict(asset_id='narration-0', path=str(self.root / 'step.wav'),
            layer='narration', start=1, duration=2, loop=False, gain_db=0, fade_in=0, fade_out=0)])
        self.assertEqual(result['warnings'], [])
        self.assertEqual(result['narration_intervals'], [[1, 3]])
        self.assertEqual(result['format'], 'landscape')

    def test_removed_music_arguments_are_not_accepted(self):
        before = self.lib.search()
        for options in [dict(music=True), dict(music=False), dict(music_options={}), dict(mood='mystery')]:
            with self.subTest(options=options), self.assertRaises(TypeError):
                build_timeline(self.lib, duration=10, **options)
            self.assertEqual(self.lib.search(), before)
        self.assertEqual(build_timeline(self.lib, duration=10)['clips'], [])
        self.assertEqual(build_timeline(self.lib, duration=10)['warnings'], [])

    def test_missing_and_restricted_assets_are_explicit(self):
        lib = AssetLibrary([], base_dir=self.root)
        result = build_timeline(lib, duration=3, events=[dict(type='door', start=0)])
        self.assertEqual(result['clips'], [])
        self.assertEqual(result['warnings'], ['No usable asset: doors [handle]', 'No usable asset: doors [hinge]'])
        restricted = asset(self.root, 'restricted', 'suspense_effects', ['reveal'], license='custom', attribution='Author', restrictions=['approval'])
        lib = AssetLibrary([restricted], base_dir=self.root)
        self.assertEqual(build_timeline(lib, duration=3, events=[dict(type='reveal', start=0)])['clips'], [])
        result = build_timeline(lib, duration=3, events=[dict(type='reveal', start=0)],
                                policy=UsePolicy(approved_licenses=('custom',), approved_restrictions=('approval',)))
        self.assertEqual(result['attributions'], ['Author'])

    def test_all_outdoor_variants(self):
        for environment in ['wind', 'birds', 'city']:
            with self.subTest(environment=environment):
                lib = AssetLibrary([asset(self.root, environment, 'environmental', [environment])], base_dir=self.root)
                result = build_timeline(lib, duration=2,
                                        events=[dict(type='outdoor', start=0, end=2, environment=environment)])
                self.assertEqual(result['clips'][0]['asset_id'], environment)
                self.assertEqual(result['warnings'], [])
                self.assertEqual(result, build_timeline(lib, duration=2,
                    events=[dict(type='outdoor', start=0, end=2, environment=environment)]))

    def test_missing_file_warning_and_no_mutation_on_rejection(self):
        lib = AssetLibrary([asset(self.root, 'missing', 'doors', ['handle'], path='absent.wav')], base_dir=self.root)
        result = build_timeline(lib, duration=2, events=[dict(type='door', start=0)])
        self.assertEqual(result['clips'], [])
        self.assertEqual(result['warnings'], ['No usable asset: doors [handle]', 'No usable asset: doors [hinge]'])
        before = self.lib.search()
        with self.assertRaises(ValueError):
            self.timeline(events=[dict(type='door', start=0), dict(type='door', start=10)])
        self.assertEqual(self.lib.search(), before)
        self.assertEqual(self.timeline(events=[dict(type='door', start=0)])['warnings'], [])

    def test_invalid_times_bounds_and_inputs_raise(self):
        for value in [-1, float('nan'), float('inf'), True, '3']:
            with self.subTest(duration=value), self.assertRaises(ValueError):
                build_timeline(self.lib, duration=value)
        for event in [dict(type='walking', start=0, end=2),
                      dict(type='walking', start=0, end=2, cadence=0),
                      dict(type='walking', start=0, end=2, contacts=[3]),
                      dict(type='walking', start=0, end=2, contacts=[1, 1]),
                      dict(type='door', start=9.5), dict(type='door', start=-1),
                      dict(type='reveal', start=0, fade_in=2),
                      dict(type='reveal', start=0, gain_db=float('nan')),
                      dict(type='outdoor', start=5, end=11), dict(type='unknown', start=0)]:
            with self.subTest(event=event), self.assertRaises(ValueError):
                self.timeline(events=[event])
        for value in [-1, float('nan'), float('inf'), True, '3']:
            for field in ['start', 'duration', 'fade_in', 'fade_out']:
                item = dict(path=str(self.root / 'step.wav'), start=0, duration=1)
                item[field] = value
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    self.timeline(narration=[item])
        with self.assertRaises(ValueError):
            self.timeline(format='square')
        with self.assertRaises(ValueError):
            self.timeline(narration=[dict(path=str(self.root / 'step.wav'), start=9, duration=2)])
        with self.assertRaises(ValueError):
            self.timeline(narration=[dict(path=str(self.root / 'absent.wav'), start=0, duration=1)])


if __name__ == '__main__':
    unittest.main()
