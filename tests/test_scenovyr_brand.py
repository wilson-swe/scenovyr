"""Branded command contracts; no live Blender or Commons requests."""
import contextlib
import importlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from test_production_cli import ROOT, request


GENERIC_LIMITATIONS = [
    'Word timing is caller-authored, not verified alignment.',
    'Scene fitting samples are not collision or foot-slide certification.',
    'Narration is reused; optional generate-narration is separate and never implicitly invoked.',
]
PROCEDURAL_LIMITATIONS = [
    'Generated geometry and synthetic tone only; no external assets or narration.',
]


class ScenovyrBrand(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory(prefix='scenovyr-brand-')
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()

    def snapshot(self):
        return {p.relative_to(self.root): p.read_bytes() if p.is_file() else None
                for p in self.root.rglob('*')}

    def module(self, name, *args):
        child_env = {'PATH': os.defpath, 'PYTHONPATH': str(ROOT)}
        result = subprocess.run([sys.executable, '-B', '-m', name, *map(str, args)],
                                cwd=self.root, env=child_env, capture_output=True,
                                text=True, check=False, timeout=20)
        return result.returncode, result.stdout, result.stderr

    def cli(self, name, *args):
        suffix = '.__main__' if '.' not in name else ''
        entrypoint = importlib.import_module(name + suffix).main
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = entrypoint(list(map(str, args)))
        return code, out.getvalue(), err.getvalue()

    def test_generic_module_runs_existing_validation_and_advertises_aliases(self):
        path = self.root / 'request.json'
        path.write_text(json.dumps(request(self.root)))
        before = self.snapshot()
        expected = {'status': 'valid', 'version': 1, 'resolution': [540, 960],
                    'frames': 150, 'audio_clips': 1, 'limitations': GENERIC_LIMITATIONS}
        for entry in ('scenovyr', 'production_engine'):
            self.assertEqual(self.module(entry, 'validate', '--config', path),
                             (0, json.dumps(expected, indent=2) + '\n', ''))
        for command, option in (('build', 'SCENOVYR_BLENDER, then BLENDERAI_BLENDER'),
                                ('audio-discover', 'SCENOVYR_COMMONS_CONTACT, then BLENDERAI_COMMONS_CONTACT'),
                                ('audio-download', 'SCENOVYR_COMMONS_CONTACT, then BLENDERAI_COMMONS_CONTACT'),
                                ('validate', 'python -m scenovyr.procedural')):
            with self.subTest(command=command):
                code, stdout, stderr = self.module('scenovyr', command, '--help')
                self.assertEqual((code, stderr), (0, ''))
                self.assertTrue(stdout.startswith(f'usage: python -m scenovyr {command} '))
                self.assertIn(option, ' '.join(stdout.split()))
        self.assertEqual(self.snapshot(), before)

    def test_procedural_module_prepares_existing_draft_format_and_preserves_refusal(self):
        draft = self.root / 'draft'
        expected = {'status': 'prepared', 'draft': str(draft), 'duration': 2, 'fps': 12,
                    'resolution': [360, 202], 'frames': 24}
        self.assertEqual(self.module('scenovyr.procedural', 'prepare', '--draft', draft),
                         (0, json.dumps(expected, ensure_ascii=False, indent=2) + '\n', ''))
        self.assertEqual({p.name for p in draft.iterdir()}, {'request.json', 'tone.wav'})
        before = self.snapshot()
        for entry in ('scenovyr.procedural', 'production_engine.procedural'):
            self.assertEqual(self.module(entry, 'prepare', '--draft', draft),
                             (2, '', 'error: run directory already exists\n'))
        code, stdout, stderr = self.module('scenovyr.procedural', 'build', '--help')
        self.assertEqual((code, stderr), (0, ''))
        self.assertTrue(stdout.startswith('usage: python -m scenovyr.procedural build '))
        self.assertIn('SCENOVYR_BLENDER, then BLENDERAI_BLENDER', ' '.join(stdout.split()))
        self.assertEqual(self.snapshot(), before)

    def test_build_aliases_preserve_explicit_precedence_and_legacy_resolution(self):
        def execute(args, _log):
            run = Path(args[-1])
            (run / 'scene.blend').write_bytes(b'technical scene fixture')
            (run / 'composition.json').write_text('{}')

        def which(name):
            return str(self.root / name) if name in {'branded', 'historical', 'explicit', 'blender'} else None

        config = self.root / 'generic.json'
        config.write_text(json.dumps(request(self.root)))
        draft = self.root / 'draft'
        self.assertEqual(self.module('production_engine.procedural', 'prepare', '--draft', draft)[0], 0)
        with patch('production_engine.pipeline.Path.cwd', return_value=self.root), \
                patch('production_engine.pipeline.execute', side_effect=execute) as execution, \
                patch('production_engine.pipeline.shutil.which', side_effect=which):
            for suffix, source, limitations in (
                    ('', ('--config', config), GENERIC_LIMITATIONS),
                    ('.procedural', ('--draft', draft), PROCEDURAL_LIMITATIONS)):
                for index, (package, current, old, flags, expected) in enumerate((
                        ('scenovyr', 'branded', 'historical', (), 'branded'),
                        ('scenovyr', 'branded', 'historical', ('--blender', 'explicit'), 'explicit'),
                        ('scenovyr', '', 'historical', (), 'historical'),
                        ('scenovyr', '', '', (), 'blender'),
                        ('production_engine', 'branded', 'historical', (), 'historical'),
                        ('scenovyr', 'missing', 'historical', (), None),
                        ('scenovyr', 'branded', 'historical', ('--blender', 'missing'), None))):
                    with self.subTest(entry=package + suffix, current=current, flags=flags):
                        env = {'SCENOVYR_BLENDER': current, 'BLENDERAI_BLENDER': old}
                        run = self.root / f'run{suffix}-{index}'
                        with patch.dict(os.environ, env, clear=True):
                            before, count = self.snapshot(), execution.call_count
                            result = self.cli(package + suffix, 'build', *source, '--run', run, *flags)
                            self.assertEqual(dict(os.environ), env)
                            if expected is None:
                                self.assertEqual(result, (2, '', 'error: executable unavailable: missing\n'))
                                self.assertEqual(self.snapshot(), before)
                                self.assertEqual(execution.call_count, count)
                            else:
                                output = {'status': 'built', 'run': str(run), 'rendered': False,
                                          'limitations': limitations}
                                self.assertEqual(result, (0, json.dumps(output, indent=2) + '\n', ''))
                                self.assertEqual(execution.call_count, count + 1)
                                arguments = execution.call_args.args[0]
                                self.assertEqual(arguments[0], str(self.root / expected))
                                self.assertEqual(arguments[-2:], ['build', str(run)])

    def test_commons_aliases_preserve_explicit_contact_and_legacy_defaults(self):
        cache = self.root / 'cache'
        for command, arguments, delegated in (
                ('audio-discover', ('door',), ['discover', 'door', '--category', 'doors']),
                ('audio-download', ('42', '--root', str(cache), '--tag', 'quiet'),
                 ['download', '42', '--category', 'doors', '--root', str(cache), '--tag', 'quiet'])):
            for entry, current, old, flags, expected in (
                    ('scenovyr', 'branded.invalid', 'historical.invalid', (), 'branded.invalid'),
                    ('scenovyr', 'branded.invalid', 'historical.invalid', ('--contact', 'explicit.invalid'), 'explicit.invalid'),
                    ('scenovyr', 'branded.invalid', 'historical.invalid', ('--contact', ''), ''),
                    ('scenovyr', '', 'historical.invalid', (), 'historical.invalid'),
                    ('production_engine', 'branded.invalid', 'historical.invalid', (), 'historical.invalid')):
                with self.subTest(command=command, entry=entry, current=current, flags=flags):
                    env = {'SCENOVYR_COMMONS_CONTACT': current, 'BLENDERAI_COMMONS_CONTACT': old}
                    with patch.dict(os.environ, env, clear=True), \
                            patch('scripts.free_audio_library.main', return_value=0) as audio_main:
                        self.assertEqual(self.cli(entry, command, *arguments, '--category', 'doors', *flags),
                                         (0, '', ''))
                        audio_main.assert_called_once_with(['--contact', expected, *delegated])
                        self.assertEqual(dict(os.environ), env)
        self.assertEqual(self.snapshot(), {})
