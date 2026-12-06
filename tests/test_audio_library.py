import json
import math
from pathlib import Path
import struct
import tempfile
import unittest
import wave

from cinematic_audio.library import AssetLibrary, UsePolicy


def asset(root, asset_id="tone", category="environmental", tags=None, **changes):
    path = root / (asset_id + ".wav")
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(8000)
        handle.writeframes(b"".join(struct.pack("<h", int(1000 * math.sin(2 * math.pi * 440 * i / 8000)))
                                  for i in range(8000)))
    record = dict(id=asset_id, path=path.name, description="Technical fixture",
                  tags=tags or ["mystery"], duration=1.0, category=category,
                  source="locally generated test fixture", license="CC0-1.0",
                  attribution="", restrictions=[])
    record.update(changes)
    return record


class LibraryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(
            prefix='audio-test-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def library(self, records):
        manifest = self.root / "manifest.json"
        manifest.write_text(json.dumps({"assets": records}))
        return AssetLibrary.from_manifest(manifest)

    def test_empty_production_manifest(self):
        self.assertEqual(AssetLibrary.from_manifest("sound_library/manifest.json").search(), [])

    def test_search_is_sorted_and_resolves_relative_paths(self):
        lib = self.library([asset(self.root, "z"), asset(self.root, "a")])
        self.assertEqual([a["id"] for a in lib.search(category="environmental", tags=["mystery"], query="fixture")], ["a", "z"])
        self.assertEqual(lib.search()[0]["path"], str((self.root / "a.wav").resolve()))
        self.assertEqual(lib.search(tags=["absent"]), [])
        result = lib.search()
        result[0]["tags"].append("mutated")
        self.assertEqual(lib.search(tags=["mutated"]), [])

    def test_music_cannot_be_imported_or_searched(self):
        record = asset(self.root, category='music')
        before = (self.root / 'tone.wav').read_bytes()
        with self.assertRaisesRegex(ValueError, '^unknown category: music$'):
            AssetLibrary([record], base_dir=self.root)
        lib = AssetLibrary([], base_dir=self.root)
        with self.assertRaisesRegex(ValueError, '^unknown category: music$'):
            lib.search(category='music')
        self.assertEqual(lib.search(), [])
        self.assertEqual((self.root / 'tone.wav').read_bytes(), before)

    def test_restrictions_and_license_require_explicit_policy(self):
        record = asset(self.root, license="custom", attribution="Credit author", restrictions=["editorial-only"])
        lib = self.library([record])
        self.assertEqual(lib.search(), [])
        policy = UsePolicy(approved_licenses=("custom",), approved_restrictions=("editorial-only",))
        self.assertEqual(len(lib.search(policy=policy)), 1)
        self.assertEqual(lib.search(policy=UsePolicy(approved_licenses=("custom",))), [])

    def test_missing_files_never_select(self):
        record = asset(self.root, path="absent.wav")
        self.assertEqual(self.library([record]).search(), [])

    def test_strict_metadata_and_unique_ids(self):
        valid = asset(self.root)
        for field in valid:
            record = dict(valid)
            del record[field]
            with self.subTest(missing=field), self.assertRaises(ValueError):
                self.library([record])
        for changes in [dict(duration=float("nan")), dict(duration=0), dict(duration=True),
                        dict(source=""), dict(license=""), dict(tags="mystery"),
                        dict(restrictions=[""]), dict(category="unknown"),
                        dict(license="CC-BY-4.0", attribution=""), dict(path=""),
                        dict(unexpected="field")]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.library([dict(valid, **changes)])
        with self.assertRaises(ValueError):
            self.library([valid, valid])


if __name__ == "__main__":
    unittest.main()
