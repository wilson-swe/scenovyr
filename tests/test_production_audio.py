"""Mocked Commons metadata is NOT live-license proof; WAVs are synthetic tones."""
import contextlib
import copy
import hashlib
import io
import json
import math
from pathlib import Path
import struct
import tempfile
import unittest
import wave
from unittest.mock import patch

from production_engine.__main__ import main
from scripts import free_audio_library as free
from test_production_cli import request


class ProductionAudio(unittest.TestCase):
    def setUp(self):
        contact_environment = patch.dict('os.environ', {'BLENDERAI_COMMONS_CONTACT': ''})
        contact_environment.start()
        self.addCleanup(contact_environment.stop)
        self.temp = tempfile.TemporaryDirectory(prefix='production-audio-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.config = request(self.root)
        self.path = self.root / 'request.json'
        self.cache = self.root / 'cache'
        wav = self.root / 'tone.wav'
        with wave.open(str(wav), 'wb') as out:
            out.setparams((1, 2, 8000, 0, 'NONE', 'not compressed'))
            out.writeframes(b''.join(struct.pack('<h', int(3000 * math.sin(i * math.pi / 20)))
                                     for i in range(8000)))
        self.data = wav.read_bytes()
        self.page = {'pageid': 42, 'title': 'File:Tone.wav', 'imageinfo': [{
            'descriptionurl': 'https://commons.wikimedia.org/wiki/File:Tone.wav',
            'url': 'https://upload.wikimedia.org/wikipedia/commons/a/ab/Tone.wav',
            'size': len(self.data), 'sha1': hashlib.sha1(self.data).hexdigest(),
            'mediatype': 'AUDIO', 'mime': 'audio/wav',
            'metadata': [{'name': 'length', 'value': '1'}],
            'extmetadata': {k: {'value': v} for k, v in {
                'LicenseUrl': free.CC0, 'LicenseShortName': 'CC0',
                'AttributionRequired': 'false', 'Restrictions': ''}.items()}}]}

    def cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(list(args))
        return code, out.getvalue(), err.getvalue()

    def download(self, category='doors', tags=('tense',)):
        with patch.object(free.Commons, 'details', return_value=[self.page]), \
                patch.object(free.Commons, 'get', return_value=self.data) as fetch:
            result = self.cli('audio-download', '42', '--contact', 'test.invalid',
                              '--category', category, '--root', str(self.cache),
                              *[arg for tag in tags for arg in ('--tag', tag)])
        self.assertEqual(result[0::2], (0, ''), result)
        return json.loads(result[1]), fetch.call_count

    def cached_request(self):
        self.download()
        self.config['audio'].update(manifest=str(self.cache / 'manifest.json'),
                                    cache_root=str(self.cache),
                                    effects=[{'category': 'doors', 'tags': [], 'mood': 'tense', 'start': 2}])

    def validate(self):
        self.path.write_text(json.dumps(self.config))
        return self.cli('validate', '--config', str(self.path))

    def snapshot(self):
        return {str(p.relative_to(self.cache)): p.read_bytes()
                for p in self.cache.rglob('*') if p.is_file()} if self.cache.exists() else {}

    def reject(self, message):
        before = self.snapshot()
        self.assertEqual(self.validate(), (2, '', 'error: ' + message + '\n'))
        self.assertEqual(before, self.snapshot())

    def test_explicit_acquisition_routes_and_cache_reuse(self):
        with patch.object(free.Commons, 'discover', return_value=[free.normalize(self.page, 'doors')]), \
                patch.object(free.Commons, 'get') as fetch:
            code, out, err = self.cli('audio-discover', 'door', '--category', 'doors', '--contact', 'test.invalid')
        self.assertEqual((code, err), (0, ''))
        self.assertEqual(json.loads(out)[0]['status'], 'approved')
        fetch.assert_not_called()
        self.assertFalse(self.cache.exists())
        first, calls = self.download()
        self.assertEqual(calls, 1)
        before = self.snapshot()
        second, calls = self.download()
        self.assertEqual((first, calls), (second, 0))
        self.assertEqual(before, self.snapshot())

    def test_configurable_contact_environment_and_explicit_precedence(self):
        with patch.dict('os.environ', {'BLENDERAI_COMMONS_CONTACT': 'environment.invalid'}), \
                patch('scripts.free_audio_library.main', return_value=0) as delegated:
            self.assertEqual(self.cli('audio-discover', 'door', '--category', 'doors'), (0, '', ''))
            self.assertEqual(delegated.call_args.args[0],
                ['--contact', 'environment.invalid', 'discover', 'door', '--category', 'doors'])
            self.assertEqual(self.cli('audio-download', '42', '--category', 'doors',
                                      '--contact', 'explicit.invalid'), (0, '', ''))
            self.assertEqual(delegated.call_args.args[0],
                ['--contact', 'explicit.invalid', 'download', '42', '--category', 'doors', '--root', 'audio-library'])
        self.assertFalse(self.cache.exists())

    def test_missing_contact_source_api_and_uncertain_license(self):
        args = ('audio-download', '42', '--category', 'doors', '--root', str(self.cache))
        self.assertEqual(self.cli(*args), (2, json.dumps({'status': 'unavailable',
            'message': 'A descriptive operator contact is required'}) + '\n', ''))
        bad = copy.deepcopy(self.page)
        bad['imageinfo'][0]['extmetadata']['LicenseShortName']['value'] = 'CC BY-NC'
        for pages, message in [([], 'Source file unavailable; no substitute selected'),
                ([bad], 'License or automated-download permission uncertain; ask for approval; no download')]:
            with patch.object(free.Commons, 'details', return_value=pages), patch.object(free.Commons, 'get') as fetch:
                self.assertEqual(self.cli(*args, '--contact', 'test.invalid'),
                    (2, json.dumps({'status': 'approval_required', 'message': message}) + '\n', ''))
                fetch.assert_not_called()
            self.assertFalse(self.cache.exists())
        with patch.object(free.Commons, 'details', side_effect=OSError('API offline')):
            self.assertEqual(self.cli(*args, '--contact', 'test.invalid'),
                (2, json.dumps({'status': 'unavailable', 'message': 'API offline'}) + '\n', ''))
        self.assertFalse(self.cache.exists())

    def test_semantic_effect_mood_without_network(self):
        self.cached_request()
        before = self.snapshot()
        with patch.object(free.Commons, 'get', side_effect=AssertionError('no implicit network')):
            code, out, err = self.validate()
        self.assertEqual((code, err), (0, ''))
        self.assertEqual(json.loads(out)['audio_clips'], 2)
        self.assertEqual(before, self.snapshot())
        self.config['audio']['effects'][0]['mood'] = 'happy'
        self.reject('No usable cached effect: doors [happy]')

    def test_manifest_and_receipt_tampering_missing_and_corrupt_bytes(self):
        self.cached_request()
        manifest = self.cache / 'manifest.json'
        original = manifest.read_bytes()
        for field, value in [('license', 'CC-BY-4.0'), ('tags', ['happy']), ('duration', 2),
                             ('path', str(self.root / 'tone.wav')), ('duration', True)]:
            document = json.loads(original)
            document['assets'][0][field] = value
            manifest.write_text(json.dumps(document))
            self.reject('cache manifest record does not match verified receipt')
        manifest.write_bytes(original)
        asset = json.loads(original)['assets'][0]
        audio = Path(asset['path'])
        audio.write_bytes(b'broken')
        self.reject('cache manifest record does not match verified receipt')
        audio.write_bytes(self.data)
        receipt = Path(str(audio) + '.json')
        receipt.write_text('{}')
        self.reject('cache manifest record does not match verified receipt')

    def test_metadata_requires_real_audio_and_consistent_duration(self):
        for data, duration, message in [(b'RIFFxxxxWAVEgarbage', 1, 'cached audio probe failed'),
                                      (self.data, 2, 'cached audio duration differs from source metadata')]:
            with self.subTest(message=message):
                self.data = data
                self.page['imageinfo'][0].update(size=len(data), sha1=hashlib.sha1(data).hexdigest(),
                    metadata=[{'name': 'length', 'value': str(duration)}])
                self.cached_request()
                self.reject(message)

    def test_strict_effect_types_and_cache_root(self):
        self.cached_request()
        for update, message in [({'tags': 'tense'}, 'effect tags must be unique nonempty strings'),
                ({'start': True}, 'effect start must be within scene'),
                ({'category': 'music'}, 'effect category must be a sound-effect category'),
                ({'mood': False}, 'effect mood must be nonempty text'),
                ({'unknown': 1}, 'effect has missing or unknown fields')]:
            self.config['audio']['effects'] = [dict(category='doors', start=2)]
            self.config['audio']['effects'][0].update(update)
            self.reject(message)
        self.config['audio']['effects'] = []
        self.config['audio']['cache_root'] = False
        self.reject('cache_root must be nonempty text')

    def test_legacy_manifest_unchanged_and_effects_require_cache(self):
        self.assertEqual(self.validate()[0], 0)
        self.config['audio']['effects'] = []
        self.reject('effects require cache_root')

    def test_legacy_parser_rejects_new_options_with_original_usage(self):
        out, err = io.StringIO(), io.StringIO()
        with patch('sys.argv', ['__main__.py']), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit) as caught:
                main(['validate', '--config', str(self.path), '--cache-root', 'cache'])
        self.assertEqual(caught.exception.code, 2)
        self.assertEqual(out.getvalue(), '')
        self.assertEqual(err.getvalue(), 'usage: __main__.py [-h]\n'
            '                   {validate,build,preview,approve-preview,produce,evaluate,generate-narration}\n'
            '                   ...\n__main__.py: error: unrecognized arguments: --cache-root cache\n')

    def test_build_and_produce_recheck_cache_provenance(self):
        import sys
        self.cached_request()
        # Build must normalize paths relative to the request, not its new run.
        self.config['audio']['cache_root'] = 'cache'
        self.path.write_text(json.dumps(self.config))
        run = self.root / 'run'
        calls = []

        def execute(args, log):
            calls.append(args)
            (run / 'scene.blend').write_bytes(b'TECHNICAL FIXTURE')
            (run / 'composition.json').write_text('{}')

        with patch('production_engine.pipeline.Path.cwd', return_value=self.root), \
                patch('production_engine.pipeline.execute', side_effect=execute):
            code, out, err = self.cli('build', '--config', str(self.path), '--run', str(run),
                                       '--blender', sys.executable)
            self.assertEqual((code, err), (0, ''))
            self.assertEqual(json.loads(out)['status'], 'built')
            timeline = json.loads((run / 'timeline.json').read_text())
            self.assertEqual(timeline['warnings'], [])
            self.assertEqual(timeline['clips'][1], {
                'asset_id': 'commons-42', 'path': str(self.cache / 'doors/commons-42.wav'),
                'layer': 'foley', 'start': 2, 'duration': 1, 'loop': False,
                'gain_db': 0, 'fade_in': 0, 'fade_out': 0})
            saved = json.loads((run / 'request.json').read_text())
            self.assertEqual(saved['audio']['cache_root'], str(self.cache))
            (run / 'preview.png').write_bytes(b'TECHNICAL PREVIEW')
            from production_engine.pipeline import digest
            (run / 'preview-approved.json').write_text(json.dumps({
                'sha256': digest(run / 'preview.png'), 'scene_sha256': digest(run / 'scene.blend')}))
            # Corrupt after build: produce must revalidate receipt, before render reservation.
            receipt = next(self.cache.glob('*/*.json'))
            receipt.write_text('{}')
            before = self.snapshot()
            self.assertEqual(self.cli('produce', '--run', str(run)),
                (2, '', 'error: cache manifest record does not match verified receipt\n'))
            self.assertEqual(self.snapshot(), before)
            self.assertEqual(len(calls), 1)
            self.assertFalse((run / 'production-attempt.json').exists())

    def test_missing_receipt_and_asset_never_substitute(self):
        self.cached_request()
        asset = next(self.cache.glob('*/*.wav'))
        # Rename within system-temp fixture; never remove a preexisting project file.
        asset.rename(asset.with_suffix('.missing'))
        self.reject('cache manifest record does not match verified receipt')

    def test_probe_rejects_missing_stream_nonfinite_and_decode_failure(self):
        from subprocess import CompletedProcess
        self.cached_request()
        for info in ({'streams': [], 'format': {'duration': '1'}},
                     {'streams': [{'codec_type': 'video'}], 'format': {'duration': '1'}},
                     {'streams': [{'codec_type': 'audio'}], 'format': {'duration': 'nan'}}):
            with patch('production_engine.audio_assets.subprocess.run',
                       return_value=CompletedProcess([], 0, json.dumps(info), '')):
                self.reject('cached audio requires one audio stream and finite positive duration')
        valid = json.dumps({'streams': [{'codec_type': 'audio'}], 'format': {'duration': '1'}})
        with patch('production_engine.audio_assets.subprocess.run', side_effect=[
                CompletedProcess([], 0, valid, ''), CompletedProcess([], 1, '', 'bad decode')]):
            self.reject('cached audio decode failed')

    def test_normalized_request_revalidates_and_real_mixer(self):
        from production_engine.config import load_request
        from cinematic_audio.mixer import mix
        self.cached_request()
        self.assertEqual(self.validate()[0], 0)
        config, timeline, _ = load_request(self.path)
        self.assertEqual(config['audio']['cache_root'], str(self.cache.resolve()))
        normalized = self.root / 'normalized'
        normalized.mkdir()
        saved = normalized / 'request.json'
        saved.write_text(json.dumps(config))
        self.assertEqual(load_request(saved)[1], timeline)
        # Keep actual voice audible: synthetic fixture, no TTS or Blender.
        self.config['audio']['narration'] = str(self.root / 'tone.wav')
        self.path.write_text(json.dumps(self.config))
        _, timeline, _ = load_request(self.path)
        report = mix(timeline, self.root / 'master.m4a')
        self.assertEqual((report['codec'], report['channels']), ('aac', 2))
        self.assertTrue(report['full_decode'])
        self.assertAlmostEqual(report['duration'], 5, delta=.1)
