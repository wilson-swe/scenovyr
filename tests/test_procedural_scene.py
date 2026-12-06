"""Signal Bench contract tests; set BLENDER_BIN to exercise build and one still."""
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


ADAPTER = Path(__file__).resolve().parents[1] / 'production_engine' / 'procedural_adapter.py'
BLENDER = os.environ.get('BLENDER_BIN')
USAGE = 'usage: procedural_adapter.py [-h] {build,preview,render} RUN\n'


def invoke(directory, *arguments, blender=None):
    command = ([blender, '--background', '--factory-startup', '--disable-autoexec',
                '--python-exit-code', '1', '--python', str(ADAPTER)] if blender
               else [sys.executable, '-B', str(ADAPTER)])
    return subprocess.run([*command, '--', *map(str, arguments)], cwd=directory,
                          capture_output=True, text=True, timeout=90, check=False)


class SignalBenchCliTest(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory(prefix='signal-bench-test-')
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.run_path = self.root / 'run'

    def assert_refused(self, command, path, message):
        process = invoke(self.root, command, path)
        self.assertEqual((process.returncode, process.stdout, process.stderr),
                         (1, '', f'procedural_adapter.py: {message}\n'))

    def test_explicit_run_required_and_help_lists_outputs(self):
        result = invoke(self.root, 'build')
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (2, '', USAGE + 'procedural_adapter.py: error: the following arguments are required: RUN\n'))
        self.assert_refused('build', '', 'RUN must not be empty')
        help_result = invoke(self.root, '--help')
        self.assertEqual((help_result.returncode, help_result.stderr), (0, ''))
        for text in (USAGE, 'scene.blend', 'composition.json', 'preview.png', 'frames/000001.png'):
            self.assertIn(text, help_result.stdout)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_build_refuses_if_either_output_exists(self):
        self.run_path.mkdir()
        for name in ('scene.blend', 'composition.json'):
            with self.subTest(name=name), TemporaryDirectory(dir=self.root) as directory:
                output = Path(directory) / name
                output.write_bytes(b'keep')
                self.assert_refused('build', directory, f'output already exists: {name}')
                self.assertEqual({p.name for p in Path(directory).iterdir()}, {name})
                self.assertEqual(output.read_bytes(), b'keep')
        self.assertEqual(list(self.run_path.iterdir()), [])

    def test_preview_and_render_refuse_existing_outputs(self):
        self.run_path.mkdir()
        (self.run_path / 'scene.blend').write_bytes(b'saved')
        (self.run_path / 'preview.png').write_bytes(b'preview')
        frames = self.run_path / 'frames'
        frames.mkdir()
        (frames / '000024.png').write_bytes(b'last frame')
        self.assert_refused('preview', self.run_path, 'output already exists: preview.png')
        self.assert_refused('render', self.run_path, 'frames directory must be empty')
        self.assertEqual({p.name for p in self.run_path.iterdir()}, {'scene.blend', 'preview.png', 'frames'})
        self.assertEqual({p.name: p.read_bytes() for p in self.run_path.glob('*.png')}, {'preview.png': b'preview'})
        self.assertEqual((self.run_path / 'scene.blend').read_bytes(), b'saved')
        self.assertEqual({p.name: p.read_bytes() for p in frames.iterdir()}, {'000024.png': b'last frame'})

    def test_render_operations_require_a_saved_scene_and_do_not_make_one(self):
        self.run_path.mkdir()
        for command in ('preview', 'render'):
            with self.subTest(command=command):
                self.assert_refused(command, self.run_path, 'scene.blend must be a regular file in RUN')
                self.assertEqual(list(self.run_path.iterdir()), [])

    def test_run_and_artifact_symlinks_refused_without_touching_their_targets(self):
        outside = self.root / 'other'
        outside.mkdir()
        self.run_path.symlink_to(outside, target_is_directory=True)
        self.assert_refused('build', self.run_path, 'RUN must not traverse symlinks')
        self.assert_refused('build', self.run_path / 'child', 'RUN must not traverse symlinks')
        artifact_run = self.root / 'real-run'
        artifact_run.mkdir()
        (artifact_run / 'scene.blend').symlink_to(outside / 'uncreated.blend')
        self.assert_refused('build', artifact_run, 'output already exists: scene.blend')
        self.assert_refused('preview', artifact_run, 'scene.blend must be a regular file in RUN')
        frames_run = self.root / 'frames-run'
        frames_run.mkdir()
        (frames_run / 'scene.blend').write_bytes(b'saved')
        (frames_run / 'frames').symlink_to(outside, target_is_directory=True)
        self.assert_refused('render', frames_run, 'frames must be a directory in RUN')
        self.assertEqual(list(outside.iterdir()), [])
        self.assertEqual({p.name for p in artifact_run.iterdir()}, {'scene.blend'})
        self.assertEqual({p.name for p in frames_run.iterdir()}, {'scene.blend', 'frames'})
        self.assertEqual((frames_run / 'scene.blend').read_bytes(), b'saved')

    @unittest.skipUnless(BLENDER, 'set BLENDER_BIN for the bounded Blender smoke test')
    def test_blender_build_is_deterministic_and_preview_is_one_still(self):
        self.run_path.mkdir()
        second = self.root / 'second'
        for run in (self.run_path, second):
            result = invoke(self.root, 'build', run, blender=BLENDER)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual({p.name for p in run.iterdir()}, {'scene.blend', 'composition.json'})
        original_blend = (self.run_path / 'scene.blend').read_bytes()
        self.assertTrue(original_blend.startswith(b'BLENDER'))
        composition = (self.run_path / 'composition.json').read_bytes()
        self.assertEqual(composition, (second / 'composition.json').read_bytes())
        report = json.loads(composition)
        self.assertEqual(report['scene'], 'Signal Bench')
        self.assertIn(report['engine'], ('BLENDER_EEVEE', 'BLENDER_EEVEE_NEXT'))
        self.assertEqual({key: report[key] for key in ('resolution', 'fps', 'frames', 'duration', 'threads', 'format')},
                         {'resolution': [360, 202], 'fps': 12, 'frames': 24, 'duration': 2.0,
                          'threads': 2, 'format': 'PNG'})
        self.assertEqual(report['external_inputs'], [])
        self.assertEqual(report['preview_frame'], 16)
        self.assertEqual(report['frame_files'], [f'frames/{i:06d}.png' for i in range(1, 25)])
        samples = report['beat_samples']
        self.assertEqual([(s['beat'], s['frame']) for s in samples],
                         [('Standby', 1), ('Sweep', 8), ('Lock', 16), ('Hold', 24)])
        self.assertEqual(len({tuple(s['camera_location']) for s in samples}), 4)
        self.assertEqual(len({s['dial_degrees'] for s in samples}), 3)
        self.assertLess(samples[0]['signal_strength'], samples[1]['signal_strength'])
        self.assertLess(samples[1]['signal_strength'], samples[2]['signal_strength'])
        self.assertLess(samples[3]['signal_strength'], samples[2]['signal_strength'])
        for low_x, low_y, high_x, high_y in report['hero_bounds_xy']:
            self.assertTrue(.02 < low_x < high_x < .98 and .02 < low_y < high_y < .98)
        self.assertEqual(len(report['hero_bounds_xy']), 24)

        result = invoke(self.root, 'preview', self.run_path, blender=BLENDER)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual({p.name for p in self.run_path.iterdir()}, {'scene.blend', 'composition.json', 'preview.png'})
        self.assertEqual((self.run_path / 'scene.blend').read_bytes(), original_blend)
        self.assertEqual((self.run_path / 'composition.json').read_bytes(), composition)
        preview = (self.run_path / 'preview.png').read_bytes()
        self.assertEqual(preview[:16], b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR')
        self.assertEqual(struct.unpack('>II', preview[16:24]), (360, 202))
