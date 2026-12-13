# Scenovyr

**From stories to cinematic worlds.**

Scenovyr is an **open-source cinematic 3D video production engine** built with Blender, Python, and FFmpeg. Build a scene locally, inspect and approve a preview, then render to MP4. Scenovyr is not a Blender add-on, a hosted service, or a text-to-video generator.

[**Watch Signal Bench (MP4)**](https://github.com/wilson-swe/scenovyr/releases/download/v0.1.0-alpha/Signal-Bench.mp4) · [v0.1.0-alpha prerelease](https://github.com/wilson-swe/scenovyr/releases/tag/v0.1.0-alpha) · [Quickstart](#quickstart-reproduce-the-signal-bench-demo)

[<img src="docs/media/signal-bench-hero.jpg" width="560" alt="Watch Signal Bench: a teal instrument console with an illuminated circular dial on a dark workbench">](https://github.com/wilson-swe/scenovyr/releases/download/v0.1.0-alpha/Signal-Bench.mp4)

*Signal Bench is an actual render from the public alpha: one short sequence built from procedural inputs.* See [media credits and changes](docs/media/ATTRIBUTION.md).

<details>
<summary>Motion preview · 2 seconds, silent</summary>

[Open the lightweight GIF](docs/media/signal-bench-motion.gif). It plays once in viewers that honor the GIF's timing. Prefer a still? The hero and gallery show the same sequence without motion.

</details>

## Signal Bench gallery

Two views from the same render. Each opens the full demo MP4.

[<img src="docs/media/signal-bench-start.jpg" width="256" alt="Watch Signal Bench: opening wide view of the console, with the dial needle pointing up and left">](https://github.com/wilson-swe/scenovyr/releases/download/v0.1.0-alpha/Signal-Bench.mp4)

**Opening frame** — the full console and its pool of light.

[<img src="docs/media/signal-bench-detail.jpg" width="170" alt="Watch Signal Bench: tighter crop of the illuminated dial with the needle near vertical">](https://github.com/wilson-swe/scenovyr/releases/download/v0.1.0-alpha/Signal-Bench.mp4)

**Dial detail** — a crop from later in the sequence, with the needle near vertical.

## Quickstart: reproduce the Signal Bench demo

Signal Bench generates a Blender scene from procedural inputs. It does not require downloaded media, model weights, text-to-speech, or workstation-specific configuration. From the source root, with Python, Blender, FFmpeg, and FFprobe available, run these commands one at a time using fresh draft and run directories. Stop if any step fails.

```sh
python -m scenovyr.procedural prepare --draft demo-input
python -m scenovyr.procedural build --draft demo-input --run demo-run
python -m scenovyr.procedural preview --run demo-run
```

Inspect `demo-run/preview.png`. If you approve what you see, replace `HASH` with the exact SHA-256 reported for that preview. The approval is an explicit human step: production requires approval for the current preview digest and build state. If either changes, inspect and approve again before rendering.

```sh
python -m scenovyr.procedural approve-preview --run demo-run --sha256 HASH
python -m scenovyr.procedural produce --run demo-run
```

An isolated macOS run produced and decoded a two-second H.264/AAC MP4 at 360 × 202 and 12 fps. This is a reproducible technical example, not a benchmark or a cross-platform support claim. Watch your output; decoding alone does not establish visual quality. The [installation guide and walkthrough](INSTALLATION.md) cover tested tool versions, prerequisites, outputs, and recovery.

To inspect the generic and procedural command-line interfaces without rendering:

```sh
python -m scenovyr --help
python -m scenovyr.procedural --help
```

The primary entry points are `python -m scenovyr` and `python -m scenovyr.procedural`. The existing command and environment variable names are retained for compatibility; see [CLI and environment compatibility](INSTALLATION.md#cli-and-environment-compatibility) for precedence and legacy routes.

## Architecture: scene build, preview approval, and final render

![Signal Bench production pipeline: build the scene, preview it, approve the exact preview by SHA-256, then render and check the MP4.](docs/media/production-pipeline.svg)

- **Procedural route — `python -m scenovyr.procedural`.** Python prepares local inputs and coordinates the run. Blender builds the scene and renders a still for inspection. The operator approves that still by its exact SHA-256 digest; the approval also binds to the current build. Only then does the route render the animation with Blender, encode an MP4 with FFmpeg, and check the output with FFprobe.
- **Generic route — `python -m scenovyr`.** Use a version 1 production request with compatible, rights-cleared inputs supplied by the operator. The diagram describes Signal Bench, not the contract for every route.

The hash gate checks consistency with what was approved; it does not authenticate the operator or establish media rights. See the [architecture and route boundaries](ARCHITECTURE.md).

## Capabilities and use cases

| Use case | What the alpha provides |
| --- | --- |
| Learn or test a local Blender rendering workflow | Run Signal Bench end to end with procedural inputs and inspect the preview before rendering. |
| Prototype a short with your own media | Use generic production with compatible, rights-cleared assets. Quality evaluation is available for the supported legacy generic profile, not for Signal Bench. |
| Study a narration-led production workflow | Read the Phase 16 operator reference for narration-driven timing and shot inspection. It requires compatible local inputs and does not reproduce the private reference cut. |

[Asset acquisition](ASSET_ACQUISITION.md) and optional operator-provided narration are outside the Signal Bench demo. The older Phase 12A narrative and Phase 12C station request variants are private and rejected by alpha validation. The [public roadmap](https://github.com/wilson-swe/scenovyr/issues/4) describes proposals, not shipped features.

## FAQ

**Does Scenovyr generate videos from text prompts?** No. It runs an operator-driven production workflow in Blender; it is not a text-to-video model.

**Do I need an AI model or cloud credentials to try the demo?** No. Signal Bench uses local tools and procedural inputs. See the [tested environment](INSTALLATION.md) for the software versions used in verification.

**Can I reproduce the Phase 16 reference film?** No. Phase 16 is a private quality baseline, not the public demo. Its film, production inputs, and private history are excluded. Use Signal Bench to reproduce the public workflow.

**Can I reuse the code and demo?** Project-owned integrated code is GPL-3.0-or-later; project-owned documentation is CC BY 4.0. The released Signal Bench demo and its README derivatives are CC BY 4.0 with separate [media credits](docs/media/ATTRIBUTION.md). See [licensing scope](LICENSING.md) and [third-party notices](THIRD_PARTY_NOTICES.md) for details.

## Project resources

- [Scenovyr on GitHub](https://github.com/wilson-swe/scenovyr) · [Releases](https://github.com/wilson-swe/scenovyr/releases)
- [Contributing and maintenance](CONTRIBUTING.md) · [Security](SECURITY.md)
- [Public roadmap](https://github.com/wilson-swe/scenovyr/issues/4) · [Repository roadmap](ROADMAP.md) · [Source changelog](CHANGELOG.md)
- [License](LICENSE) · [Path-level license map](LICENSES/scope.json) · [Third-party notices](THIRD_PARTY_NOTICES.md)
