# Post-alpha maintenance and release proposal

This is a review proposal for [issue #1](https://github.com/wilson-swe/scenovyr/issues/1), not a release commitment, asset transfer, or change in project policy. The existing [contribution guide](CONTRIBUTING.md) remains in force.

## Route changes to the right place

1. Develop shareable code, tests, documentation, and contracts in the public repository. Link a focused pull request to the relevant issue and record the exact revision, test results, skips, and limitations.
2. Bring reviewed public revisions into private production only as needed. If a shareable fix originates privately, recreate it as a minimal patch on a fresh public branch; never export private history, copy a production project, or maintain a second shared implementation.
3. Review any proposed transfer for ownership, license compatibility, attribution, transitive dependencies, local paths, metadata, and accidental inclusion of private material. Withhold anything whose clearance cannot be established.

## Proposed release checklist

| Check | Evidence to record before requesting publication approval |
| --- | --- |
| Reproducibility | Exact source commit, tag proposal, build and verification commands, tool versions and platform, test/CI results, and artifact hashes. Distinguish host checks from real Blender renders. |
| Security | Review changes to inputs, dependencies, credentials and build tooling; inspect the exact release tree and attachments for secrets and private metadata. Route sensitive findings via [Security](SECURITY.md). |
| Licensing and attribution | Check the [licensing scope](LICENSING.md), dependency obligations, and credits. Verify rights for each exact distributed asset, including audio, embedded media, and required notices. Exclude uncleared material. |
| Publication | Review the final release notes and exact attachment list with names, sizes, and hashes. Record limitations without implying platform support. Obtain maintainer approval before publishing. |

## Report with public evidence

Provide the public commit or tag, tool and platform versions, minimal steps, expected versus actual results, and sanitized output. Reproduce with a public fixture or a rights-cleared original; link public CI or approved media where useful. Do not attach private production scenes, prompts, voices, raw logs, paths, or tokens. Report security concerns privately as described in [Security](SECURITY.md).
