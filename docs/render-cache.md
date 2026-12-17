# Per-shot render cache

`production_engine.render_cache` stores one opaque rendered artifact per shot. It
is standalone: it does not discover dependencies, render shots, or assemble
output, and it does not change the existing pipeline.

## Identity and clean-render fallback

- `shot_fingerprint(*, start_frame, end_frame, inputs, dependencies)` returns a
  lowercase SHA-256 string. Frame bounds are positive integers in inclusive
  order (one-frame shots are valid; booleans are not frame numbers).
- Supply normalized JSON values for `inputs`: objects with string keys,
  arrays (lists), strings, finite numbers, booleans, and null. Object and
  dependency-map order do not matter; array order and the supplied string
  values do. The versioned shot manifest is hashed as compact, key-sorted
  UTF-8 JSON. Values such as tuples, non-string object keys, and non-finite
  numbers are rejected rather than coerced.
- Supply a dependency mapping from nonempty role strings to lowercase SHA-256
  strings. Changes to a role name or digest change the identity. An empty map
  asserts that there are no dependencies; `None` for the whole map or any
  digest means a dependency is unknown and yields **no** fingerprint. Invalid
  identity data raises `ValueError` even when some dependencies are unknown.
- `file_sha256(path)` hashes a regular file in 1 MiB chunks. Hash stable inputs:
  this helper does not snapshot a file or guarantee it stays unchanged through
  rendering.

The caller must supply the timebase, renderer/tool identity, local render inputs,
and every dependency that can affect the shot, including shared dependencies.
The cache cannot verify discovery completeness or infer isolation from a Blender
project. If the dependency set is uncertain, bypass reuse and do a clean render.
If `restore` returns `False` and the requested output path is free, clean-render
instead of trying to use cached bytes. A miss does not give permission to
replace an output that already exists. Store a fresh render only when there is
an authoritative fingerprint.

## Storage and recovery

- `RenderCache(root).store(fingerprint, source)` copies the stable source into
  the cache and returns the content SHA-256. Missing or damaged regular cache
  objects can be repopulated by another store. `store(None, ...)` and malformed
  fingerprints raise `ValueError` before filesystem access.
- `RenderCache(root).restore(fingerprint, destination)` returns `True` only
  after it verifies the copied bytes and publishes a new file. It returns
  `False` for no fingerprint, a cache miss (including corrupt or unsafe cache
  entries), or an occupied destination. It never removes or replaces an
  existing destination. Restores are independent copies, not links to cached
  content. The destination parent must already exist; unsupported paths and
  operational I/O errors such as permission or disk-space failures can raise.
- The v1 layout is `shots/<fingerprint>.json` for small canonical records
  (version, fingerprint, content digest, and record checksum) and
  `blobs/<content-sha256>` for deduplicated bytes. The checksum detects accidental
  record changes, not malicious writes. Reads bound metadata to 1 KiB and stream
  blob bytes. A store publishes the blob before atomically replacing the shot
  record. A restore uses a same-directory temporary file and an atomic
  no-replace link to publish the verified copy. The content file is flushed
  before publication; there is no guarantee of persistence across power loss.

Use a dedicated, caller-controlled root and keep unrelated data and outputs
outside it. This is local POSIX storage; it requires support for directory
relative operations and hard links in the destination directory. Symlinks in
path components and nonregular cache files are not followed; use real paths
(e.g. resolve a trusted system temp-directory alias before passing it in).
Store refuses an unsafe cache path rather than replacing it. Do not share this
root with untrusted writers or rearrange its directories during use. A crash or
superseded shot record can leave unreferenced files. There is no automatic prune.
