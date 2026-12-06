"""Public CLI contracts; fake asset bytes are technical fixtures, never rendered."""
import contextlib
import copy
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import wave
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def request(root):
    for name in ('assets/industrial-vault-v1/library.blend',
                 'assets/characters/mixamo-mannequin-v1/library.blend',
                 'assets/animations/mixamo-animation-catalog-v1/library.blend',
                 'projects/phase6-walking-quality/demo-v2/reusable.blend'):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'TECHNICAL TEST ONLY')
    for name, value in (
        ('assets/industrial-vault-v1/manifest.json', {'assets': [{'collection': 'IV_Safe'}]}),
        ('assets/characters/mixamo-mannequin-v1/manifest.json', {}),
        ('assets/animations/mixamo-animation-catalog-v1/catalog.json', {'clips': []}),
        ('library.json', {'assets': []})):
        (root / name).write_text(json.dumps(value))
    with wave.open(str(root / 'voice.wav'), 'wb') as wav:
        wav.setparams((1, 2, 8000, 0, 'NONE', 'not compressed'))
        wav.writeframes(b'\x10\x00' * 8000)
    return {'version': 1, 'asset_root': str(root), 'profile': 'shorts_preview',
            'duration': 5, 'fps': 30, 'engine': 'BLENDER_EEVEE_NEXT',
            'environment': {'assets': [{'id': 'IV_Safe', 'location': [0, 3, 0]}]},
            'character': {'id': 'CH_MixamoMannequin', 'animation': 'walking',
                          'start': [-2, 0, 0], 'destination': [2, 0, 0], 'idle_tail': 0},
            'camera': {'preset': 'full_body', 'lens_mm': 50},
            'overlays': {'version': 1, 'events': [
                {'kind': 'title', 'text': 'La bóveda', 'start': 0, 'end': 2,
                 'style': {'animation': 'slide'}},
                {'kind': 'subtitle', 'text': 'Camina con decisión.', 'start': 1, 'end': 4}]},
            'audio': {'manifest': str(root / 'library.json'), 'narration': str(root / 'voice.wav'),
                      'events': [], 'allow_technical_placeholders': False}}


