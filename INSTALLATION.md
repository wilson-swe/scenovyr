# Scenovyr installation and Signal Bench

Use the candidate source tree; there is no published package to install. Run the commands from the source root with `python` pointing to a Python 3 interpreter. The isolated reference run used Python 3.9.6, Blender 5.3.0, and FFmpeg/FFprobe 9.0.2 on macOS. These are verified tool versions, not minimums or a supported-platform matrix. A fresh `python3 -m venv .venv` is sufficient for the demo; no Python package installation is required.

For a real render, install Blender and FFmpeg separately. Make `ffmpeg` and `ffprobe` available on `PATH`; the production path needs H.264 via `libx264` and AAC support. Blender is selected in this order: `--blender FILE` on `build`, `SCENOVYR_BLENDER` on the branded CLI, `BLENDERAI_BLENDER`, then `blender` on `PATH`. The example does not require Gentle Shell, Node, browser tooling, TTS, or downloaded assets.

## Prepare, build, and inspect

Use fresh names for the draft and run directories. The tested demo renders a two-second, 360 × 202 clip at 12 fps through Blender, the production mixer and FFmpeg.

```sh
python -m scenovyr.procedural prepare --draft demo-input
python -m scenovyr.procedural build --draft demo-input --run demo-run
python -m scenovyr.procedural preview --run demo-run
```

If Blender is not discoverable or you want a specific executable, append `--blender FILE` to the build command, replacing `FILE` with the executable path (quote paths containing spaces). Run commands one at a time and stop if a step fails.

Open `demo-run/preview.png` and inspect the actual image. The command emits its SHA-256 in JSON. If the scene or framing is not acceptable, stop; do not approve it. Use a new run directory for a corrected build rather than editing a run's receipts.

## Approve and render

Only after inspection, replace `HASH` with the exact SHA-256 reported for that preview:

```sh
python -m scenovyr.procedural approve-preview --run demo-run --sha256 HASH
python -m scenovyr.procedural produce --run demo-run
```

The production path renders frames, mixes audio, and uses FFmpeg to encode and decode-check the MP4. Review the resulting video as well: successful decoding does not establish visual or editorial quality. Keep generated drafts, scenes, previews, receipts, and videos out of version control.

No cross-platform Blender support or performance claims follow from the walkthrough.

## CLI and environment compatibility

Use the primary Scenovyr CLI from the source root. Legacy `production_engine` commands and environment variables continue to work with their original defaults.

| Interface | Legacy name | Primary name |
| --- | --- | --- |
| Generic CLI | `python -m production_engine` | `python -m scenovyr` |
| Procedural CLI | `python -m production_engine.procedural` | `python -m scenovyr.procedural` |
| Blender executable override | `BLENDERAI_BLENDER` | `SCENOVYR_BLENDER` |
| Wikimedia Commons operator contact | `BLENDERAI_COMMONS_CONTACT` | `SCENOVYR_COMMONS_CONTACT` |

On `python -m scenovyr`, Commons commands use `--contact`, then `SCENOVYR_COMMONS_CONTACT`, then `BLENDERAI_COMMONS_CONTACT`. The Commons contact is for opt-in network acquisition, not for Signal Bench. The separate workshop, probes and audio-director entry points keep their legacy settings. The rename does not require migrating requests, schema IDs, or caches.

## Other operator workflows

- **Generic engine:** start with `python -m scenovyr --help`. Supply a compatible version 1 request and your own rights-cleared inputs. Validate the request before building. The candidate rejects the older Phase 12A `narrative` and Phase 12C `station_story` variants. The `evaluate` command is for the supported legacy generic profile, not a Signal Bench step.
- **Phase 16 operator reference:** start with `python -m phase16.workshop --help`. The reference uses separately prepared, compatible narration and visual bundles. The original inputs and film remain private; running the command with other input is not a reproduction of the approved cut.

See [Architecture](ARCHITECTURE.md) to compare the workflows, and [Asset acquisition](ASSET_ACQUISITION.md) before supplying your own inputs. Network acquisition and optional user-provider narration are outside the demo.
