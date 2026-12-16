# AutoFix: preview and undo a beacon timing repair

The opt-in `quality_engine.autofix` Python API can propose one repair: restore the explicit beacon response cue to frame 95 on owned authored inputs for the locked Phase 17 fixture. It does not edit Blender projects, write files or render. It does not change production approval or [Phase 18 detection](phase18.md).

## Adapter contract

Supply a trusted, deterministic, side-effect-free adapter for your authored format:

- `light_frame(snapshot)` reads the authored cue.
- `set_light_frame(snapshot, frame)` returns new authored bytes differing only in that cue.
- `inspect(snapshot)` derives a validated Phase 17 v1 or v2 report from the supplied bytes. Do not feed the evaluator a patched report in place of regenerating evidence.

The engine compares reported evidence before and after. It cannot authenticate the adapter, inspect unreported properties or prevent a caller from misrepresenting consent. Keep adapter implementations and the approval UI inside the trusted application boundary.

## Approve an exact preview

Call `propose(source_bytes, adapter, expected_frame=95)`. Inspect the proposed diff, source and candidate hashes, affected frames and finding IDs. `None` means no supported fix; it is not a clean bill of health. If the operator approves this exact preview, pass its ID to `apply(source_bytes, proposal, adapter, approved_preview_id=decision_id)`. Otherwise do not call `apply`. The caller, not the API, obtains operator approval. The engine recomputes the proposal and verifies derived evidence, refusing stale inputs, forged or changed previews, unsupported evidence or unrelated reported changes with `ValueError`. `apply` returns a revision containing new bytes; it does not persist them.

`undo(current_bytes, revision)` returns the exact original bytes if the current content matches the revision. It refuses drift rather than overriding later edits. Retain the revision in trusted state for undo; it is an in-memory record, not an authenticated portable receipt.

## Frozen synthetic benchmark

The [independent benchmark](../benchmarks/phase19/README.md) was frozen before opening labels. The first holdout (`8fd0dca4bffb61548e106fd29dc5e35926807d433ec39667a013c8831db57573`) corrected all 12 eligible beacon timing cases and undid all 12 byte-for-byte. All seven controls passed, including stale, unapproved, failed verification and undo drift; zero new blockers or unverified revisions. On one M1 Pro 16 GB run with Python 3.12, the scorer took 2.44 s and peaked at about 622 KB traced Python allocations (not process memory). Calibration and holdout use disjoint synthetic source IDs but share one generator and timeline. These results do not establish real footage or Blender repair performance.
