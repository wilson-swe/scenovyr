import array
import math
import subprocess
import tempfile
import unittest
import wave
from pathlib import Path

from cinematic_audio.mixer import mix


def tone(path, seconds=3, frequency=440, amplitude=0.3):
    samples = array.array('h', (int(amplitude * 32767 * math.sin(2 * math.pi * frequency * i / 48000))
                               for i in range(round(seconds * 48000))))
    with wave.open(str(path), 'wb') as stream:
        stream.setparams((1, 2, 48000, 0, 'NONE', 'not compressed'))
        stream.writeframes(samples.tobytes())


def rms(path, start, duration, frequency=None):
    command = ['ffmpeg', '-v', 'error', '-threads', '2', '-i', str(path), '-ss', str(start), '-t', str(duration)]
    if frequency:
        command += ['-af', f'bandpass=f={frequency}:width_type=h:w=50']
    data = subprocess.run(command + ['-f', 'f32le', '-ac', '1', '-ar', '48000', '-'],
                          check=True, capture_output=True).stdout
    values = array.array('f')
    values.frombytes(data)
    return math.sqrt(sum(v * v for v in values) / len(values))


class MixerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='audio-test-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.source = self.root / 'tone.wav'
        tone(self.source)

    def timeline(self, **clip):
        return {'duration': 3, 'format': 'shorts', 'clips': [dict(
            path=str(self.source), asset_id='test', layer='ambience', start=0, duration=3, **clip)]}

    def test_encoded_validation_clipping_and_exclusive_output(self):
        output = self.root / 'mix.m4a'
        timeline = self.timeline(gain_db=12)
        timeline['clips'] *= 3
        report = mix(timeline, output)
        self.assertEqual((report['sample_rate'], report['channels'], report['codec']), (48000, 2, 'aac'))
        self.assertEqual(report['channel_layout'], 'stereo')
        self.assertAlmostEqual(report['duration'], 3, delta=0.06)
        self.assertLessEqual(report['true_peak_dbfs'], -1.8)
        self.assertAlmostEqual(report['integrated_lufs'], -16, delta=1)
        self.assertTrue(report['full_decode'])
        before = output.read_bytes()
        with self.assertRaises(FileExistsError):
            mix(timeline, output)
        self.assertEqual(output.read_bytes(), before)

    def test_ducking_during_voice_and_smooth_fades(self):
        voice = self.root / 'voice.wav'
        tone(voice, 1, 1800, 0.12)
        timeline = self.timeline(fade_in=0.5, fade_out=0.5)
        timeline['clips'].append(dict(path=str(voice), layer='narration', start=1, duration=1))
        timeline['narration_intervals'] = [[1, 2]]
        output = self.root / 'duck.m4a'
        mix(timeline, output)
        self.assertLess(rms(output, 1.3, 0.3, 440), rms(output, 0.65, 0.25, 440) * 0.45)
        self.assertLess(rms(output, 0, 0.1), rms(output, 0.65, 0.25) * 0.4)
        self.assertLess(rms(output, 2.9, 0.1), rms(output, 2.4, 0.1) * 0.4)
        unfaded = self.root / 'unfaded.m4a'
        mix(self.timeline(), unfaded)
        self.assertLess(rms(output, 0, 0.1), rms(unfaded, 0, 0.1) * 0.5)

    def test_offset_ambience_ducks_on_global_timeline(self):
        timeline = self.timeline()
        timeline['duration'] = 4
        timeline['clips'][0]['start'] = 1
        timeline['narration_intervals'] = [[2, 3]]
        output = self.root / 'offset.m4a'
        mix(timeline, output)
        self.assertLess(rms(output, 2.3, 0.3), rms(output, 1.5, 0.3) * 0.45)
        self.assertLess(rms(output, 2.3, 0.3), rms(output, 3.5, 0.3) * 0.45)

    def test_loop_crossfade_and_landscape(self):
        tone(self.source, 1)
        timeline = self.timeline(loop=True, fade_in=0.1, fade_out=0.1)
        timeline['format'] = 'landscape'
        timeline['clips'][0]['duration'] = 2
        timeline['clips'][0]['fade_out'] = 1
        timeline['clips'].append(dict(path=str(self.source), layer='ambience', start=1, duration=2,
                                      loop=True, fade_in=1))
        output = self.root / 'loop.m4a'
        mix(timeline, output)
        for start in (0.5, 1.4, 2.5):
            self.assertGreater(rms(output, start, 0.1), 0.01)

    def test_rejected_inputs_leave_no_output_and_sources_unchanged(self):
        before = self.source.read_bytes()
        invalid = [dict(start=-1), dict(duration=float('nan')), dict(fade_in=4),
                   dict(start=2), dict(layer='unknown'), dict(layer='music'), dict(gain_db=float('inf')),
                   dict(duration=4), dict(loop=True, layer='narration'),
                   dict(duration=True), dict(gain_db='2'), dict(loop='yes')]
        for change in invalid:
            timeline = self.timeline()
            timeline['clips'][0].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                mix(timeline, self.root / 'bad.m4a')
            self.assertFalse((self.root / 'bad.m4a').exists())
        timeline = self.timeline()
        timeline['clips'][0].update(layer='narration', duration=1)
        with self.assertRaises(ValueError):
            mix(timeline, self.root / 'bad.m4a')
        tone(self.source, amplitude=0)
        with self.assertRaises(ValueError):
            mix(self.timeline(), self.root / 'silent.m4a')
        self.assertFalse((self.root / 'silent.m4a').exists())
        self.source.write_bytes(before)

    def test_effects_preserve_gain_and_do_not_duck(self):
        timeline = self.timeline()
        timeline['clips'][0]['layer'] = 'effects'
        timeline['narration_intervals'] = [[1, 2]]
        output = self.root / 'effects.m4a'
        report = mix(timeline, output, layer_gains={'effects': -3})
        self.assertEqual(report['narration_intervals'], [[1.0, 2.0]])
        self.assertAlmostEqual(rms(output, 1.3, .3) / rms(output, .6, .3), 1, delta=.05)
        self.assertTrue(report['full_decode'])

    def test_existing_foley_and_transition_layers_remain_mixable(self):
        timeline = self.timeline()
        timeline['clips'][0]['layer'] = 'foley'
        timeline['clips'].append(dict(path=str(self.source), layer='transition',
                                      start=0, duration=3, gain_db=-6))
        timeline['narration_intervals'] = [[1, 2]]
        output = self.root / 'foley-transition.m4a'
        report = mix(timeline, output, layer_gains={'foley': -3, 'transition': -3})
        self.assertTrue(report['full_decode'])
        self.assertEqual((report['codec'], report['sample_rate'], report['channels']), ('aac', 48000, 2))
        self.assertAlmostEqual(rms(output, 1.3, .3) / rms(output, .6, .3), 1, delta=.05)

    def test_removed_music_gain_rejected_without_output(self):
        before = self.source.read_bytes()
        with self.assertRaisesRegex(ValueError, '^Unknown layer gain$'):
            mix(self.timeline(), self.root / 'bad.m4a', layer_gains={'music': -3})
        self.assertFalse((self.root / 'bad.m4a').exists())
        self.assertEqual(self.source.read_bytes(), before)

    def test_transient_preserves_dynamics_and_reports_lower_target(self):
        samples = array.array('h', [0] * 144000)
        for index in range(240):
            samples[4800 + index] = int(26000 * math.sin(2 * math.pi * 440 * index / 48000))
        with wave.open(str(self.source), 'wb') as stream:
            stream.setparams((1, 2, 48000, 0, 'NONE', 'not compressed'))
            stream.writeframes(samples.tobytes())
        report = mix(self.timeline(), self.root / 'transient.m4a')
        self.assertLess(report['effective_target_lufs'], -16)
        self.assertFalse(report['dynamic_normalization'])
        self.assertTrue(any('dynamics preserved' in item for item in report['warnings']))
        self.assertLessEqual(report['true_peak_dbfs'], -1.8)

    def test_relative_paths_gains_and_derived_voice_intervals(self):
        timeline = self.timeline()
        timeline['clips'][0]['path'] = 'tone.wav'
        timeline['clips'][0]['layer'] = 'narration'
        report = mix(timeline, self.root / 'relative.m4a', base_dir=self.root,
                     layer_gains={'narration': -3})
        self.assertEqual(report['narration_intervals'], [[0.0, 3.0]])
        self.assertEqual(report['attributions'], [])
