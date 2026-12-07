# Security

No public vulnerability intake or supported-version policy is announced for the unreleased Scenovyr candidate. The planned `wilson-swe/scenovyr` repository does not establish a vulnerability reporting channel. If you already have an authorized private channel to the project owner, use it rather than posting sensitive material publicly. Include the revision, affected component, impact, and a minimal sanitized description. Do not send credentials, private footage or scenes, personal data, or raw run logs. If there is no verified private route, withhold sensitive details until one is confirmed.

## Run locally with reviewed inputs

- Treat scenes, scripts, assets, manifests, and embedded paths as untrusted until reviewed. Do not grant arbitrary downloads access to trusted caches.
- Use an isolated, least-privilege environment and reviewed inputs. The Blender subprocess is not a security sandbox. Keep acquisition separate from rendering and limit network access where practical.
- Preview approval is a local gate for a specific build and preview, not authentication or a signature. Successful decoding is not a security check.
- Before any publication, inspect the exact candidate, its independent Git history, and the resulting archive for private paths, metadata, credentials, media, and binaries. An ignore file does not sanitize history.

See [Asset acquisition](ASSET_ACQUISITION.md) and [Contributing](CONTRIBUTING.md).
