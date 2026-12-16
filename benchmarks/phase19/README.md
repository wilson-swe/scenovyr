# Phase 19 synthetic repair benchmark

From the worktree root, run the calibration contract tests:

```sh
python3.12 -B -m unittest discover -s tests -p test_phase19_benchmark.py
```

Tests run only the stub on calibration. `fixtures.verify('holdout')` checks the frozen SHA-256 and aggregate structure without calling a repair API or evaluator. After freezing both implementations, the lead can call `scorer.run(autofix_api, pinned_cinematic_evaluate, split='holdout')` from a fresh Python process. Inject the public `propose`, `apply`, and `undo` API as one object and the pinned Phase 18 `evaluate(report)` as a callable. Report aggregate counts and gates only. Retuning after holdout exposure requires a new holdout.

These are original, in-memory procedural scenes with distinct calibration and holdout source identities and a shared generator and Phase 17 measurement reference. The benchmark covers one class: early/late beacon response on the locked timeline, with report schemas v1 and v2. The scorer checks frozen before/after authored bytes, beacon samples and metrics, preservation of unrelated telemetry, and the full multiset of blockers. An absent preview is an abstention; missing or unverifiable repair output is a miss. Exact rollback is checked on each eligible emitted byte revision, and an empty undo sample cannot pass. Negative controls separately check no-op/refusal, stale input, unapproved apply, drift and candidate verification (a valid report with an injected unrelated console jump).

The benchmark passes bytes only and itself neither writes files nor invokes a renderer. It observes API returns, not side effects inside arbitrary injected implementations; verify filesystem and render isolation independently. Wall time and peak Python allocations are descriptive (`tracemalloc`, not process RSS). This is not validation of real footage, artistic quality, general Blender repairs, or a replacement for the unchanged Phase 18 regression replay.
