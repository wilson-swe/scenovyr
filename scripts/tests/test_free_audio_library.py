import contextlib
import copy
import hashlib
import importlib.util
import io
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

MODULE = pathlib.Path(__file__).parents[1] / 'free_audio_library.py'
spec = importlib.util.spec_from_file_location('free_audio_library', MODULE)
audio = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audio)
DATA = b'OggS' + b'\x00' * 20


def page():
    return {'pageid': 42, 'title': 'File:Door.ogg', 'imageinfo': [{
        'descriptionurl': 'https://commons.wikimedia.org/wiki/File:Door.ogg',
        'url': 'https://upload.wikimedia.org/wikipedia/commons/a/ab/Door.ogg',
        'size': len(DATA), 'sha1': hashlib.sha1(DATA).hexdigest(),
        'mediatype': 'AUDIO', 'mime': 'audio/ogg',
        'metadata': [{'name': 'length', 'value': '2.5'}],
        'extmetadata': {key: {'value': value} for key, value in {
            'LicenseUrl': audio.CC0, 'LicenseShortName': 'CC0',
            'AttributionRequired': 'false', 'Restrictions': '', 'Artist': 'Example'
        }.items()}}]}


def candidate(**changes):
    item = audio.normalize(page(), 'doors')
    item['tags'] = ['door']
    item.update(changes)
    return item


def cli(args):
    stdout, stderr = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        code = audio.main(args)
    return code, stdout.getvalue(), stderr.getvalue()


