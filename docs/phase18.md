# Phase 18: inspect cinematic evidence

Use `quality_engine.cinematic.evaluate` to find measurable defects in a [Phase 17 report](../benchmarks/phase17/README.md). This opt-in Python API analyzes sampled scene data, not video pixels. It does not render, edit, approve a preview or judge artistic quality.

```python
import json
from pathlib import Path
from quality_engine.cinematic import evaluate

report = json.loads(Path('report.json').read_text(encoding='utf-8'))
result = evaluate(report)
print(result['status'])
for finding in result['findings']:
    print(finding['code'], finding['shot'], finding['evidence'])
```

Pass a complete baseline v1 or comparison v2 report, not just summary metrics. The adapter checks the locked timeline and recomputes measurements. This checks consistency, not authenticity. The output is a separate schema (version 1), not a replacement for the generic quality report or an input to the preview approval gate.

## Interpret findings

| Code | Measurement | Warning above | Blocker above |
| --- | --- | ---: | ---: |
| `planted_drift` | Peak horizontal displacement from the first sample of a continuous foot plant | 5 mm | 20 mm |
| `prop_jump` | Console or beacon displacement across an incoming cut | 5 mm | 20 mm |
| `response_timing` | Consecutive frames disagreeing with expected light state, or offset of the measured v2 pad minimum from frame 94 | 0 frames | 1 frame |

These are experimental thresholds for the locked five-shot fixture at 24 fps. The expected light turns on at frame 95. A missing foot point ends a plant; vertical motion alone is not horizontal slip. A pad minimum is a timing proxy, not proof of hand contact. Deliberate close-ups are not automatically clipping defects.

Inspect `status` before using `findings`: `clear` means no supported rule fired, `warning` calls for review, `blocked` identifies a threshold breach and `insufficient_evidence` is inconclusive, never a pass. Check the cited shot, inclusive frame interval, reason, evidence and uncertainty against the underlying scene. Existing CLI and production behavior are unchanged.

## Evaluation boundary

Freeze the detector before evaluating held-out data. Match blocking findings to labels once by class, shot and overlapping frame interval. Count unmatched alerts as false positives and missed labels as false negatives. Report per-class errors as well as pooled precision and recall. Undefined metrics cannot establish acceptance. Synthetic labels test the rules; they do not independently validate real footage or viewer preferences.

## Reproduce the synthetic benchmark

From the repository root, with Python 3.12 (no Blender or network required):

```sh
python3.12 -B -m unittest discover -s tests -p 'test_phase18*.py'
python3.12 -B -c "from benchmarks.phase18.scorer import run; from quality_engine.cinematic import evaluate; import json; print(json.dumps(run(evaluate, 'holdout'), indent=2))"
```

The [generator](../benchmarks/phase18/fixtures.py) pairs each synthetic sequence with one injected fault. Calibration seeds 100–105 and holdout seeds 700–723 are disjoint but share the same timeline and generator. The scorer verifies a SHA-256 fingerprint before running and sends only the report to the detector. Calibration cannot qualify as a pass. Warnings are not blockers. Duplicates count as false alarms; abstaining on a labeled defect counts as a miss.

| Frozen holdout | Detected | False alarms | Misses |
| --- | ---: | ---: | ---: |
| Planted drift | 8 | 0 | 0 |
| Prop jump | 8 | 0 | 0 |
| Response timing | 8 | 0 | 0 |

On 24 faults and 24 clean controls there were no abstentions. Precision and recall were both 100% on this set, above the proposed 90% and 80% point targets. Descriptive 95% Wilson intervals for either rate span 86.2–100% pooled and 67.6–100% per class. These small, paired cases are not independent real-world observations. Matching checks interval overlap, not exact localization. The fixture deliberately injects defects above the chosen thresholds. Do not infer performance on arbitrary films or human agreement. For future tuning, reserve a new holdout rather than optimizing against these published cases.
