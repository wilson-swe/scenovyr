# Phase 20 real-render benchmark

Run from the repository root **on the exact production candidate** and only after
coordinating an exclusive Blender/FFmpeg slot with Agent 1. Python 3 uses only
its standard library plus the candidate's `production_engine.selective_render`
API. The benchmark uses a POSIX process group and expects `ps`, Git, Blender,
FFmpeg and FFprobe. Keep the production runner's FFmpeg on `PATH`; `--ffmpeg`
and `--ffprobe` select the post-run inspection tools only.

```sh
python3 -m benchmarks.phase20.measure --blender /Applications/Blender.app/Contents/MacOS/Blender
```

Progress goes to stderr; save the JSON on stdout as the run record. `--help`
works without the production module or media tools. For a candidate integration
smoke, add `--pairs 1`; fewer than five pairs do not produce a gate result.
Defaults cost 55 Blender starts, 220 rendered frames, and 15 API assemblies
including the seeds. Budget a multi-minute slot, not a measured runtime; use
smoke evidence to estimate the time on the candidate machine.

- Each fresh temporary directory contains its own seeded cache, three distinct
  MP4 outputs, and one shared zero-origin PCM WAV. The master is exactly as long
  as the timeline. Outputs and cache are removed after the pair. The benchmark
  and acceptance tests resolve their temporary root after creating it, so a
  symlinked `TMPDIR` such as macOS's `/var` alias needs no setup. The production
  cache still requires a path with no symlink components.
- The five equal-work shots have contiguous global frame ranges, a rotating lit
  cube, different colors, the same 256×144 RGB PNG settings, and the same fixed
  Cycles CPU settings. Only the third shot changes color between seed and edit.
  The callback writes six-digit global frame names; there are no third-party
  assets. Odd pairs run full first (`force_clean=True`), even pairs selective
  first, both using the same edited revision and WAV.
- Elapsed nanoseconds cover the production call through final assembly and mux.
  Seed, setup, and post-run inspection are excluded from both measurements.
  The report separates callback intervals from API elapsed, records ordered
  decisions and invoked global ranges, and checks for five versus one callback.
  The gate is selective median ≤70% of full median; it uses medians by mode,
  not the median of pairwise percentages or of callback times.
- A post-timing FFmpeg decode compares SHA-256 of RGB24 video and PCM s16le
  audio plus FFprobe stream metadata between the two outputs. A mismatch stops
  the benchmark. This deliberately simple exact comparison is not a substitute
  for the separate ≥10-case acceptance matrix or its absolute A/V sync oracle.
- RSS is a sampled sum in KiB for the isolated runner and descendants that stay
  in its process group. Samples store `[ns from sampler start, KiB]`; polling
  waits 100 ms between polls and has a 2 s timeout per `ps` call. Shared pages can
  be counted repeatedly, detached children and short peaks can be missed, and
  GPU memory is not measured. A missing peak is not zero. Keep raw samples as a
  baseline for comparable runs; RSS has no pass threshold. Polling adds some
  overhead; OS cache state, thermal/load noise, and process startup affect these
  measurements. Do not generalize this small workload to production speedups.
