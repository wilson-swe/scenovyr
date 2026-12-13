"""Locked Phase 17 contract and Blender-independent report checker."""

import argparse
import json
import math
from pathlib import Path
from statistics import median

SCHEMA_VERSION = 1
COMPARISON_SCHEMA_VERSION = 2
VARIANTS = ('baseline', 'cinematic')
COMPARISON_FIELDS = ('beacon_bounds', 'pad_gap', 'pad_z')
SOURCE = 'benchmarks/phase17/build_scene.py'
FPS, SIZE, CLIP = 24, (640, 360), (.05, 100)
SHOTS = (
    ('establish', 1, 30), ('cross', 31, 60), ('arrive', 61, 84),
    ('activate', 85, 108), ('resolve', 109, 144),
)
PRESS, LIGHT = 94, 95
FEET = ('left', 'right')
PROPS = ('console', 'beacon')
ROLES = {f: role for role, first, last in SHOTS for f in range(first, last + 1)}


def validate_timeline(shots):
    if shots != SHOTS and shots != [list(shot) for shot in SHOTS]:
        raise ValueError('Expected the locked five-shot Phase 17 timeline')


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _vector(value, size):
    return isinstance(value, (list, tuple)) and len(value) == size and all(map(_number, value))


def measure(samples):
    if not isinstance(samples, list) or len(samples) != len(ROLES):
        raise ValueError('Expected one sample per frame')
    feet = {side: dict(planted_frames=0, max_drift_m=0) for side in FEET}
    anchors = dict.fromkeys(FEET)
    clipped = {role: [] for role, _, _ in SHOTS}
    mismatches, cuts, transitions, state_mismatches = [], [], [], []
    cut_frames = {first for _, first, _ in SHOTS[1:]}
    previous = None
    for (frame, role), sample in zip(ROLES.items(), samples):
        required = {'frame', 'camera', 'hero', 'hand_distance', 'lit', *FEET, *PROPS}
        if not isinstance(sample, dict) or not required <= sample.keys() or (
            type(sample['frame']) is not int or sample['frame'] != frame
            or not isinstance(sample['camera'], str) or type(sample['lit']) is not bool
            or not _vector(sample['hero'], 6) or not _number(sample['hand_distance'])
            or sample['hand_distance'] < 0 or any(not _vector(sample[p], 3) for p in PROPS)
            or any(sample[s] is not None and not _vector(sample[s], 3) for s in FEET)
        ):
            raise ValueError(f'Invalid sample for frame {frame}')
        x0, y0, x1, y1, z0, z1 = sample['hero']
        if x0 > x1 or y0 > y1 or z0 > z1:
            raise ValueError(f'Invalid projection bounds for frame {frame}')
        if x0 < 0 or y0 < 0 or x1 > 1 or y1 > 1 or z0 < CLIP[0] or z1 > CLIP[1]:
            clipped[role].append(frame)
        if sample['camera'] != role:
            mismatches.append(frame)
        for side in FEET:
            point = sample[side]
            if point is None or anchors[side] is None:
                anchors[side] = point
            if point is not None:
                drift = math.dist(point[:2], anchors[side][:2])
                feet[side]['planted_frames'] += 1
                feet[side]['max_drift_m'] = max(feet[side]['max_drift_m'], round(drift, 6))
        if frame in cut_frames:
            cuts.append(dict(frame=frame, **{
                f'{p}_step_m': round(math.dist(sample[p], previous[p]), 6) for p in PROPS
            }))
        if previous is not None and sample['lit'] != previous['lit']:
            transitions.append(frame)
        if sample['lit'] != (frame >= LIGHT):
            state_mismatches.append(frame)
        previous = sample
    return dict(feet=feet, clipped_frames=clipped, camera_mismatch_frames=mismatches, cuts=cuts,
                activation_hand_distance_m=round(samples[PRESS - 1]['hand_distance'], 6),
                beacon_transitions=transitions, beacon_state_mismatch_frames=state_mismatches)


def measure_comparison(samples):
    """Measure the comparison fields after validating the common samples with measure."""
    spans, areas = [], []
    for sample in samples:
        frame = sample['frame']
        bounds, gap, pad_z = (sample.get(field) for field in COMPARISON_FIELDS)
        if not _vector(bounds, 6) or not _number(gap) or not _number(pad_z):
            raise ValueError(f'Invalid comparison sample for frame {frame}')
        x0, y0, x1, y1, near, far = bounds
        if x0 > x1 or y0 > y1 or not CLIP[0] <= near <= far <= CLIP[1]:
            raise ValueError(f'Invalid beacon projection for frame {frame}')
        if ROLES[frame] == 'resolve':
            left, right = (sample[side] for side in FEET)
            if left is None or right is None:
                raise ValueError(f'Expected both boots planted on frame {frame}')
            spans.append(math.dist(left[:2], right[:2]))
            width = max(0, min(1, x1) - max(0, x0))
            height = max(0, min(1, y1) - max(0, y0))
            areas.append(width * height * math.prod(SIZE))
    pressed = min(samples, key=lambda sample: sample['pad_z'])
    return dict(settled_boot_span_m=round(median(spans), 6),
                reveal_beacon_bounds_px2=round(median(areas)),
                activation_pad_gap_m=round(samples[PRESS - 1]['pad_gap'], 6),
                pad_press_frame=pressed['frame'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('report', type=Path)
    args = parser.parse_args()
    try:
        report = json.loads(args.report.read_text(encoding='utf-8'))
        validate_timeline(report['shots'])
        source = report['source']
        version = report['schema_version']
        allowed = {SCHEMA_VERSION: VARIANTS[:1], COMPARISON_SCHEMA_VERSION: VARIANTS}
        if (version not in allowed or source['script'] != SOURCE
                or source['variant'] not in allowed[version] or source['fps'] != FPS
                or source['size'] != list(SIZE) or not source['blender'] or not source['build']):
            raise ValueError('Unexpected schema or source metadata')
        metrics = measure(report['samples'])
        if version == COMPARISON_SCHEMA_VERSION:
            metrics.update(measure_comparison(report['samples']))
        if metrics != report['metrics']:
            raise ValueError('Reported metrics do not match samples')
    except (OSError, KeyError, TypeError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(metrics, indent=2))


if __name__ == '__main__':
    main()
