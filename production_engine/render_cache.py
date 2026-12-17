"""Standalone per-shot render identities and verified artifact storage."""

from collections.abc import Mapping
from contextlib import ExitStack, contextmanager, suppress
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import stat
from uuid import uuid4


_IDENTITY_VERSION = 1
_RECORD_VERSION = 1
_DIGEST = re.compile(r"[0-9a-f]{64}")
_CHUNK_SIZE = 1024 * 1024
_RECORD_MAX = 1024
_DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


class _UnsafePath(ValueError):
    pass


def _is_digest(value):
    return type(value) is str and _DIGEST.fullmatch(value) is not None


def _validate_json(value):
    kind = type(value)
    if kind is dict:
        for key, item in value.items():
            if type(key) is not str:
                raise ValueError("render input keys must be strings")
            _validate_json(item)
    elif kind is list:
        for item in value:
            _validate_json(item)
    elif value is not None and kind not in (str, bool, int, float):
        raise ValueError("render inputs must contain only JSON-compatible values")


def _canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False).encode("utf-8")


def shot_fingerprint(*, start_frame: int, end_frame: int, inputs,
                     dependencies: Mapping[str, str | None] | None) -> str | None:
    """Hash an inclusive frame interval and its complete, caller-supplied manifest."""
    if type(start_frame) is not int or type(end_frame) is not int or not 1 <= start_frame <= end_frame:
        raise ValueError("frame bounds must be positive integers in inclusive order")

    manifest = None
    if dependencies is not None:
        if not isinstance(dependencies, Mapping):
            raise ValueError("dependencies must map role names to SHA-256 digests or None")
        manifest = {}
        for role, digest in dependencies.items():
            if type(role) is not str or not role or (digest is not None and not _is_digest(digest)):
                raise ValueError("dependency roles must be nonempty strings and digests lowercase SHA-256 or None")
            manifest[role] = digest
    try:
        _validate_json(inputs)
        canonical = _canonical_json({"kind": "scenovyr-shot", "version": _IDENTITY_VERSION,
                                     "start_frame": start_frame, "end_frame": end_frame,
                                     "inputs": inputs, "dependencies": manifest})
    except (UnicodeError, RecursionError) as exc:
        raise ValueError("render identity must be acyclic and valid UTF-8 JSON") from exc
    if manifest is None or None in manifest.values():
        return None
    return hashlib.sha256(canonical).hexdigest()


def _open_directory(name, parent, create):
    if create:
        with suppress(FileExistsError):
            os.mkdir(name, mode=0o700, dir_fd=parent)
    try:
        return os.open(name, _DIRECTORY_FLAGS, dir_fd=parent)
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENOTDIR):
            raise _UnsafePath(f"not a non-symlink directory: {name}") from exc
        raise


@contextmanager
def _directory(path, *, create=False):
    # Walk from the anchor with directory descriptors; never follow an ancestor symlink.
    fd = os.open(path.anchor, _DIRECTORY_FLAGS)
    try:
        for part in path.parts[1:]:
            child = _open_directory(part, fd, create)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


@contextmanager
def _subdirectory(parent, name, *, create=False):
    fd = _open_directory(name, parent, create)
    try:
        yield fd
    finally:
        os.close(fd)


def _regular_stat(directory, name):
    info = os.stat(name, dir_fd=directory, follow_symlinks=False)
    if not stat.S_ISREG(info.st_mode):
        raise _UnsafePath(f"not a non-symlink regular file: {name}")
    return info


@contextmanager
def _regular_file(directory, name, *, allow_replaced_blob=False):
    before = _regular_stat(directory, name)
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise _UnsafePath(f"refusing symlink: {name}") from exc
        raise
    try:
        after = os.fstat(fd)
        if not stat.S_ISREG(after.st_mode) or (
            not allow_replaced_blob and not os.path.samestat(before, after)
        ):
            raise _UnsafePath(f"file changed during open: {name}")
        with open(fd, "rb", closefd=False) as stream:
            yield stream
    finally:
        os.close(fd)


@contextmanager
def _source_file(path):
    path = Path(path).absolute()
    with _directory(path.parent) as directory, _regular_file(directory, path.name or ".") as source:
        yield source


def _hash_stream(source, copy_to=None):
    digest = hashlib.sha256()
    while chunk := source.read(_CHUNK_SIZE):
        digest.update(chunk)
        if copy_to is not None:
            copy_to.write(chunk)
    return digest.hexdigest()


def file_sha256(path) -> str:
    """Return the SHA-256 of a regular file, reading at most 1 MiB at a time."""
    with _source_file(path) as source:
        return _hash_stream(source)


