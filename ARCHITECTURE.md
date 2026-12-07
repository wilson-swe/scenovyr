# Scenovyr architecture

## Public alpha: Signal Bench

Ordinary Python orchestrates the local transaction. Blender runs in a separate process for scene construction and rendering; FFmpeg and FFprobe handle media processing and checks. Signal Bench exercises the integrated path without depending on a private production checkout.

| Stage | Responsibility |
| --- | --- |
| Prepare | Create local demo inputs without fetching assets. |
| Build | Resolve the Blender executable and build a scene in a new run directory. Scene construction is not final animation rendering. |
| Preview | Render an inspection image and report its SHA-256. |
| Approve preview | Record the operator's approval of the inspected image and bind it to the run's build state. |
| Produce | Require approval for the current build and preview before rendering, mixing, encoding, and checking the resulting MP4. |

Hashes and receipts detect inconsistencies in local inputs and outputs. They do not authenticate an operator, establish asset rights, or make Blender execution safe on untrusted scenes.

## Generic production and the Phase 16 operator reference

The generic engine uses version 1 requests and compatible, rights-cleared bundles supplied by the operator. Validation explicitly rejects the private Phase 12A `narrative` and Phase 12C `station_story` request variants; their older implementations are not part of the public profile. Quality evaluation is included for the supported legacy generic profile. It is not part of the Signal Bench sequence and does not replace human review.

Phase 16 remains the private quality baseline. The workshop operator reference translates measured narration and shot plans into scenes, a five-shot inspection strip, captions, and an approved cut. Its adapter uses Blender's APIs and shared production helpers. The reference implementation is not a reproduction kit: it does not ship the film or its original inputs and does not replace the private workshop.

## Boundary and compatibility

The project rename does not change existing schema identifiers, request and receipt formats, or cache contracts. The Scenovyr CLI adds branded module and environment names while preserving the legacy interfaces; see [CLI and environment compatibility](INSTALLATION.md#cli-and-environment-compatibility).

A subprocess does not prove an independent licensing boundary: Python modules loaded by Blender may import shared project code, and the host and worker depend on the same request and receipt formats. Treat this as an integrated system for the [license scope](LICENSING.md).

Before depending on a private adapter across repositories, publish an explicit adapter protocol version. The proposed first contract is adapter protocol `1`: version its requests, worker invocation, receipts, and approval semantics together, with fixtures on both sides. Reject unsupported versions explicitly; do not silently fall back or reinterpret old approvals. This proposal is separate from the generic request's existing `version: 1` field and is not a claim that the alpha already implements a stable adapter API. See [Contributing](CONTRIBUTING.md).