class PolicyTests(unittest.TestCase):
    def test_music_rejected_by_public_helpers_before_transport_and_storage(self):
        with tempfile.TemporaryDirectory() as folder:
            root = pathlib.Path(folder)
            before = list(root.iterdir())
            provider = audio.Commons('public-test')
            with patch.object(provider, 'api') as api:
                for query, category in [('door', 'music'), ('door', 'background_music'),
                                        ('quiet music', 'doors')]:
                    with self.assertRaises(ValueError):
                        provider.discover(query, category)
                api.assert_not_called()
            for category in ['music', 'background_music']:
                item = candidate(category=category)
                self.assertEqual(audio.decision(item), 'approval_required')
                with self.assertRaises(ValueError):
                    audio.cache(item, root, lambda url: self.fail('fetch'))
                with self.assertRaises(ValueError):
                    audio.manifest([dict(candidate=item, path='unused')])
                with self.assertRaises(ValueError):
                    audio.select([dict(item, path='unused')], dict(category=category, tags=[]))
            for item in [candidate(title='File:Music.ogg'), candidate(tags=['soundtrack'])]:
                self.assertEqual(audio.decision(item), 'approval_required')
                with self.assertRaises(audio.ApprovalRequired):
                    audio.cache(item, root, lambda url: self.fail('fetch'))
            self.assertEqual(list(root.iterdir()), before)

    def test_music_discovery_cli_is_explicit_and_has_no_provider_calls(self):
        with patch.object(audio, 'Commons') as provider:
            self.assertEqual(cli(['discover', 'quiet music', '--category', 'doors']),
                (2, json.dumps(dict(status='unavailable', message='Unsupported audio request')) + '\n', ''))
            provider.assert_not_called()

    def test_cc0_only_and_verified_origin(self):
        self.assertEqual(audio.decision(candidate()), 'approved')
        for changes in [dict(license_url='https://example.org/unknown'),
                        dict(license_url='https://creativecommons.org/licenses/by-nc/4.0/'),
                        dict(attribution_required=None), dict(restrictions='permission needed'),
                        dict(url='https://evil.example/audio.ogg'),
                        dict(source='https://evil.example/file'), dict(duration=0),
                        dict(size=audio.MAX_BYTES + 1), dict(evidence={})]:
            with self.subTest(changes=changes):
                self.assertEqual(audio.decision(candidate(**changes)), 'approval_required')

    def test_real_imageinfo_duration_and_safe_protocol_relative_cc0(self):
        for key in ['length', 'playtime_seconds']:
            source = page()
            source['imageinfo'][0]['metadata'] = [{'name': key, 'value': '2.5'}]
            source['imageinfo'][0]['extmetadata']['LicenseUrl']['value'] = '//creativecommons.org/publicdomain/zero/1.0/'
            item = audio.normalize(source, 'doors')
            self.assertEqual(item['duration'], 2.5)
            self.assertEqual(item['license_url'], audio.CC0)
            self.assertEqual(audio.decision(item), 'approved')
        for url in ['//evil.example/publicdomain/zero/1.0/', '//creativecommons.org.evil/zero/1.0/',
                    'http://creativecommons.org/publicdomain/zero/1.0/']:
            source = page()
            source['imageinfo'][0]['extmetadata']['LicenseUrl']['value'] = url
            self.assertEqual(audio.decision(audio.normalize(source, 'doors')), 'approval_required')

    def test_candidate_cannot_override_api_claims(self):
        item = candidate()
        item['evidence'] = copy.deepcopy(item['evidence'])
        # A caller changing license/size/source claims must not gain approval.
        for changes in [dict(size=len(DATA) + 1), dict(duration=10),
                        dict(source='https://commons.wikimedia.org/wiki/File:Other.ogg')]:
            self.assertEqual(audio.decision(dict(item, **changes)), 'approval_required')
        source = page()
        source['imageinfo'][0]['extmetadata']['Restrictions']['value'] = 'restricted'
        source['imageinfo'][0]['extmetadata']['LicenseRestrictions'] = {'value': 'other'}
        item = audio.normalize(source, 'doors')
        item['restrictions'] = ''
        self.assertEqual(audio.decision(item), 'approval_required')

    def test_unsafe_upload_paths_refused(self):
        for url in ['https://upload.wikimedia.org/wikipedia/commons/../../other.ogg',
                    'https://upload.wikimedia.org/wikipedia/commons/a/ab/%2fetc.ogg',
                    'https://upload.wikimedia.org/wikipedia/commons/a/ab/file.ogg?x=1',
                    'https://upload.wikimedia.org.evil/wikipedia/commons/a/ab/file.ogg']:
            provider = audio.Commons('https://example.org/contact')
            with patch.object(provider.opener, 'open') as opened:
                with self.assertRaises(audio.ApprovalRequired):
                    provider.get(url)
                opened.assert_not_called()

    def test_rejection_has_no_network_or_storage_effect(self):
        with tempfile.TemporaryDirectory() as root:
            calls = []
            with self.assertRaises(audio.ApprovalRequired):
                audio.cache(candidate(license_url='unknown'), pathlib.Path(root), lambda url: calls.append(url))
            self.assertEqual(calls, [])
            self.assertEqual(list(pathlib.Path(root).iterdir()), [])

    def test_cache_reuses_verified_bytes_and_detects_corruption(self):
        with tempfile.TemporaryDirectory() as root:
            calls = []
            def fetch(url):
                calls.append(url)
                return DATA
            first = audio.cache(candidate(), root, fetch)
            self.assertEqual(first, audio.cache(candidate(), root, fetch))
            self.assertEqual(len(calls), 1)
            pathlib.Path(first['path']).write_bytes(b'corrupt')
            audio.cache(candidate(), root, fetch)
            self.assertEqual(len(calls), 2)
            self.assertEqual(first['license_url'], audio.CC0)

    def test_source_digest_mismatch_writes_nothing(self):
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaises(ValueError):
                audio.cache(candidate(), root, lambda url: b'OggS' + b'x' * 20)
            self.assertEqual(list(pathlib.Path(root).iterdir()), [])

    def test_tampered_receipt_path_is_not_exported(self):
        with tempfile.TemporaryDirectory() as root:
            saved = audio.cache(candidate(), root, lambda url: DATA)
            receipt = pathlib.Path(saved['path'] + '.json')
            saved['path'] = str(pathlib.Path(root) / 'outside.ogg')
            pathlib.Path(saved['path']).write_bytes(DATA)
            receipt.write_text(json.dumps(saved))
            with patch.object(audio.Commons, 'details', return_value=[page()]), patch.object(audio.Commons, 'get', return_value=DATA):
                code, out, err = cli(['--contact', 'test@example.org', 'download', '42', '--category', 'doors', '--root', root])
            self.assertEqual((code, err), (0, ''))
            exported = json.loads((pathlib.Path(root) / 'manifest.json').read_text())['assets']
            self.assertEqual(len(exported), 1)
            self.assertNotEqual(exported[0]['path'], saved['path'])
            self.assertEqual(json.loads(out)['status'], 'available')

    def test_non_audio_imageinfo_is_not_approved(self):
        source = page()
        source['imageinfo'][0].update(mediatype='VIDEO', mime='video/ogg')
        self.assertEqual(audio.decision(audio.normalize(source, 'doors')), 'approval_required')

    def test_cache_symlinks_and_malformed_receipts(self):
        with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as outside:
            folder = pathlib.Path(root) / 'doors'
            folder.symlink_to(outside, target_is_directory=True)
            with self.assertRaises(ValueError):
                audio.cache(candidate(), root, lambda url: self.fail('must not fetch'))
            self.assertEqual(list(pathlib.Path(outside).iterdir()), [])
            external = pathlib.Path(outside) / 'external.json'
            external.write_text('{}')
            # Even reading a receipt through a symlinked category is forbidden.
            with patch.object(pathlib.Path, 'read_text', side_effect=AssertionError('external read')):
                self.assertIsNone(audio.read_receipt(folder / 'external.json', root))
        with tempfile.TemporaryDirectory() as root:
            saved = audio.cache(candidate(), root, lambda url: DATA)
            pathlib.Path(saved['path'] + '.json').write_text('not json')
            calls = []
            repaired = audio.cache(candidate(), root, lambda url: calls.append(url) or DATA)
            self.assertEqual(len(calls), 1)
            self.assertEqual(repaired['sha256'], saved['sha256'])

    def test_api_refusal_redirects_and_bounded_discovery(self):
        provider = audio.Commons('test@example.org')
        with patch.object(provider, 'get', return_value=b'{"error":{"code":"maxlag"}}'):
            with self.assertRaisesRegex(audio.ApprovalRequired, 'maxlag'):
                provider.details([42])
        with self.assertRaises(audio.ApprovalRequired):
            audio.NoRedirect().redirect_request(None, None, 302, '', {}, 'https://evil.example')
        with patch.object(provider, 'api', return_value=[]) as api:
            self.assertEqual(provider.discover('door', 'doors'), [])
            self.assertEqual(api.call_count, 1)
            self.assertEqual(api.call_args.kwargs['gsrlimit'], 10)
            self.assertEqual(api.call_args.kwargs['gsrnamespace'], 6)

    def test_scene_selection_is_local_and_deterministic(self):
        with tempfile.TemporaryDirectory() as root:
            local = pathlib.Path(root) / 'door.ogg'
            local.write_bytes(DATA)
            assets = [dict(candidate(id='43'), path=str(local)),
                      dict(candidate(), path=str(local)),
                      dict(candidate(id='1'), path=str(local) + '.missing')]
            self.assertEqual(audio.select(assets, {'tags': ['door'], 'category': 'doors'})['id'], '42')
            self.assertIsNone(audio.select([dict(assets[0], tags=[])], {'tags': ['door'], 'category': 'doors'}))
            del assets[0]['tags']
            self.assertIsNone(audio.select([assets[0]], {'tags': ['door'], 'category': 'doors'}))


