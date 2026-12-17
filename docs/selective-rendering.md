# Opt-in selective rendering (host API)

Use `production_engine.selective_render` from a host application with its own
trusted render adapter. This API does not invoke Blender, change the producer
CLI or its defaults, or make any preview or production approval decision.
It requires local POSIX storage and FFmpeg on `PATH` with PNG decoding and
`libx264`, MP4, and (for audio) AAC support.

```python
from production_engine.render_cache import RenderCache
from production_engine.selective_render import Shot, render_sequence

shots = [
    Shot(1, 24, {"camera": "wide", "seed": 42}, {"scene": wide_sha256}),
    Shot(25, 48, {"camera": "detail", "seed": 84}, {"scene": detail_sha256}),
]
result = render_sequence(
    shots, fps=24, renderer_id="my-adapter-v3/blender-build/device-settings",
    render_shot=my_isolated_adapter, output="new-preview.mp4",
    audio="aligned-master.wav", cache=RenderCache(".my-render-cache"),
)
print(result.decisions)  # e.g. ('hit', 'rendered'), in timeline order
```

`wide_sha256`, `detail_sha256`, and `my_isolated_adapter` are supplied by the
host. Pass a `RenderCache` instance or a dedicated cache-root path, or omit `cache`
to render every shot. See [Per-shot render cache](render-cache.md) for the input
and digest formats. The timeline must be nonempty with an integer FPS and
ordered, contiguous, inclusive ranges starting at 1. Global frame numbers
must fit six digits (last frame at most 999999).

## Adapter and dependencies

`render_shot(shot, frame_dir)` is synchronous and called in timeline order
only for shots that need rendering. It receives an empty, private directory.
It must leave exactly the requested global PNGs (e.g. `000025.png` through
`000048.png`), with no links, temporary files, nested directories, or unrelated
frames. The runner verifies the sequence and decodes it before using or caching
it. Individual PNGs are limited to 256 MiB and a decoder pixel budget of
33,554,432 pixels. Use a consistent canvas and pixel format across the timeline;
the H.264 output uses yuv420p and pads odd canvas dimensions to even dimensions.
The adapter must not replace its directory, keep writing after return, or change
any shot inputs or dependencies during the invocation. The runner is not a
sandbox for callbacks or arbitrary projects.

Give each affected shot all effective local and shared dependency digests.
Include local render settings and seeds in `inputs`, and identify the adapter,
renderer build, device, and all other shared render settings in `renderer_id`.
The runner includes FPS and the global frame interval in the cache identity.
An empty dependency map is an explicit assertion of no dependencies. Use `None`
for the map or any unknown digest, on **all** potentially affected shots when
scope is unclear. Those shots are rendered without reading or writing cache
entries. The runner cannot infer isolation for arbitrary `.blend` files.
`force_clean=True` renders the entire timeline without accessing the cache.
Otherwise an explicitly configured cache root must be a non-symlink directory
(or a new path below non-symlink directories); an unsafe root is rejected
before rendering. Invalid entries inside a valid cache are handled as misses.

## Audio, publication, and recovery

The runner checks the complete timeline, target and audio paths, and encoders
before calling the adapter. If supplied, `audio` must be a local, already
aligned master; the runner uses its first audio stream and reads it completely
before rendering. The resulting master starts at zero, is resampled to 48 kHz
stereo, and is trimmed or padded with silence to the timeline length (rounded
to an audio sample). Each invocation encodes a fresh H.264 MP4 with AAC if
provided, regardless of cache hits. The picture length is exactly the full
frame count divided by FPS. There is no implicit shortening to the audio.

The output parent must already exist. The runner stages on the same filesystem
in new private directories, processes shots serially with streamed copies and
bounded FFmpeg threading, and assembles from verified staged PNGs. The cache
package contains no member paths to extract. A miss or invalid package uses a
fresh empty render directory; no partial cached frames enter the timeline.
There is no automatic cache pruning or whole-run rollback of verified shots.

Publication happens only after a full decode of the candidate MP4 and an exact
video frame-count check. An atomic hard link fails if the target already exists,
including if another writer creates it during rendering. The runner never
edits an existing output. Callback, media, or mux failures publish nothing;
for recovery, explicitly rerun with a fresh output path. Verified shots written
to the cache before a failure can be reused. Use stable, caller-controlled
paths and reserve sufficient free disk for staged frames, the MP4, and one
shot package at a time (plus temporary cache copies). A process crash can leave
private staging behind; publication is atomic, not a power-loss guarantee.

The cache currently streams copies before checking their digest. An oversized
corrupt blob can fill available disk temporarily. If restore reports `ENOSPC`,
the runner tries a clean render once the cache's failed copy is discarded;
recovery still depends on enough space for the fresh frames and the output.
Other operational I/O failures can surface. Unsafe cache entries T2 refuses
to replace may remain misses on later runs.
