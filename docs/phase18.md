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
