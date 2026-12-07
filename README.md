# Scenovyr

**From stories to cinematic worlds.**

Open-source cinematic 3D video production engine powered by Blender.

Scenovyr uses **Blender, Python, and FFmpeg** to build, preview, and render short videos locally. It is designed for operators who want a repeatable workflow: build a scene, inspect and approve a preview, then render an MP4. It is not a Blender add-on, a hosted service, or a text-to-video generator.

**Status:** `v0.1.0-alpha` candidate, not yet released. The project repository is [wilson-swe/scenovyr](https://github.com/wilson-swe/scenovyr). Start with [installation and tested tool versions](INSTALLATION.md) or try the procedural demo below.

## Quickstart: reproduce the Signal Bench demo

Signal Bench generates a Blender scene from procedural inputs. It does not require downloaded media, model weights, text-to-speech, or workstation-specific configuration. From the source root, with Python, Blender, FFmpeg, and FFprobe available, run these commands one at a time using fresh draft and run directories. Stop if any step fails.

```sh
python -m scenovyr.procedural prepare --draft demo-input
python -m scenovyr.procedural build --draft demo-input --run demo-run
python -m scenovyr.procedural preview --run demo-run
```

Inspect `demo-run/preview.png`. Replace `HASH` with the exact SHA-256 reported for the preview, then approve and render:

```sh
python -m scenovyr.procedural approve-preview --run demo-run --sha256 HASH
python -m scenovyr.procedural produce --run demo-run
```

An isolated macOS run produced and decoded a two-second H.264/AAC MP4 at 360 × 202 and 12 fps. This is a reproducible technical example, not a benchmark or a cross-platform support claim. Watch your output; decoding alone does not establish visual quality. The [full walkthrough](INSTALLATION.md) covers prerequisites, outputs, and recovery.

To inspect the generic and procedural command-line interfaces without rendering, use the module names available in this candidate:

```sh
python -m scenovyr --help
python -m scenovyr.procedural --help
```

The primary entry points are `python -m scenovyr` and `python -m scenovyr.procedural`. The existing command and environment variable names are retained for compatibility; see [CLI and environment compatibility](INSTALLATION.md#cli-and-environment-compatibility) for precedence and legacy routes.

## Architecture: scene build, preview approval, and final render

The Python CLI coordinates input preparation and the production stages. Blender builds scenes and renders frames; FFmpeg encodes video and FFprobe inspects media. Signal Bench binds approval to the preview's SHA-256 digest, so the final render is gated on the preview the operator inspected. Separating scene build from final rendering gives the operator a checkpoint before committing render time. See the [architecture and route boundaries](ARCHITECTURE.md).

## Capabilities and use cases

| Use case | What the alpha provides |
| --- | --- |
| Learn or test a local Blender rendering workflow | Run Signal Bench end to end with procedural inputs and inspect the preview before rendering. |
| Prototype a short with your own media | Use generic production with compatible, rights-cleared assets. Quality evaluation is available for the supported legacy generic profile, not promised for Signal Bench. |
| Study a narration-led production workflow | Read the Phase 16 operator reference for narration-driven timing and shot inspection. It requires compatible local inputs and does not reproduce the private reference cut. |

[Asset acquisition](ASSET_ACQUISITION.md) and optional operator-provided narration are outside the Signal Bench demo. The older Phase 12A narrative and Phase 12C station request variants are private and rejected by candidate validation.

## FAQ

**Does Scenovyr generate videos from text prompts?** No. It runs an operator-driven production workflow in Blender; it is not a text-to-video model.

**Do I need an AI model or cloud credentials to try the demo?** No. Signal Bench uses local tools and procedural inputs. See the [tested environment](INSTALLATION.md) for the software versions used in verification.

**Can I reproduce the Phase 16 reference film?** No. Phase 16 is a private quality baseline, not the public demo. Its film, production inputs, and private history are excluded. Use Signal Bench to reproduce the public workflow.

**Can I reuse the code and demo?** Project-owned integrated code is GPL-3.0-or-later; project-owned documentation is CC BY 4.0. Signal Bench is prepared as a separately credited CC BY 4.0 release asset. See [licensing scope](LICENSING.md) and [third-party notices](THIRD_PARTY_NOTICES.md) for details.

## Project resources

- [Contributing and maintenance](CONTRIBUTING.md) · [Security](SECURITY.md)
- [Roadmap](ROADMAP.md) · [Changelog](CHANGELOG.md)
