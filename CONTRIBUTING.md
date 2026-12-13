# Contributing and maintenance

Thanks for helping improve Scenovyr. A reproducible bug report, a documentation fix, or feedback from trying the alpha is a useful contribution. You do not need Blender to report an issue or propose a documentation fix. For sensitive reports, use the process in [Security](SECURITY.md) instead of a public issue.

## Start here

1. For a bug, describe what you expected, what happened, and the smallest reproducible example. For a larger change, open an issue before investing time, especially if it affects requests, worker interfaces, or preview approval.
2. For a small fix, open a focused pull request. Explain the user-visible change, how you checked it, and any skips or limitations. Add a behavior-level test for changes in behavior and update help and docs when interfaces change.
3. For host-side checks, run `python -B -m unittest discover -s tests` from the source root. CI runs host-side tests on Linux with FFmpeg and FFprobe plus checks for local documentation links and shell examples. It does not render Blender scenes or establish cross-platform Blender support. For real-render evidence, use a fresh run directory and preserve the human preview approval step.

## Rights and provenance

- Submit only material you have the right to contribute under the applicable [project terms](LICENSING.md): `GPL-3.0-or-later` for project code and `CC-BY-4.0` for project documentation. No separate contributor license agreement (CLA) is in effect.
- Prefer original procedural or synthesized fixtures. For adapted code, media, or data, tell us where it came from, the license or permission, any required notices, and what changed. If rights are unclear, leave the material out and ask first.
- If an AI tool materially helped create the submitted code or assets, briefly identify the tool and describe what you authored, changed, or verified. Make sure you understand the submission and have the right to contribute it. Do not share prompts, private assets or logs, local paths, credentials, or confidential material.

## Maintainer workflow

The public Scenovyr repository, `wilson-swe/scenovyr`, is canonical for shareable code, tests, documentation, and interface contracts. Develop shared fixes there first and bring reviewed public releases or commits **public → private**. Keep only private assets, configuration, and adapters needed for private production on the private side, with the existing Phase 16 history and baseline preserved.

If a shareable fix originates privately, re-create the smallest sanitized patch in a fresh public branch. Review **private → public** changes for ownership, dependencies, private paths, assets, and metadata before proposing them. Do not sync branches, mirror repositories, or export private history; do not maintain parallel copies of shared modules.

Keep a compatibility record pairing each private adapter with the public revision and explicit protocol version it supports. Put the contract and public fixtures upstream; use private fixtures only privately. For breaking changes, propose the new version and migration in public, test the private adapter against it locally, and update the pairing only after review. A compatible code update must not move, rewrite, or invalidate the preserved Phase 16 baseline.