class CLITests(unittest.TestCase):
    def test_help_public_interface(self):
        result = subprocess.run([sys.executable, str(MODULE), '--help'], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stderr, '')
        self.assertIn('discover', result.stdout)
        self.assertIn('select', result.stdout)

    def test_select_available_and_explicit_unavailable(self):
        with tempfile.TemporaryDirectory() as root:
            root = pathlib.Path(root)
            local = root / 'door.ogg'
            local.write_bytes(DATA)
            asset = dict(candidate(), path=str(local))
            manifest = root / 'manifest.json'
            scene = root / 'scene.json'
            manifest.write_text(json.dumps({'assets': [asset]}))
            for tags, code, expected in [(['door'], 0, asset), (['wind'], 3, None)]:
                scene.write_text(json.dumps({'category': 'doors', 'tags': tags}))
                self.assertEqual(cli(['select', str(manifest), str(scene)]),
                                 (code, json.dumps({'status': 'available' if expected else 'unavailable', 'asset': expected}) + '\n', ''))

    def test_discover_metadata_only_and_download_manifest(self):
        with patch.object(audio.Commons, 'api', side_effect=[[{'pageid': 42}], [page()]]) as api:
            code, out, err = cli(['--contact', 'test@example.org', 'discover', 'door', '--category', 'doors'])
        self.assertEqual((code, err), (0, ''))
        self.assertEqual(json.loads(out)[0]['status'], 'approved')
        self.assertIn('metadata', api.call_args.kwargs['iiprop'])
        with tempfile.TemporaryDirectory() as root:
            with patch.object(audio.Commons, 'details', return_value=[page()]), patch.object(audio.Commons, 'get', return_value=DATA) as fetch:
                code, out, err = cli(['--contact', 'test@example.org', 'download', '42', '--category', 'doors', '--tag', 'tense', '--root', root])
            self.assertEqual((code, err), (0, ''))
            fetch.assert_called_once_with(candidate()['url'])
            asset = json.loads(out)['asset']
            self.assertEqual(set(asset), {'id', 'path', 'description', 'tags', 'duration', 'category', 'source', 'license', 'attribution', 'restrictions'})
            self.assertEqual(asset['tags'], ['tense'])
            self.assertEqual(json.loads((pathlib.Path(root) / 'manifest.json').read_text()), {'assets': [asset]})
            self.assertTrue(pathlib.Path(asset['path'] + '.json').is_file())

    def test_missing_duration_and_contact_are_explicit(self):
        source = page()
        source['imageinfo'][0]['metadata'] = []
        with tempfile.TemporaryDirectory() as root:
            with patch.object(audio.Commons, 'details', return_value=[source]), patch.object(audio.Commons, 'get') as fetch:
                code, out, err = cli(['--contact', 'test@example.org', 'download', '42', '--category', 'doors', '--root', root])
            self.assertEqual((code, err), (2, ''))
            self.assertEqual(json.loads(out)['status'], 'approval_required')
            fetch.assert_not_called()
            self.assertEqual(list(pathlib.Path(root).iterdir()), [])
        with patch.object(audio.Commons, 'details') as details:
            self.assertEqual(cli(['discover', 'door', '--category', 'doors']),
                             (2, json.dumps({'status': 'unavailable', 'message': 'A descriptive operator contact is required'}) + '\n', ''))
            details.assert_not_called()

    def test_uncertain_download_and_missing_source_never_fetch(self):
        restricted = page()
        restricted['imageinfo'][0]['extmetadata']['LicenseShortName']['value'] = 'CC BY-NC'
        for pages, message in [([restricted], 'License or automated-download permission uncertain; ask for approval; no download'),
                               ([], 'Source file unavailable; no substitute selected')]:
            with tempfile.TemporaryDirectory() as root:
                with patch.object(audio.Commons, 'details', return_value=pages), patch.object(audio.Commons, 'get') as fetch:
                    self.assertEqual(cli(['--contact', 'test@example.org', 'download', '42', '--category', 'doors', '--root', root]),
                                     (2, json.dumps({'status': 'approval_required', 'message': message}) + '\n', ''))
                fetch.assert_not_called()
                self.assertEqual(list(pathlib.Path(root).iterdir()), [])


if __name__ == '__main__':
    unittest.main()
