import hashlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from production_engine.render_cache import RenderCache, file_sha256, shot_fingerprint


ASSET = hashlib.sha256(b"asset").hexdigest()
OTHER = hashlib.sha256(b"edit").hexdigest()


def fingerprint(**overrides):
    fields = dict(start_frame=1, end_frame=1, inputs={"renderer": {"fps": 24, "alpha": True}},
                  dependencies={"scene": ASSET, "texture": OTHER})
    return shot_fingerprint(**(fields | overrides))


class FingerprintTests(unittest.TestCase):
    def test_canonical_and_sensitive_to_render_identity(self):
        original = fingerprint()
        self.assertRegex(original, r"\A[0-9a-f]{64}\Z")
        self.assertEqual(original, fingerprint(inputs={"renderer": {"alpha": True, "fps": 24}},
                                               dependencies={"texture": OTHER, "scene": ASSET}))
        for change in (
            {"start_frame": 2, "end_frame": 2}, {"end_frame": 2},
            {"inputs": {"renderer": {"fps": 25, "alpha": True}}},
            {"dependencies": {"scene": OTHER, "texture": OTHER}},
            {"dependencies": {"project": ASSET, "texture": OTHER}},
            {"dependencies": {"scene": ASSET}},
        ):
            with self.subTest(change=change):
                self.assertNotEqual(original, fingerprint(**change))
        self.assertNotEqual(fingerprint(inputs=[1, 2]), fingerprint(inputs=[2, 1]))
        self.assertRegex(fingerprint(inputs=None, dependencies={}), r"\A[0-9a-f]{64}\Z")

    def test_unknown_dependencies_bypass_but_do_not_mask_invalid_identity(self):
        self.assertIsNone(fingerprint(dependencies=None))
        self.assertIsNone(fingerprint(dependencies={"a": None, "scene": ASSET}))
        for fields in ({"start_frame": 0, "dependencies": None},
                       {"dependencies": {"unknown": None, "bad": "short"}}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                fingerprint(**fields)

    def test_malformed_identity_is_not_coerced(self):
        cycle = []
        cycle.append(cycle)
        for fields in (
            {"start_frame": True}, {"start_frame": -1}, {"end_frame": 1.0},
            {"end_frame": "1"}, {"start_frame": 2}, {"inputs": {1: True}},
            {"inputs": (1, 2)}, {"inputs": [float("nan")]}, {"inputs": float("inf")},
            {"inputs": cycle}, {"inputs": "\ud800"}, {"dependencies": []},
            {"dependencies": {"": ASSET}}, {"dependencies": {1: ASSET}},
            {"dependencies": {"scene": ASSET.upper()}},
            {"dependencies": {"scene": ASSET + "\n"}}, {"dependencies": {"scene": 1}},
        ):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                fingerprint(**fields)


class CacheTests(unittest.TestCase):
    def setUp(self):
        scratch = self.enterContext(tempfile.TemporaryDirectory())
        self.directory = Path(scratch).resolve()
        self.root = self.directory / "nested" / "cache"
        self.cache = RenderCache(self.root)
        self.media = (b"synthetic opaque shot\x00\xff" * 60_000) + b"end"
        self.source = self.directory / "original.media"
        self.source.write_bytes(self.media)
        self.destination = self.directory / "restore.media"
        self.key = hashlib.sha256(b"synthetic shot identity").hexdigest()
        self.digest = hashlib.sha256(self.media).hexdigest()
        # The documented on-disk v1 layout is the fault-injection surface.
        self.index = self.root / "shots" / f"{self.key}.json"
        self.blob = self.root / "blobs" / self.digest

    def test_file_sha256_hashes_the_complete_artifact(self):
        self.assertEqual(file_sha256(self.source), self.digest)

    def test_round_trip_and_deduplicate_without_aliasing(self):
        self.assertFalse(self.cache.restore(self.key, self.destination))
        self.assertFalse(self.root.exists())
        self.assertEqual(self.cache.store(self.key, self.source), self.digest)
        another = fingerprint(end_frame=2)
        self.assertEqual(self.cache.store(another, self.source), self.digest)
        self.assertEqual(list(self.blob.parent.iterdir()), [self.blob])
        self.source.write_bytes(b"edited source")
        self.assertTrue(RenderCache(self.root).restore(self.key, self.destination))
        self.assertEqual(self.destination.read_bytes(), self.media)
        self.destination.write_bytes(b"edited destination")
        self.assertFalse(self.cache.restore(self.key, self.destination))
        self.assertEqual(self.destination.read_bytes(), b"edited destination")
        second = self.directory / "second.media"
        self.assertTrue(self.cache.restore(another, second))
        self.assertEqual(second.read_bytes(), self.media)

    def test_unknown_and_malformed_keys_never_access_storage(self):
        self.assertFalse(self.cache.restore(None, self.destination))
        with self.assertRaises(ValueError):
            self.cache.store(None, self.source)
        for value in ("../" + ASSET, ASSET.upper(), ASSET + "\n", True):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    self.cache.restore(value, self.destination)
                with self.assertRaises(ValueError):
                    self.cache.store(value, self.source)
        self.assertFalse(self.root.exists())
        self.assertFalse(self.destination.exists())

    def test_missing_malformed_and_corrupted_entries_miss_and_repopulate(self):
        for damaged in ("missing-index", "missing-blob", "malformed", "duplicate", "unknown-version",
                        "wrong-shot", "oversized", "truncated", "same-length", "misdirected"):
            with self.subTest(damaged=damaged):
                self.cache.store(self.key, self.source)
                if damaged == "missing-index":
                    self.index.unlink()
                elif damaged == "missing-blob":
                    self.blob.unlink()
                elif damaged == "malformed":
                    self.index.write_bytes(b"not JSON")
                elif damaged == "duplicate":
                    self.index.write_bytes(b'{"version":1,' + self.index.read_bytes()[1:])
                elif damaged == "unknown-version":
                    self.index.write_bytes(self.index.read_bytes().replace(b'"version":1', b'"version":2'))
                elif damaged == "wrong-shot":
                    self.index.write_bytes(self.index.read_bytes().replace(self.key.encode(), ASSET.encode()))
                elif damaged == "oversized":
                    self.index.write_bytes(b" " * 8192)
                elif damaged == "truncated":
                    self.blob.write_bytes(self.media[:-1])
                elif damaged == "same-length":
                    self.blob.write_bytes(b"!" + self.media[1:])
                else:
                    other_source = self.directory / "other-source.media"
                    other_source.write_bytes(b"unrelated render")
                    other_digest = self.cache.store(fingerprint(end_frame=2), other_source)
                    self.index.write_bytes(self.index.read_bytes().replace(self.digest.encode(), other_digest.encode()))
                self.assertFalse(self.cache.restore(self.key, self.destination))
                self.assertFalse(os.path.lexists(self.destination))
                self.assertEqual(self.cache.store(self.key, self.source), self.digest)
                self.assertTrue(self.cache.restore(self.key, self.destination))
                self.assertEqual(self.destination.read_bytes(), self.media)
                self.destination.unlink()

    def test_refuses_symlink_and_nonregular_entries_in_both_directions(self):
        for member in ("index", "blob"):
            for kind in ("symlink", "fifo", "directory"):
                with self.subTest(member=member, kind=kind):
                    self.cache.store(self.key, self.source)
                    path = getattr(self, member)
                    path.unlink()
                    if kind == "symlink":
                        path.symlink_to(self.source)
                    elif kind == "fifo":
                        os.mkfifo(path)
                    else:
                        path.mkdir()
                    self.assertFalse(self.cache.restore(self.key, self.destination))
                    self.assertFalse(os.path.lexists(self.destination))
                    with self.assertRaises(ValueError):
                        self.cache.store(self.key, self.source)
                    self.assertEqual(self.source.read_bytes(), self.media)
                    if kind == "directory":
                        path.rmdir()
                    else:
                        path.unlink()

    def test_refuses_symlink_roots_directories_sources_and_destinations(self):
        alias = self.directory / "alias"
        alias.symlink_to(self.directory, target_is_directory=True)
        for unsafe_root in (alias, alias / "untouched", self.source):
            with self.subTest(root=unsafe_root):
                unsafe = RenderCache(unsafe_root)
                self.assertFalse(unsafe.restore(self.key, self.destination))
                with self.assertRaises(ValueError):
                    unsafe.store(self.key, self.source)
        self.assertFalse((self.directory / "untouched").exists())
        self.root.mkdir(parents=True)
        for namespace in ("shots", "blobs"):
            linked = self.root / namespace
            linked.symlink_to(self.directory, target_is_directory=True)
            self.assertFalse(self.cache.restore(self.key, self.destination))
            with self.assertRaises(ValueError):
                self.cache.store(self.key, self.source)
            linked.unlink()
        linked_source = self.directory / "source-link"
        linked_source.symlink_to(self.source)
        for unsafe_source in (linked_source, self.directory, alias / self.source.name):
            with self.subTest(source=unsafe_source):
                with self.assertRaises(ValueError):
                    file_sha256(unsafe_source)
                with self.assertRaises(ValueError):
                    self.cache.store(self.key, unsafe_source)
        self.cache.store(self.key, self.source)
        self.destination.symlink_to(self.directory / "absent")
        self.assertFalse(self.cache.restore(self.key, self.destination))
        self.assertTrue(self.destination.is_symlink())
        self.assertFalse(self.destination.exists())
        with self.assertRaises(ValueError):
            self.cache.restore(self.key, alias / "other.media")
        self.assertFalse((self.directory / "other.media").exists())
        self.assertEqual(self.source.read_bytes(), self.media)

    def test_store_accepts_a_concurrently_repaired_regular_blob(self):
        initial = fingerprint()
        changed = fingerprint(end_frame=2)
        self.cache.store(initial, self.source)
        self.blob.write_bytes(b"damaged blob")
        replacement = self.blob.with_name("synthetic-repair")
        replacement.write_bytes(self.media)
        open_file = os.open
        repairs = []

        def repair_before_open(name, flags, *args, **kwargs):
            if name == self.digest and not repairs:
                os.replace(replacement, self.blob)
                repairs.append(True)
            return open_file(name, flags, *args, **kwargs)

        with patch("production_engine.render_cache.os.open", side_effect=repair_before_open):
            self.assertEqual(self.cache.store(changed, self.source), self.digest)
        self.assertEqual(repairs, [True])
        self.assertEqual(list(self.blob.parent.iterdir()), [self.blob])
        self.assertTrue(self.cache.restore(initial, self.destination))
        self.assertEqual(self.destination.read_bytes(), self.media)
        other = self.directory / "restored-after-repair.media"
        self.assertTrue(self.cache.restore(changed, other))
        self.assertEqual(other.read_bytes(), self.media)

    def test_interrupted_manifest_publication_leaves_previous_mapping(self):
        self.cache.store(self.key, self.source)
        self.source.write_bytes(b"replacement render")
        replace = os.replace

        def interrupt(source, destination, **kwargs):
            if destination == self.index.name:
                raise OSError("synthetic interruption")
            return replace(source, destination, **kwargs)

        with patch("production_engine.render_cache.os.replace", side_effect=interrupt):
            with self.assertRaisesRegex(OSError, "synthetic interruption"):
                self.cache.store(self.key, self.source)
        self.assertTrue(self.cache.restore(self.key, self.destination))
        self.assertEqual(self.destination.read_bytes(), self.media)
        self.assertEqual(list(self.index.parent.iterdir()), [self.index])

    def test_restore_never_overwrites_destination_created_during_publication(self):
        self.cache.store(self.key, self.source)
        link = os.link

        def collision(source, destination, **kwargs):
            self.destination.write_bytes(b"user output")
            return link(source, destination, **kwargs)

        with patch("production_engine.render_cache.os.link", side_effect=collision) as publish:
            self.assertFalse(self.cache.restore(self.key, self.destination))
        publish.assert_called_once()
        self.assertEqual(self.destination.read_bytes(), b"user output")
        self.assertEqual(set(self.directory.iterdir()), {self.source, self.destination, self.root.parent})


if __name__ == "__main__":
    unittest.main()
