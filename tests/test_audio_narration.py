import json
import tempfile
import unittest
import wave
from pathlib import Path

from cinematic_audio.narration import load_narration


class NarrationTests(unittest.TestCase):
    def test_metadata_and_explicit_segments_are_read_only(self):
        with tempfile.TemporaryDirectory(prefix='.audio-test-',
                                         dir=Path(__file__).resolve().parents[1]) as directory:
            root = Path(directory)
            wav = root / 'narration.wav'
            with wave.open(str(wav), 'wb') as stream:
                stream.setparams((1, 2, 48000, 0, 'NONE', 'not compressed'))
                stream.writeframes(b'\x01\x00' * 48000)
            manifest = root / 'manifest.json'
            original = '{"status":"complete","text":"Español: acción", "audio":{"duration_seconds":1,"sample_rate":48000,"frames":48000}}'.encode()
            manifest.write_bytes(original)
            audio = wav.read_bytes()
            result = load_narration(wav, manifest)
            self.assertEqual(result['metadata'], json.loads(original))
            self.assertEqual(result['intervals'], [[0.0, 1.0]])
            self.assertNotIn('words', result)
            self.assertEqual(load_narration(wav, manifest, segments=[[0.2, 0.8]])['intervals'], [[0.2, 0.8]])
            for segments in ([[0, 2]], [[-1, 0.5]], [[0.8, 0.2]], [[0, float('nan')]], [[False, 0.8]], [['0', 0.8]]):
                with self.assertRaises(ValueError):
                    load_narration(wav, manifest, segments=segments)
            self.assertEqual(wav.read_bytes(), audio)
            self.assertEqual(manifest.read_bytes(), original)

    def test_incomplete_manifest_rejected(self):
        with tempfile.TemporaryDirectory(prefix='.audio-test-',
                                         dir=Path(__file__).resolve().parents[1]) as directory:
            wav = Path(directory) / 'n.wav'
            with wave.open(str(wav), 'wb') as stream:
                stream.setparams((1, 2, 48000, 0, 'NONE', 'not compressed'))
                stream.writeframes(b'\0\0' * 480)
            manifest = Path(directory) / 'manifest.json'
            manifest.write_text('{"status":"pending"}')
            with self.assertRaises(ValueError):
                load_narration(wav, manifest)
