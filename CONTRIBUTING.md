# Contributing and maintenance

This candidate is not accepting public contributions yet. See [Licensing](LICENSING.md) for project terms; the public contribution workflow opens only after publication.

## Make a reviewable change

1. Describe the user-visible change and the smallest reproducible example. Discuss changes to requests, worker interfaces, or preview approval before implementation.
2. Add a behavior-level test for a behavior change and update the command help and docs when interfaces change. For host-side checks, run `python -B -m unittest discover -s tests` from the source root, and report versions, results, and skips. Host tests are not real-render evidence.
3. Use small, redistributable fixtures. Prefer original procedural or synthesized data. Record provenance, terms, notices, and modifications for adapted material. Never attach private scenes, renders, logs, paths, or credentials.
4. Use a fresh run directory and preserve the human approval step when collecting real-render evidence. Report security issues as described in [Security](SECURITY.md).

The candidate CI proposes a single Linux host-Python job with repository read access, local Markdown link and shell example checks, and no asset downloads or render tooling. It neither renders Blender scenes nor demonstrates cross-platform rendering support. The official checkout action is pinned to its verified upstream commit. The proposed workflow has not run on GitHub.

## One upstream after delivery

After authorized publication, the planned Scenovyr repository, `wilson-swe/scenovyr`, becomes canonical for shareable code, tests, documentation, and interface contracts. Develop shared fixes there first and bring reviewed public releases or commits **public → private**. Keep only private assets, configuration, and adapters needed for private production on the private side, with the existing Phase 16 history and baseline preserved.

If a shareable fix originates privately, re-create the smallest sanitized patch in a fresh public branch. Review **private → public** changes for ownership, dependencies, private paths, assets, and metadata before proposing them. Do not sync branches, mirror repositories, or export private history; do not maintain parallel copies of shared modules.

Keep a compatibility record pairing each private adapter with the public revision and explicit protocol version it supports. Put the contract and public fixtures upstream; use private fixtures only privately. For breaking changes, propose the new version and migration in public, test the private adapter against it locally, and update the pairing only after review. A compatible code update must not move, rewrite, or invalidate the preserved Phase 16 baseline.