@contextmanager
def _temporary(directory):
    # The temporary name and published name live on the same filesystem.
    name = f".render-cache-{uuid4().hex}.tmp"
    fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=directory)
    try:
        with open(fd, "wb", closefd=False) as stream:
            yield name, stream
    finally:
        os.close(fd)
        with suppress(FileNotFoundError):
            os.unlink(name, dir_fd=directory)


def _finish(stream):
    stream.flush()
    os.fsync(stream.fileno())


def _replace_regular(directory, temporary, name):
    with suppress(FileNotFoundError):
        _regular_stat(directory, name)
    os.replace(temporary, name, src_dir_fd=directory, dst_dir_fd=directory)


def _record(fingerprint, digest):
    entry = {"version": _RECORD_VERSION, "fingerprint": fingerprint, "content_sha256": digest}
    entry["record_sha256"] = hashlib.sha256(_canonical_json(entry)).hexdigest()
    return _canonical_json(entry)


def _read_record(shots, fingerprint):
    with _regular_file(shots, f"{fingerprint}.json") as source:
        encoded = source.read(_RECORD_MAX + 1)
    if len(encoded) > _RECORD_MAX:
        return None
    try:
        entry = json.loads(encoded)
    except (ValueError, RecursionError):
        return None
    digest = entry.get("content_sha256") if isinstance(entry, dict) else None
    # Comparing the complete canonical record also rejects unknown fields, versions,
    # duplicate keys, a record copied from another shot, and checksum mismatches.
    if _is_digest(digest) and encoded == _record(fingerprint, digest):
        return digest
    return None


def _store_blob(directory, source):
    with _temporary(directory) as (temporary, stream):
        digest = _hash_stream(source, stream)
        try:
            # Concurrent repair can replace the inode between stat and open.
            # The descriptor must still be regular and its bytes must match the digest.
            with _regular_file(directory, digest, allow_replaced_blob=True) as existing:
                if _hash_stream(existing) == digest:
                    return digest
        except FileNotFoundError:
            pass
        _finish(stream)
        _replace_regular(directory, temporary, digest)
        return digest


class RenderCache:
    """Verified content storage under a dedicated, caller-controlled POSIX root."""

    def __init__(self, root):
        self._root = Path(root).absolute()

    def validate_root(self) -> None:
        """Reject an unsafe root or ancestor without creating a missing root."""
        with suppress(FileNotFoundError), _directory(self._root):
            pass

    def store(self, fingerprint: str, source) -> str:
        """Publish a copy and its shot record, returning the content SHA-256."""
        if not _is_digest(fingerprint):
            raise ValueError("fingerprint must be a lowercase SHA-256 digest")
        name = f"{fingerprint}.json"
        with _source_file(source) as media, _directory(self._root, create=True) as root:
            with _subdirectory(root, "shots", create=True) as shots:
                with suppress(FileNotFoundError):
                    _regular_stat(shots, name)
                with _subdirectory(root, "blobs", create=True) as blobs:
                    digest = _store_blob(blobs, media)
                with _temporary(shots) as (temporary, index):
                    index.write(_record(fingerprint, digest))
                    _finish(index)
                    _replace_regular(shots, temporary, name)
        return digest

    def restore(self, fingerprint: str | None, destination) -> bool:
        """Copy verified bytes to a new name, or return False without changing it."""
        if fingerprint is None:
            return False
        if not _is_digest(fingerprint):
            raise ValueError("fingerprint must be a lowercase SHA-256 digest")
        with ExitStack() as stack:
            try:
                root = stack.enter_context(_directory(self._root))
                with _subdirectory(root, "shots") as shots:
                    digest = _read_record(shots, fingerprint)
                if digest is None:
                    return False
                blobs = stack.enter_context(_subdirectory(root, "blobs"))
                source = stack.enter_context(_regular_file(blobs, digest))
            except (FileNotFoundError, _UnsafePath):
                return False
            return _restore_copy(source, digest, Path(destination).absolute())


def _restore_copy(source, digest, destination):
    name = destination.name or "."
    with _directory(destination.parent) as directory:
        try:
            os.stat(name, dir_fd=directory, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            return False
        with _temporary(directory) as (temporary, stream):
            if _hash_stream(source, stream) != digest:
                return False
            _finish(stream)
            try:
                # Publish the fresh copy, not a link to the cached blob. Unlike
                # rename, link cannot replace an output created by another writer.
                os.link(temporary, name, src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False)
            except FileExistsError:
                return False
            return True
