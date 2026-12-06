"""Offline public contract. Synthetic receipts are not real-world license evidence."""
import contextlib
import hashlib
import io
import json
from pathlib import Path
from unittest.mock import patch
import tempfile
import subprocess
import sys
import unittest
import wave

from asset_library import Catalog, main
from scripts import free_audio_library as free
from scripts.tests.test_free_audio_library import page


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='asset-library-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.path = self.root / 'tone.wav'
        with wave.open(str(self.path), 'wb') as out:
            out.setparams((1, 2, 8000, 0, 'NONE', 'not compressed'))
            out.writeframes(b'\0\0' * 8000)
        self.record = dict(path='tone.wav', category='sound_effect', subcategory='footsteps',
                           name='Footsteps walking metal floor', tags=['metal', 'walking'],
                           keywords=['footsteps'], source='synthetic fixture',
                           license='unknown', attribution='', scene_types=['industrial'])

    def ingest(self, catalog, **changes):
        return catalog.ingest({'assets': [dict(self.record, **changes)]})

    def trusted(self):
        data = self.path.read_bytes()
        value = page()
        info = value['imageinfo'][0]
        value['title'] = 'File:Tone.wav'
        info.update(url='https://upload.wikimedia.org/wikipedia/commons/a/ab/Tone.wav',
                    descriptionurl='https://commons.wikimedia.org/wiki/File:Tone.wav',
                    size=len(data), sha1=hashlib.sha1(data).hexdigest(), mime='audio/wav',
                    metadata=[{'name': 'length', 'value': '1'}])
        item = free.normalize(value, 'footsteps')
        item['tags'] = ['metal', 'walking']
        saved = free.cache(item, self.root / 'cache', lambda url: data)
        record = dict(self.record, path=str(Path(saved['path']).relative_to(self.root)))
        catalog = Catalog(self.root, trusted_audio_root=self.root / 'cache')
        catalog.ingest({'assets': [record]})
        return catalog, saved

    def test_manual_inventory_roundtrip_is_quarantined_and_hash_identified(self):
        catalog = Catalog(self.root)
        ids = self.ingest(catalog)
        document = catalog.document()
        self.assertEqual(ids, ['sha256:' + hashlib.sha256(self.path.read_bytes()).hexdigest()])
        asset = document['assets'][0]
        self.assertEqual(asset['validation'], {'license': 'unverified', 'technical': 'valid_wav',
                                             'compatibility': 'unknown'})
        self.assertEqual((asset['format'], asset['duration'], asset['size']), ('wav', 1.0, 16044))
        self.assertTrue(asset['imported_at'])
        self.assertEqual(catalog.search('footsteps'), {'status': 'missing', 'assets': []})
        destination = self.root / 'catalog.json'
        catalog.save(destination)
        restored = Catalog.from_file(destination, self.root)
        self.assertEqual(restored.document(), document)
        document['assets'].clear()
        self.assertEqual(len(catalog.document()['assets']), 1)

    def test_claims_and_unknown_fields_cannot_approve(self):
        catalog = Catalog(self.root)
        for changes in [dict(approved=True), dict(validation={'license': 'approved'}),
                        dict(tags='metal'), dict(category='executable'), dict(source=''),
                        dict(performance_cost=-1), dict(name='x\nsecret')]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.ingest(catalog, **changes)
            self.assertEqual(catalog.document(), {'assets': []})
        self.ingest(catalog, license='CC0-1.0', source='https://commons.wikimedia.org/wiki/File:Tone.wav')
        self.assertEqual(catalog.search('footsteps')['status'], 'missing')

    def test_transactional_duplicates_and_digest_consistency(self):
        catalog = Catalog(self.root)
        self.ingest(catalog)
        before = catalog.document()
        self.assertEqual(self.ingest(catalog), [before['assets'][0]['id']])
        copy = self.root / 'copy.wav'
        copy.write_bytes(self.path.read_bytes())
        self.assertEqual(self.ingest(catalog, path='copy.wav'), [before['assets'][0]['id']])
        for changes in [dict(name='conflicting metadata'), dict(sha256='0' * 64)]:
            with self.assertRaises(ValueError):
                self.ingest(catalog, **changes)
            self.assertEqual(catalog.document(), before)
        with self.assertRaises(ValueError):
            catalog.ingest({'assets': [dict(self.record), dict(self.record, path='../escape.wav')]})
        self.assertEqual(catalog.document(), before)
        self.path.write_bytes(b'corrupt')
        self.assertEqual(catalog.search('footsteps')['assets'], [])

    def test_paths_sizes_archives_and_symlinks_rejected_without_mutation(self):
        catalog = Catalog(self.root)
        (self.root / 'link.wav').symlink_to(self.path)
        (self.root / 'alias').symlink_to(self.root, target_is_directory=True)
        (self.root / 'bad.zip').write_bytes(b'PK\x03\x04')
        (self.root / 'disguised.wav').write_bytes(b'PK\x03\x04fake')
        (self.root / 'empty.wav').write_bytes(b'')
        for path in ['../tone.wav', str(self.path), 'link.wav', 'alias/tone.wav',
                     'bad.zip', 'disguised.wav', 'empty.wav', 'missing.wav', 'cache', 'x\\tone.wav']:
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.ingest(catalog, path=path)
            self.assertEqual(catalog.document(), {'assets': []})
        with (self.root / 'large.wav').open('wb') as out:
            out.truncate(25 * 1024 * 1024 + 1)
        with self.assertRaises(ValueError):
            self.ingest(catalog, path='large.wav')

    def test_verified_receipt_local_search_and_tamper_fail_closed(self):
        catalog, saved = self.trusted()
        result = catalog.search('Find footsteps suitable for a character walking on a metal floor')
        self.assertEqual(result['status'], 'available')
        self.assertEqual(result['assets'][0]['validation']['license'], 'verified_commons_receipt')
        self.assertEqual(catalog.search('concrete material abandoned industrial building')['status'], 'missing')
        self.assertEqual(catalog.search('footsteps', category='animation')['status'], 'missing')
        receipt = Path(saved['path'] + '.json')
        old = receipt.read_bytes()
        receipt.write_text('{}')
        self.assertEqual(catalog.search('footsteps')['status'], 'missing')
        receipt.write_bytes(old)
        Path(saved['path']).write_bytes(b'corrupt')
        self.assertEqual(catalog.search('footsteps')['status'], 'missing')

    def test_s5_queries_are_explicit_missing_without_verified_resources(self):
        catalog = Catalog(self.root)
        self.ingest(catalog)
        for query in ['footsteps walking metal floor', 'quiet suspense music mysterious abandoned station',
                      'compatible animation mannequin turning toward computer',
                      'concrete material abandoned industrial building']:
            self.assertEqual(catalog.search(query), {'status': 'missing', 'assets': []})

    def test_animation_unknown_not_success_and_no_blender_execution(self):
        (self.root / 'turn.fbx').write_bytes(b'Kaydara FBX Binary  \x00\x1a\x00' + b'fixture')
        catalog = Catalog(self.root)
        self.ingest(catalog, path='turn.fbx', category='animation', compatibility={'rig': 'mannequin'})
        self.assertEqual(catalog.document()['assets'][0]['validation']['compatibility'], 'unknown')
        self.assertEqual(catalog.search('turn mannequin')['status'], 'missing')

    def test_public_inspection_uses_hash_bound_animation_evidence_only(self):
        path = self.root / 'turn.fbx'
        path.write_bytes(b'Kaydara FBX Binary  \x00\x1a\x00fixture')
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        evidence = self.root / 'animation.json'
        clip = dict(source={'sha256': digest}, skeleton={'bones': 65},
                    compatibility={'names_and_parents_match': True, 'evaluated': {'finite': True}},
                    duration={'fps': 30, 'playback_seconds': 1}, motion={'hips_classification': 'translating'})
        evidence.write_text(json.dumps({'clips': [clip]}))
        catalog = Catalog(self.root, animation_catalog=evidence)
        identity = self.ingest(catalog, path='turn.fbx', category='animation')[0]
        result = catalog.inspect(identity)
        self.assertEqual(result['validation']['compatibility'], 'catalog_evaluated_not_retarget_proof')
        self.assertEqual(result['validation']['license'], 'unverified')
        self.assertEqual(result['compatibility']['duration']['fps'], 30)
        clip['source']['sha256'] = '0' * 64
        evidence.write_text(json.dumps({'clips': [clip]}))
        self.assertEqual(catalog.inspect(identity)['validation']['compatibility'], 'unknown')
        self.assertEqual(catalog.search('footsteps')['status'], 'missing')

    def test_ranking_is_relevance_then_cost_and_deterministic_with_scene_filter(self):
        catalog, first = self.trusted()
        # A second independently checked synthetic receipt with distinct valid WAV bytes.
        item = dict(first['candidate'])
        data = bytearray(self.path.read_bytes())
        data[-1] = 1
        item['id'] = '43'
        item['title'] = 'File:Other.wav'
        import copy
        item['evidence'] = copy.deepcopy(item['evidence'])
        page_value = item['evidence']['page']
        page_value['pageid'] = 43
        page_value['title'] = 'File:Other.wav'
        page_value['imageinfo'][0]['sha1'] = hashlib.sha1(data).hexdigest()
        item = free.normalize(page_value, 'footsteps')
        saved = free.cache(item, self.root / 'cache', lambda url: bytes(data))
        record = dict(self.record, path=str(Path(saved['path']).relative_to(self.root)), performance_cost=.9)
        catalog.ingest({'assets': [record]})
        results = catalog.search('footsteps metal walking', scene_types=['industrial'])
        self.assertEqual([a['performance_cost'] for a in results['assets']], [0, .9])
        self.assertEqual(results, catalog.search('footsteps metal walking', scene_types=['industrial']))
        self.assertEqual(catalog.search('footsteps', scene_types=['forest'])['status'], 'missing')
        self.assertEqual(len(catalog.search('footsteps', limit=1)['assets']), 1)

    def test_disguised_executables_and_unsupported_headers_are_rejected(self):
        catalog = Catalog(self.root)
        for payload in [b'#!/bin/sh\necho unsafe', b'MZbinary', b'\x7fELF', b'not an image',
                        b'\0' * 257 + b'ustar' + b'\0' * 100]:
            (self.root / 'texture.png').write_bytes(payload)
            with self.assertRaises(ValueError):
                self.ingest(catalog, path='texture.png', category='material')
            self.assertEqual(catalog.document(), {'assets': []})

    def test_music_intake_rejects_before_media_reads_and_preserves_catalog(self):
        catalog, _ = self.trusted()
        before = catalog.document()
        for category in ['music', 'background_music']:
            with patch('asset_library.read_bytes', return_value=self.path.read_bytes()) as read:
                with self.assertRaises(ValueError):
                    self.ingest(catalog, category=category)
                read.assert_not_called()
            self.assertEqual(catalog.document(), before)
        for changes in [dict(subcategory='music'), dict(tags=['musical']),
                        dict(name='Quiet soundtrack')]:
            with patch('asset_library.read_bytes') as read:
                with self.assertRaises(ValueError):
                    self.ingest(catalog, **changes)
                read.assert_not_called()
            self.assertEqual(catalog.document(), before)
        destination = self.root / 'catalog.json'
        catalog.save(destination)
        stored = destination.read_bytes()
        manifest = self.root / 'music.json'
        manifest.write_text(json.dumps({'assets': [dict(self.record, category='music')]}))
        self.assertEqual(self.cli('--root', str(self.root), '--catalog', str(destination),
                                  'import', str(manifest)),
                         (2, '', 'error: invalid catalog request\n'))
        self.assertEqual(destination.read_bytes(), stored)

    def test_music_query_cannot_recommend_verified_effects(self):
        catalog, _ = self.trusted()
        for query in ['music footsteps walking metal floor', 'musical footsteps',
                      'background_music metal walking', 'soundtrack walking metal']:
            self.assertEqual(catalog.search(query), dict(status='missing', assets=[]))

    def test_cli_module_help(self):
        result = subprocess.run([sys.executable, '-B', '-m', 'asset_library', '--help'],
                                capture_output=True, text=True, timeout=5)
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        self.assertIn('quarantined', result.stdout)
        self.assertIn('--trusted-audio-root', result.stdout)

    def cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_cli_exact_outputs_and_rejection_preserves_catalog(self):
        path = self.root / 'catalog.json'
        manifest = self.root / 'manual.json'
        manifest.write_text(json.dumps({'assets': [self.record]}))
        args = ['--root', str(self.root), '--catalog', str(path)]
        ids = ['sha256:' + hashlib.sha256(self.path.read_bytes()).hexdigest()]
        self.assertEqual(self.cli(*args, 'import', str(manifest)),
                         (0, json.dumps({'status': 'registered', 'ids': ids}, sort_keys=True) + '\n', ''))
        before = path.read_bytes()
        self.assertEqual(self.cli(*args, 'search', 'footsteps'),
                         (3, '{"assets": [], "status": "missing"}\n', ''))
        manifest.write_text('{"assets":[{"approved":true}]}')
        self.assertEqual(self.cli(*args, 'import', str(manifest)),
                         (2, '', 'error: invalid catalog request\n'))
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(self.cli(*args, 'search', 'x', '--limit', '0'),
                         (2, '', 'error: invalid catalog request\n'))


if __name__ == '__main__':
    unittest.main()
