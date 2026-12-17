# Phase 20 independent acceptance: opt-in renderer passed

On the disclosed five-shot Blender fixture, changing only the middle shot reduced **median end-to-end render time by 75.16%**, from **6.284174 s** forced-clean to **1.561156 s** selective, including assembly and audio mux. This exceeds the 30% target for this workload. All five measured pairs matched decoded video, decoded PCM audio, and the inspected stream metadata. Independent synthetic acceptance found **zero stale outputs across ten named edits** against forced-clean references. There was **no meaningful peak memory reduction**.

## Exact scope and reproduction

- Production: `57c4387f01c849eaf1d9fa6f9f2d67703ec73c33`.
- Frozen QA: `b1ba9c8c16b2f8115cc4a37021be2966212c3426`; QA-only FFmpeg 9 compatibility correction: `e48bab5175bc138bf60a6b39eb992a0c2c86a9aa`.
- Clean combined run: `4f2c89b45de91289fe8831ec7ad1b6c990d69ceb`. No production files changed in the QA commits.
- Apple M1 Pro, eight logical CPUs, 16 GiB RAM, arm64 macOS 26.7.3; Python 3.12.16, Blender 5.3.0 (four render threads), FFmpeg/FFprobe 9.0.2. Fixture SHA-256: `c619aa08251b8d3e58281b1021da68dd325952f4cdffdfb9191e8f874be91da5`.

From the clean combined checkout, run serially with exclusive media access:

```bash
export TMPDIR="$(cd "$TMPDIR" && pwd -P)"
/usr/bin/time -p /opt/homebrew/bin/python3.12 -B -m unittest discover -s tests -p test_phase20_acceptance.py -v
/usr/bin/time -p /opt/homebrew/bin/python3.12 -B -m benchmarks.phase20.measure --blender /Applications/Blender.app/Contents/MacOS/Blender --pairs 1
/usr/bin/time -p /opt/homebrew/bin/python3.12 -B -m benchmarks.phase20.measure --blender /Applications/Blender.app/Contents/MacOS/Blender --pairs 5
```

Capture `sysctl vm.swapusage` and `memory_pressure -Q` before and after each real run. The physical temp path matters on macOS: the cache deliberately refuses a symlinked parent such as `/var`.

## Acceptance evidence

Nine tests passed (19.620 s, exit 0), including ten named pixel-changing edits plus a fingerprint-only control. Forced-clean references used the identical revision and separate output paths. The controls checked cold/warm decisions, forced-clean bypass, exact invalidation fan-out for caller-supplied shared/transitive digests, unknown dependencies, cache corruption and recovery, no replacement of existing outputs, and successful fresh retries after callback failure and invalid assembly input. The invalid input test establishes rejection and preservation, not whether pre-assembly validation or FFmpeg rejected it.

The synthetic oracle compared exact decoded RGB/PCM and stream properties with the clean reference, and checked frame timestamps and audio cues against the authored timeline. Its independent source checks allow 8 RGB levels per channel, 1 ms for video timestamps, and 25 ms for audio endpoints and cue edges (including codec effects); these tolerances do not relax decoded selective/clean equality. Real pairs separately matched decoded SHA-256 video/audio and stream metadata; absolute cue timing was checked by the synthetic oracle, not re-measured for the real fixture.

## Measured Blender pairs

Five equal-complexity 256×144 procedural shots, four frames each at 12 fps, with the same zero-origin PCM master in both modes. Each pair used a freshly seeded cache; the order alternated. The measured interval included cache operations, rendering, encoding, assembly and mux through final output. It excluded seeding and post-run comparison in both modes. The one-pair smoke (6.301444 s full, 1.580655 s selective) passed but is excluded from the gate. The five-pair command including all seeds/checks took 72.35 s.

| Pair | First | Full (s) | Selective (s) | Full peak RSS (KiB) | Selective peak RSS (KiB) |
| ---: | --- | ---: | ---: | ---: | ---: |
| 1 | Full | 6.284173666 | 1.555641958 | 274048 | 271392 |
| 2 | Selective | 6.279078208 | 1.564946959 | 274528 | 272240 |
| 3 | Full | 6.291081416 | 1.621357375 | 274256 | 273360 |
| 4 | Selective | 6.294146000 | 1.561156292 | 274384 | 272960 |
| 5 | Full | 6.280560750 | 1.553391291 | 274320 | 274032 |

Every full run called Blender for global frame starts 1, 5, 9, 13, 17; every selective run called it only for 9–12 (four hits). Median sampled peak process-group RSS was 267.89 MiB full vs. 266.56 MiB selective; maxima were 268.09 vs. 267.61 MiB. Samples sum the benchmark process and matching group members, including Blender/FFmpeg, approximately every 0.1 s (52 full, 13 selective samples per measured run). Shared pages can be double-counted and short peaks missed. This is host RSS, not GPU memory. System swap remained 530.69 MiB and the system-reported free percentage was 56% at both five-pair endpoints; this does not establish that pressure was constant between them.

## Limitations and defects

- This is one local opt-in workload on one machine, with small procedural shots and short output. It is not a speedup claim for unpartitioned legacy production, long films, other scene distributions, or other hardware.
- The RSS figures are a regression baseline for repetition with the same scope, not a pass threshold or proof of memory savings. No long-run growth or GPU-memory test was run.
- Two initial independent commands exited 1: macOS's symlinked temp alias was rejected at cache preflight (two fixture tests passed, seven runner errors); after switching to the physical path, FFmpeg 9 rejected the QA decoder's removed `-vsync` option (18 assertion failures). The test now uses equivalent `-fps_mode passthrough`. Neither failure showed stale media; neither production code nor the equality/timing tolerances changed. The corrected acceptance, smoke and gate runs exited 0.
- No production defect was reproduced within this matrix. No QA publish, merge, or CI run was performed for the local combined tree; the lead owns GitHub delivery and CI.
