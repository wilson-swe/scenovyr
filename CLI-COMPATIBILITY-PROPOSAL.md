# Post-alpha CLI and adapter compatibility proposal

This is an inventory and proposed compatibility boundary for [issue #2](https://github.com/wilson-swe/scenovyr/issues/2). It does not change any interface or introduce a new protocol.

## Observed alpha interfaces

| Surface | Current evidence |
| --- | --- |
| Entrypoints | `python -m scenovyr` and `python -m scenovyr.procedural` are the documented routes. `python -m production_engine` and `python -m production_engine.procedural` remain available. See [Installation](INSTALLATION.md). |
| Generic CLI | `validate`, `build`, `preview`, `approve-preview`, `produce`, `evaluate`, and `generate-narration`; `resource-plan`, `audio-discover`, and `audio-download` are conditional. The procedural path adds `prepare` for Signal Bench. |
| Blender | Branded `build --blender` → `SCENOVYR_BLENDER` → `BLENDERAI_BLENDER` → `blender` on `PATH`. The legacy CLI omits the `SCENOVYR_BLENDER` step. |
| Commons contact | Branded `--contact` → `SCENOVYR_COMMONS_CONTACT` → `BLENDERAI_COMMONS_CONTACT`. The legacy equivalent uses `--contact` or `BLENDERAI_COMMONS_CONTACT`; separate legacy tools retain their own settings. Network use is opt-in and is not part of Signal Bench. |
| Structured data | Generic and Signal Bench requests use integer `version: 1`. Quality report and analytics schemas use string `schema_version: "1.0"`. These are independent; there is no blanket claim that every output is versioned. |

## Proposed adapter boundary

At a named public revision, pin the adapter to explicit request and result schema versions and list the commands, options, exit statuses, machine-readable outputs, and side effects it consumes. Preserve documented precedence and the digest-bound preview approval. Treat human-facing prose, incidental diagnostics, temporary paths, and unversioned internal files as unstable unless named by a contract. Do not guarantee render byte identity, external service availability, or a platform matrix.

Keep the contract, sanitized fixtures, and compatibility tests upstream; a private adapter should call the public implementation, not copy it. Keep the private pairing record local. An incompatible change needs a public version and migration proposal, review, and adapter validation before changing the pairing.

## Evidence before accepting a behavior change

- Compare representative branded and legacy invocations against the previous public revision. Check exit status, stdout and stderr where machine-consumed, and expected outputs and side effects.
- Exercise explicit overrides, each documented environment fallback, valid and rejected versions, and JSON schema validation with public fixtures. Confirm rejection does not advance run state or replace artifacts.
- Exercise the procedural flow through preview approval and verify that a mismatched digest cannot authorize production. Report unavailable optional tools and skipped tests rather than calling them compatible by default.
