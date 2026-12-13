# Post-alpha reproducibility proposal

This proposal addresses [issue #3](https://github.com/wilson-swe/scenovyr/issues/3). No new CI job, platform support promise, or renderer gate is proposed for immediate adoption.

## Verified host baseline

The [public host job](https://github.com/wilson-swe/scenovyr/actions/runs/49061175788/job/150912867775) passed at `ad8b6b185390`. The workflow selected Ubuntu 24.04; the job log reports Python 3.12.3 and FFmpeg/FFprobe 6.1.1-3ubuntu5. It ran the host Python suite and checked local Markdown links and shell examples. It did not render with Blender.

## Documented public render baseline

[Installation](INSTALLATION.md) records a separate macOS reference render with Python 3.9.6, Blender 5.3.0, and FFmpeg/FFprobe 9.0.2: Signal Bench, two seconds, 360 × 202, 12 fps, H.264/AAC. These are observed versions, not minimum requirements. The [alpha release](https://github.com/wilson-swe/scenovyr/releases/tag/v0.1.0-alpha) includes the demo and credits. Local host tests alone do not reproduce that render.

## Proposed local Blender smoke check

Use the repository's original procedural Signal Bench fixture at the candidate revision. Pin the input and renderer settings, start from a fresh run directory, and use the documented build, preview, and human-approval steps. Do not make a network request for models, use private audio or assets, or bypass preview approval. Record the commit, input hashes, Blender build, Python, FFmpeg/FFprobe versions, OS, architecture, backend, and exact command line.

| Proposed bound or check | Evidence |
| --- | --- |
| Resource budget | Two seconds of preview at 360 × 202 and 12 fps; allow up to 120 seconds of processing and 512 MiB of generated files. Record wall time, output size, and peak RSS when the platform exposes it. Human review time is separate. |
| Scene, preview, and clip | Require a successfully built scene, the reviewable `preview.png`, and a clip produced only after hash-bound preview approval. Strictly decode video and audio; verify 360 × 202, 12 fps, 24 video frames, and expected reports. |
| Failure | Fail on a nonzero exit, timeout, missing report or stream, invalid media, incorrect frame count, missing provenance, or an exceeded resource bound. Preserve sanitized failure evidence; do not mark the test passed on a partial preview. |
| Repeatability | Run twice in separate fresh directories. Compare the fixture hashes, scene/timeline facts, and decoded media properties. Record actual output hashes, but do not demand MP4 byte identity across Blender or encoder builds. |

A proposed additional platform needs identified hardware and backend, two clean runs at the same public revision and settings, the same pass/fail criteria, recorded resource measurements, and public reproduction evidence. Report skips and differences. That evidence is for maintainer review, not a support declaration or approval to add a CI job.
