# Asset acquisition and provenance

Signal Bench generates its own inputs; it does not require downloads, a model provider, or private caches. External network acquisition is not part of the demo or its validation. The generic production and Phase 16 operator-reference paths can use compatible, rights-cleared inputs supplied by the operator. The alpha does not provide the Phase 16 film or its asset packs, narration bundles, caches, or models.

## Use operator-supplied assets only after review

1. Identify the exact resource and intended use: local production, redistribution of a source asset or fixture, or distribution of a rendered output. Permission for one use may not cover the others.
2. Record the canonical source, rightsholder, version or retrieval date, exact terms and their evidence, credits, modifications, and file digest. Confirm any separate permissions for voices, people, fonts, or trademarks.
3. Validate the file with reviewed tools in an isolated environment before admitting it to a trusted cache. Catalog entries, format checks, pins, and hashes are technical evidence, not rights or authenticity evidence.
4. Withhold unresolved material and do not commit user-provided assets, run artifacts, or local configuration. Review any proposed shared fixture or final video on its own terms.

Optional network discovery or acquisition, if used by an operator, is a separate opt-in decision, not implicit in build or production. The reviewed alpha does not ship the optional Playwright discovery backend or browser packages; use the documented API or a manually verified local catalog instead. When using Commons acquisition, use `--contact` or `SCENOVYR_COMMONS_CONTACT` with `python -m scenovyr`; `BLENDERAI_COMMONS_CONTACT` remains the fallback and still applies to legacy routes. This naming change does not require moving or rewriting verified caches. Optional narration likewise requires the operator's own compatible provider and permissions. See [Third-party notices](THIRD_PARTY_NOTICES.md), [Installation](INSTALLATION.md), and [Security](SECURITY.md).