class CLIContracts(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='t2-test-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        # Preserve the production cwd guard while keeping fixture writes outside
        # the worktree. Subprocess validation still uses the real repository cwd.
        cwd = patch('production_engine.pipeline.Path.cwd', return_value=self.root)
        cwd.start()
        self.addCleanup(cwd.stop)
        self.config = request(self.root)
        self.path = self.root / 'request.json'
        self.run_dir = self.root / 'run'

    def cli(self, command, config=None, extra=()):
        self.path.write_text(json.dumps(self.config if config is None else config))
        return subprocess.run([sys.executable, '-B', '-m', 'production_engine', command,
                               '--config', str(self.path), *extra], cwd=ROOT,
                              capture_output=True, text=True)

    def test_profiles_validate_without_outputs(self):
        for profile in ('shorts', 'shorts_preview', 'landscape', 'landscape_preview'):
            with self.subTest(profile=profile):
                self.config['profile'] = profile
                result = self.cli('validate')
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stderr, '')
                self.assertEqual(json.loads(result.stdout)['status'], 'valid')
                self.assertFalse(self.run_dir.exists())

    def test_rejections_have_exact_error_and_no_output(self):
        cases = [('version', True, 'request requires version 1'),
                 ('profile', 'square', 'unknown output profile'),
                 ('duration', 0, 'duration must be within (0, 60]'),
                 ('fps', 24, 'movement requires fps 30'),
                 ('engine', 'CYCLES', 'engine must be BLENDER_EEVEE_NEXT'),
                 ('extra', 1, 'request has missing or unknown fields')]
        for field, value, error in cases:
            config = copy.deepcopy(self.config)
            config[field] = value
            with self.subTest(field=field):
                result = self.cli('build', config, ('--run', str(self.run_dir)))
                self.assertEqual((result.returncode, result.stdout, result.stderr),
                                 (2, '', 'error: ' + error + '\n'))
                self.assertFalse(self.run_dir.exists())

    def test_missing_asset_and_unsupported_motion_leave_no_output(self):
        self.config['character']['destination'][2] = 1
        result = self.cli('build', extra=('--run', str(self.run_dir)))
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (2, '', 'error: vertical locomotion is unsupported\n'))
        self.assertFalse(self.run_dir.exists())

    def test_nested_rejections_preserve_sources_and_run_absence(self):
        cases = []
        bad = copy.deepcopy(self.config)
        bad['overlays']['events'][0]['end'] = 6
        cases.append((bad, 'overlay exceeds duration'))
        bad = copy.deepcopy(self.config)
        bad['audio']['events'] = [{'type': 'unknown', 'start': 1}]
        cases.append((bad, 'unknown event type: unknown'))
        bad = copy.deepcopy(self.config)
        bad['audio']['narration'] = 'missing.wav'
        cases.append((bad, 'input unavailable: ' + str(self.root / 'missing.wav')))
        bad = copy.deepcopy(self.config)
        bad['character']['animation'] = 'idle'
        cases.append((bad, 'idle requires identical start and destination'))
        bad = copy.deepcopy(self.config)
        bad['duration'] = True
        cases.append((bad, 'duration must be within (0, 60]'))
        voice = (self.root / 'voice.wav').read_bytes()
        for bad, message in cases:
            with self.subTest(message=message):
                result = self.cli('build', bad, ('--run', str(self.run_dir)))
                self.assertEqual((result.returncode, result.stdout, result.stderr),
                                 (2, '', 'error: ' + message + '\n'))
                self.assertFalse(self.run_dir.exists())
                self.assertEqual((self.root / 'voice.wav').read_bytes(), voice)

    def test_removed_audio_inputs_rejected_without_mutation(self):
        for field, value in (('music', False), ('music', True), ('music_options', {}),
                             ('mood', 'tense')):
            with self.subTest(field=field, value=value):
                bad = copy.deepcopy(self.config)
                bad['audio'][field] = value
                before = {p: p.read_bytes() for p in self.root.rglob('*')
                          if p.is_file() and p != self.path}
                result = self.cli('build', bad, ('--run', str(self.run_dir)))
                self.assertEqual((result.returncode, result.stdout, result.stderr),
                                 (2, '', 'error: audio has missing or unknown fields\n'))
                self.assertFalse(self.run_dir.exists())
                self.assertEqual(before, {p: p.read_bytes() for p in self.root.rglob('*')
                                          if p.is_file() and p != self.path})

    def test_narration_only_has_no_missing_music_qa_warning(self):
        result = self.cli('validate')
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        report = json.loads(result.stdout)
        self.assertEqual((report['status'], report['audio_clips']), ('valid', 1))
        self.assertFalse(any('music' in line.casefold() for line in report['limitations']))
        self.assertFalse(self.run_dir.exists())

    def test_station_composition_rejected_for_existing_generic_route_without_writes(self):
        self.config['composition'] = 'accepted_station'
        before = {p: p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        result = self.cli('build', extra=('--run', str(self.run_dir)))
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (2, '', 'error: composition requires station_story and accepted_station\n'))
        self.assertFalse(self.run_dir.exists())
        self.assertEqual(before, {p: p.read_bytes() for p in self.root.rglob('*')
                                  if p.is_file() and p != self.path})

    def test_placeholder_requires_opt_in_and_provenance(self):
        self.config['audio']['technical_placeholder'] = True
        result = self.cli('validate')
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (2, '', 'error: technical placeholders require opt-in and provenance\n'))

    def test_pre_preview_production_rejected_without_mutation(self):
        from production_engine.__main__ import main
        self.path.write_text(json.dumps(self.config))
        self.run_dir.mkdir()
        before = list(self.run_dir.iterdir())
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(['produce', '--run', str(self.run_dir)])
        self.assertEqual((code, out.getvalue(), err.getvalue()),
                         (2, '', 'error: preview approval required before production\n'))
        self.assertEqual(list(self.run_dir.iterdir()), before)

    def test_generation_unavailable_is_explicit_and_has_no_outputs(self):
        from production_engine.__main__ import main
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(['generate-narration', '--asset-root', str(self.root),
                         '--text', str(self.path), '--settings', str(self.path),
                         '--run', str(self.run_dir), '--python', sys.executable])
        self.assertEqual((code, out.getvalue(), err.getvalue()),
                         (2, '', 'error: narration generator unavailable at asset_root/scripts/generate_narration.py\n'))
        self.assertFalse(self.run_dir.exists())

    def test_optional_generation_is_an_isolated_subprocess(self):
        from production_engine.__main__ import main
        scripts = self.root / 'scripts'
        scripts.mkdir()
        script = scripts / 'generate_narration.py'
        script.write_text('# TECHNICAL fixture; never executed by this test')
        normalizer = scripts / 'spanish_normalizer.py'
        normalizer.write_text('# READ ONLY fixture')
        text = self.root / 'spanish.txt'
        text.write_text('¡Un secreto espera!')
        settings = self.root / 'settings.json'
        settings.write_text('{}')
        before = {p: p.read_bytes() for p in (script, normalizer, text, settings)}
        calls = []

        def fake_execute(args, log):
            calls.append(args)
            bundle = self.run_dir / 'audio/narration'
            bundle.mkdir(parents=True)
            (bundle / 'manifest.json').write_text('{"status":"complete"}')
            (bundle / 'narration.wav').write_bytes(b'TECHNICAL FIXTURE NOT SPEECH')

        out, err = io.StringIO(), io.StringIO()
        with patch('production_engine.narration.execute', side_effect=fake_execute), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(['generate-narration', '--asset-root', str(self.root), '--text', str(text),
                         '--settings', str(settings), '--run', str(self.run_dir), '--python', sys.executable])
        self.assertEqual((code, err.getvalue()), (0, ''))
        self.assertEqual(json.loads(out.getvalue())['status'], 'generated')
        self.assertEqual(calls[0][-2:], [script, self.run_dir])
        self.assertIn('-B', calls[0])
        self.assertEqual(len(calls), 1)
        self.assertEqual(before, {p: p.read_bytes() for p in before})
        self.assertEqual((self.run_dir / 'input.txt').read_text(), text.read_text())
        self.assertFalse((self.root / 'audio').exists())

    def test_preview_hash_gate_and_once_only_attempts(self):
        from production_engine.__main__ import main
        self.path.write_text(json.dumps(self.config))
        calls = []

        def fake_execute(args, log):
            calls.append(args)
            if 'build' in args:
                (self.run_dir / 'scene.blend').write_bytes(b'technical fixture')
                (self.run_dir / 'composition.json').write_text('{}')
            elif 'preview' in args:
                (self.run_dir / 'preview.png').write_bytes(b'technical placeholder PNG')
            elif 'render' in args:
                raise ValueError('injected render failure')

        def invoke(*args):
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = main(list(args))
            return code, out.getvalue(), err.getvalue()

        with patch('production_engine.pipeline.execute', side_effect=fake_execute):
            self.assertEqual(invoke('build', '--config', str(self.path), '--run', str(self.run_dir),
                                    '--blender', sys.executable)[0], 0)
            code, out, err = invoke('preview', '--run', str(self.run_dir))
            self.assertEqual((code, err), (0, ''))
            sha = json.loads(out)['sha256']
            self.assertEqual(invoke('preview', '--run', str(self.run_dir)),
                             (2, '', 'error: preview already attempted; no automatic retry\n'))
            self.assertEqual(invoke('approve-preview', '--run', str(self.run_dir), '--sha256', 'wrong'),
                             (2, '', 'error: preview hash does not match built scene and frame\n'))
            self.assertFalse((self.run_dir / 'preview-approved.json').exists())
            self.assertEqual(invoke('produce', '--run', str(self.run_dir)),
                             (2, '', 'error: preview approval required before production\n'))
            self.assertEqual(invoke('approve-preview', '--run', str(self.run_dir), '--sha256', sha)[0], 0)
            self.assertEqual(invoke('produce', '--run', str(self.run_dir)),
                             (2, '', 'error: injected render failure\n'))
            snapshot = {p.name: p.read_bytes() for p in self.run_dir.iterdir() if p.is_file()}
            self.assertEqual(invoke('produce', '--run', str(self.run_dir)),
                             (2, '', 'error: production already attempted; no automatic retry\n'))
            self.assertEqual(snapshot, {p.name: p.read_bytes() for p in self.run_dir.iterdir() if p.is_file()})
            self.assertEqual(sum('render' in args for args in calls), 1)
            self.assertEqual(sum('preview' in args for args in calls), 1)
            self.assertFalse((self.run_dir / 'production.mp4').exists())

    def test_production_encode_decode_and_quality_history(self):
        from production_engine.__main__ import main
        self.path.write_text(json.dumps(self.config))
        calls = []

        def fake_execute(args, log):
            calls.append([str(a) for a in args])
            if 'build' in args:
                (self.run_dir / 'scene.blend').write_bytes(b'technical fixture')
                (self.run_dir / 'composition.json').write_text('{}')
            elif 'preview' in args:
                (self.run_dir / 'preview.png').write_bytes(b'technical placeholder PNG')
            elif 'render' in args:
                for index in range(1, 151):
                    (self.run_dir / 'frames' / f'{index:06d}.png').write_bytes(b'TECHNICAL FRAME')
            elif '-movflags' in args:
                Path(args[-1]).write_bytes(b'TECHNICAL MP4')

        def fake_mix(timeline, output):
            self.assertEqual(timeline['clips'][0]['layer'], 'narration')
            Path(output).write_bytes(b'TECHNICAL AUDIO')
            return {'codec': 'aac', 'full_decode': True}

        def invoke(*args):
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = main(list(args))
            self.assertEqual((code, err.getvalue()), (0, ''), out.getvalue())
            return json.loads(out.getvalue())

        measured = {'video': {'provenance': {'method': 'technical-test', 'source': 'fake'},
                             'width': 540, 'height': 960, 'fps': 30, 'duration': 5,
                             'video_codec': 'h264', 'audio_codec': 'aac'}}
        with patch('production_engine.pipeline.execute', side_effect=fake_execute), \
                patch('production_engine.pipeline.mix', side_effect=fake_mix), \
                patch('quality_engine.media.measure_media', return_value=measured):
            invoke('build', '--config', str(self.path), '--run', str(self.run_dir), '--blender', sys.executable)
            preview = invoke('preview', '--run', str(self.run_dir))
            invoke('approve-preview', '--run', str(self.run_dir), '--sha256', preview['sha256'])
            produced = invoke('produce', '--run', str(self.run_dir))
            self.assertTrue(produced['full_decode'])
            result = invoke('evaluate', '--run', str(self.run_dir))
        self.assertFalse(result['production_approved'])
        report = json.loads(Path(result['report']).read_text())
        self.assertEqual(report['subjective']['status'], 'not_evaluated')
        self.assertIn('skipped', [c['status'] for c in report['checks'] if c['name'].startswith('animation.')])
        history = json.loads((self.run_dir / 'history/initial-production/record.json').read_text())
        self.assertFalse(history['production_approved'])
        self.assertFalse(history['comparison']['accepted'])
        encoding = [c for c in calls if '-movflags' in c]
        self.assertEqual(len(encoding), 1)
        self.assertIn('-n', encoding[0])
        self.assertIn('libx264', encoding[0])
        self.assertEqual(sum('-xerror' in c for c in calls), 1)
        self.assertEqual(sum('render' in c for c in calls), 1)
        self.assertEqual((self.root / 'voice.wav').stat().st_size, 16044)

    def test_build_static_and_exclusive(self):
        from production_engine.__main__ import main
        self.path.write_text(json.dumps(self.config))
        calls = []

        def fake_execute(args, log):
            calls.append(args)
            (self.run_dir / 'scene.blend').write_bytes(b'technical fixture')
            (self.run_dir / 'composition.json').write_text('{}')

        def invoke():
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = main(['build', '--config', str(self.path), '--run', str(self.run_dir),
                             '--blender', sys.executable])
            return code, out.getvalue(), err.getvalue()

        with patch('production_engine.pipeline.execute', side_effect=fake_execute):
            code, out, err = invoke()
            self.assertEqual((code, err), (0, ''))
            self.assertEqual(json.loads(out)['status'], 'built')
            self.assertEqual(len(calls), 1)
            self.assertNotIn('--render-anim', calls[0])
            before = {p.name: p.read_bytes() for p in self.run_dir.iterdir() if p.is_file()}
            code, out, err = invoke()
            self.assertEqual((code, out, err), (2, '', 'error: run directory already exists\n'))
            self.assertEqual(before, {p.name: p.read_bytes() for p in self.run_dir.iterdir() if p.is_file()})
            self.assertEqual(len(calls), 1)


if __name__ == '__main__':
    unittest.main()
