# BlenderAI

**v0.1.0-alpha candidate — not released.**

BlenderAI is a local, script-driven toolkit for building, reviewing, and rendering short videos with Blender. It keeps scene construction separate from final rendering so an operator can inspect a preview before spending time on production. It is not a Blender add-on, a hosted service, or a text-to-video generator.

## Public alpha scope

- **Signal Bench** is the procedural demo. Prepare inputs, build a Blender scene, inspect and approve a SHA-256-bound preview, then produce an MP4. An isolated run on macOS produced and decoded a two-second, 360 × 202 clip at 12 fps, without downloaded media, models, or workstation configuration. This is a reproducible technical example, not a performance benchmark.
- **Generic production** accepts compatible, rights-cleared bundles supplied by the operator. Quality evaluation is available for the supported legacy generic profile, not promised for Signal Bench. The older Phase 12A narrative and Phase 12C station request variants are private and rejected by candidate validation.
- **Phase 16 operator reference** shows how prepared narration and assets feed the workshop workflow. It requires compatible, rights-cleared local inputs; the private production inputs and film are not included.

Start with [Installation and the demo walkthrough](INSTALLATION.md). See [Architecture](ARCHITECTURE.md) for how the routes differ. External asset acquisition and optional user-provided narration are outside the Signal Bench demo.

## Private quality baseline

Phase 16 is the approved quality baseline, not the public example. Its narration-driven timing, five-shot inspection strip, animation, captions, and sound design were developed for the private reference short, *El taller del eco*. The film, production inputs, and private history are withheld. The public alpha does not reproduce the short or establish parity with it.

- [Contributing and maintenance](CONTRIBUTING.md) · [Security](SECURITY.md)
- [Asset acquisition](ASSET_ACQUISITION.md) · [Third-party notices](THIRD_PARTY_NOTICES.md) · [Licensing](LICENSING.md)
- [Roadmap](ROADMAP.md) · [Changelog](CHANGELOG.md)

Project-owned integrated code is GPL-3.0-or-later; project-owned documentation is CC BY 4.0. Signal Bench is prepared as a separately credited CC BY 4.0 release asset. The private Phase 16 film is excluded.
