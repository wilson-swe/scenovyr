"""Public alpha contracts with stubbed media processes; no Blender or FFmpeg runs."""
import contextlib
import hashlib
import importlib
import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import wave

from phase16.workshop import main as workshop_main
from production_engine.__main__ import main as generic_main
from test_production_cli import request


class PortableRelease(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory(prefix='portable-release-')
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.draft = self.root / 'draft'
        self.run_dir = self.root / 'run'
        self.calls = []
        self.fail_decode = False
        for change in (
            patch('production_engine.pipeline.Path.cwd', return_value=self.root),
            patch.dict(os.environ, {'BLENDERAI_BLENDER': ''}),
            patch('production_engine.pipeline.shutil.which', side_effect=self.which),
            patch('production_engine.pipeline.subprocess.run', side_effect=self.process),
            patch('production_engine.pipeline.mix', side_effect=self.mix),
        ):
            change.start()
            self.addCleanup(change.stop)

    def which(self, name):
        if name in ('blender', 'chosen', 'configured', 'ffmpeg', 'ffprobe'):
            return str(self.root / name)
        return None

    def process(self, args, **kwargs):
        self.calls.append(args)
        if '--python' in args:
            command = args[-2]
            run = Path(args[-1])
            if command == 'build':
                (run / 'scene.blend').write_bytes(b'technical test scene')
                (run / 'composition.json').write_text('{"shots": []}')
            elif command == 'preview':
                (run / 'preview.png').write_bytes(b'technical test preview')
            elif command == 'render':
                for index in range(1, 25):
                    (run / 'frames' / f'{index:06d}.png').write_bytes(b'technical test frame')
        elif '-xerror' in args:
            return type('Result', (), {'returncode': int(self.fail_decode)})()
        else:
            Path(args[-1]).write_bytes(b'technical test video')
        return type('Result', (), {'returncode': 0})()

    def mix(self, timeline, output):
        self.assertEqual(timeline['duration'], 2)
        (clip,) = timeline['clips']
        with wave.open(clip['path']) as tone:
            self.assertEqual(tone.getnframes(), tone.getframerate() * 2)
        output.write_bytes(b'technical test audio')
        return {'codec': 'aac', 'full_decode': True}

    def snapshot(self):
        return {p.relative_to(self.root): p.read_bytes() if p.is_file() else None
                for p in self.root.rglob('*')}

    def cli(self, entrypoint, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = entrypoint(list(map(str, args)))
        return code, out.getvalue(), err.getvalue()

    def procedural(self, *args):
        return self.cli(importlib.import_module('production_engine.procedural').main, *args)

    def success(self, result, status):
        code, stdout, stderr = result
        self.assertEqual((code, stderr), (0, ''))
        payload = json.loads(stdout)
        self.assertEqual(payload['status'], status)
        return payload

    def rejected(self, invoke, message):
        before, calls = self.snapshot(), len(self.calls)
        self.assertEqual(invoke(), (2, '', f'error: {message}\n'))
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(len(self.calls), calls)

    def generic_request(self):
        path = self.root / 'generic.json'
        path.write_text(json.dumps(request(self.root)))
        return path

    def test_generic_resolution_order_and_explicit_override_failure(self):
        path = self.generic_request()
        for index, (env, extra, expected) in enumerate((
                ('configured', ('--blender', 'chosen'), 'chosen'),
                ('configured', (), 'configured'), ('', (), 'blender'))):
            with self.subTest(expected=expected), patch.dict(os.environ, BLENDERAI_BLENDER=env):
                run = self.root / f'generic-{index}'
                result = self.success(self.cli(generic_main, 'build', '--config', path,
                                               '--run', run, *extra), 'built')
                self.assertFalse(result['rendered'])
                self.assertEqual(self.calls[-1][0], str(self.root / expected))
                self.assertIn('--disable-autoexec', self.calls[-1])
        for env, flag in (('missing', ()), ('configured', ('--blender', 'missing'))):
            with self.subTest(env=env), patch.dict(os.environ, BLENDERAI_BLENDER=env):
                self.rejected(lambda: self.cli(generic_main, 'build', '--config', path,
                                               '--run', self.run_dir, *flag),
                              'executable unavailable: missing')
        with patch('production_engine.pipeline.shutil.which', return_value=None):
            self.rejected(lambda: self.cli(generic_main, 'build', '--config', path,
                                           '--run', self.run_dir),
                          'Blender not found on PATH; use --blender or set BLENDERAI_BLENDER')

    def test_public_legacy_variant_rejection_and_generic_validation(self):
        path = self.generic_request()
        original = json.loads(path.read_text())
        report = self.success(self.cli(generic_main, 'validate', '--config', path), 'valid')
        self.assertEqual((report['resolution'], report['frames'], report['audio_clips']), ([540, 960], 150, 1))
        for variant in ('narrative', 'station_story'):
            with self.subTest(variant=variant):
                path.write_text(json.dumps(dict(original, **{variant: {}})))
                self.rejected(lambda: self.cli(generic_main, 'validate', '--config', path),
                              f'{variant} is unavailable in this alpha; use a generic user-asset request or the procedural demo')
                self.rejected(lambda: self.cli(generic_main, 'build', '--config', path, '--run', self.run_dir),
                              f'{variant} is unavailable in this alpha; use a generic user-asset request or the procedural demo')

    def test_workshop_preflight_and_preview_keep_workshop_dispatch(self):
        config = request(self.root)
        self.draft.mkdir()
        descriptor = self.root / 'bundles.json'
        descriptor.write_text('{"bundles": []}')
        metadata = self.root / 'narration.json'
        metadata.write_text('{"source_sha256": {}}')
        config['audio']['metadata'] = str(metadata)
        config['resources'] = {'root': str(self.root), 'trusted_visual_root': str(self.root),
                               'visual_bundles': str(descriptor), 'needs': []}
        (self.draft / 'request.json').write_text(json.dumps(config))
        (self.draft / 'cuts.json').write_text('{}')
        with patch.dict(os.environ, BLENDERAI_BLENDER='configured'):
            report = self.success(self.cli(workshop_main, 'preflight', '--draft', self.draft,
                                           '--run', self.run_dir), 'built')
        self.assertEqual((report['rendered'], report['shots']), (False, []))
        self.success(self.cli(workshop_main, 'preview', '--run', self.run_dir), 'preview_ready')
        self.assertEqual([c[-2] for c in self.calls], ['build', 'preview'])
        for call in self.calls:
            self.assertEqual(call[0], str(self.root / 'configured'))
            self.assertEqual(Path(call[call.index('--python') + 1]).name, 'blender_workshop.py')
            self.assertIn('--disable-autoexec', call)

    def prepare(self):
        report = self.success(self.procedural('prepare', '--draft', self.draft), 'prepared')
        self.assertEqual((report['duration'], report['fps'], report['resolution'], report['frames']),
                         (2, 12, [360, 202], 24))
        return self.draft / 'request.json'

    def test_prepared_schema_tone_determinism_and_refusals(self):
        path = self.prepare()
        second = self.root / 'second'
        self.success(self.procedural('prepare', '--draft', second), 'prepared')
        for name in ('request.json', 'tone.wav'):
            self.assertEqual((self.draft / name).read_bytes(), (second / name).read_bytes())
        self.rejected(lambda: self.procedural('prepare', '--draft', self.draft), 'run directory already exists')
        good = path.read_text()
        config = json.loads(good)
        cases = ((json.dumps(dict(config, blender='untrusted')), 'procedural request has missing or unknown fields'),
                 (json.dumps(dict(config, fps=30)), 'procedural request requires the prepared demo settings'),
                 (json.dumps(dict(config, version=True)), 'procedural request requires the prepared demo settings'),
                 ('{"version":1,' + good.lstrip()[1:], 'duplicate JSON key: version'),
                 (json.dumps(dict(config, duration=float('nan'))), 'non-finite JSON number: NaN'))
        for data, message in cases:
            with self.subTest(message=message):
                path.write_text(data)
                self.rejected(lambda: self.procedural('build', '--draft', self.draft, '--run', self.run_dir), message)
        path.write_text(good)
        (self.draft / 'tone.wav').write_bytes(b'not the prepared tone')
        self.rejected(lambda: self.procedural('build', '--draft', self.draft, '--run', self.run_dir),
                      'procedural tone does not match the prepared demo')

    def built_preview(self):
        self.prepare()
        report = self.success(self.procedural('build', '--draft', self.draft,
                                              '--run', self.run_dir, '--blender', 'chosen'), 'built')
        self.assertFalse(report['rendered'])
        self.assertEqual([c[-2] for c in self.calls], ['build'])
        self.rejected(lambda: self.procedural('produce', '--run', self.run_dir),
                      'preview approval required before production')
        self.rejected(lambda: self.cli(generic_main, 'preview', '--run', self.run_dir),
                      'run belongs to a different production route')
        report = self.success(self.procedural('preview', '--run', self.run_dir), 'preview_ready')
        sha = hashlib.sha256((self.run_dir / 'preview.png').read_bytes()).hexdigest()
        self.assertEqual(report['sha256'], sha)
        return sha

    def test_approval_gate_single_attempt_and_strict_decode(self):
        sha = self.built_preview()
        self.rejected(lambda: self.procedural('preview', '--run', self.run_dir),
                      'preview already attempted; no automatic retry')
        self.rejected(lambda: self.procedural('approve-preview', '--run', self.run_dir, '--sha256', 'wrong'),
                      'preview hash does not match built scene and frame')
        self.rejected(lambda: self.procedural('produce', '--run', self.run_dir),
                      'preview approval required before production')
        approved = self.success(self.procedural('approve-preview', '--run', self.run_dir, '--sha256', sha),
                                'preview_approved')
        self.assertEqual(approved['sha256'], sha)
        preview = self.run_dir / 'preview.png'
        original = preview.read_bytes()
        preview.write_bytes(b'changed')
        self.rejected(lambda: self.procedural('produce', '--run', self.run_dir),
                      'approved preview no longer matches scene')
        preview.write_bytes(original)
        produced = self.success(self.procedural('produce', '--run', self.run_dir), 'produced')
        self.assertEqual((produced['mp4'], produced['full_decode']), (str(self.run_dir / 'production.mp4'), True))
        self.assertEqual([c[-2] for c in self.calls[:3]], ['build', 'preview', 'render'])
        for call in self.calls[:3]:
            self.assertEqual(call[0], str(self.root / 'chosen'))
            self.assertEqual(Path(call[call.index('--python') + 1]).name, 'procedural_adapter.py')
            self.assertIn('--disable-autoexec', call)
        self.assertEqual(self.calls[3][self.calls[3].index('-framerate') + 1], '12')
        self.assertIn('-xerror', self.calls[4])
        self.assertEqual(self.calls[4].count('-map'), 2)
        self.rejected(lambda: self.procedural('produce', '--run', self.run_dir),
                      'production already attempted; no automatic retry')

    def test_decode_failure_never_reports_produced_or_retries(self):
        sha = self.built_preview()
        self.success(self.procedural('approve-preview', '--run', self.run_dir, '--sha256', sha), 'preview_approved')
        self.fail_decode = True
        self.assertEqual(self.procedural('produce', '--run', self.run_dir),
                         (2, '', f'error: command failed; see {self.run_dir / "decode.log"}\n'))
        self.assertFalse((self.run_dir / 'produced.json').exists())
        self.assertEqual(len(self.calls), 5)
        self.rejected(lambda: self.procedural('produce', '--run', self.run_dir),
                      'production already attempted; no automatic retry')
