"""Deterministic orthographic +Y views: Z up, ground plane XY, metres.

All focus bounds fit in x=[.08,.92], y=[.24,.76] normalized frame space.
No crop, arbitrary orbit, inferred occlusion clearance or physical lens claim.
"""
from .timeline import (fail, finite, interval, position_at, record, sequence, text,
                       unique_id)

KINDS = ('establishing', 'medium', 'close_up', 'object', 'follow', 'reveal')
PADDING = dict(establishing=1.3, medium=1.1, close_up=1.0,
               object=1.05, follow=1.15, reveal=1.25)
ASPECT = 9 / 16
SAFE = [0.08, 0.24, 0.92, 0.76]


def plan_shots(shots, duration, actors, objects, events):
    """Fit swept AABBs, not just the first frame; preserve actor state at cuts.

    Follow uses linear start/end tracking with a conservative swept fit. Other
    kinds hold a static view. Reveal is a cut to a wider composition, not a door
    animation or an occlusion solver. Close-ups fit full declared focus bounds.
    """
    result, seen, previous_end = [], set(), 0
    entities = dict(objects, **actors)
    for index, shot in enumerate(sequence(shots, '$.shots', nonempty=True)):
        path = f'$.shots[{index}]'
        record(shot, path, ('id', 'kind', 'focus', 'start', 'duration'),
               ('id', 'kind', 'focus', 'start', 'duration'))
        unique_id(shot['id'], seen, 'shot', path + '.id')
        end = interval(shot, path, duration, 'Shot')
        if shot['start'] != previous_end:
            fail('coverage', path, 'Shots must cover the timeline without gaps or overlaps.')
        previous_end = end
        kind = text(shot['kind'], path + '.kind')
        if kind not in KINDS:
            fail('shot', path + '.kind', 'Unsupported shot; choose ' + ', '.join(KINDS) + '.')
        focus = sequence(shot['focus'], path + '.focus', nonempty=True)
        focused = set()
        for name in focus:
            unique_id(name, focused, 'focus', path + '.focus')
            if name not in entities:
                fail('reference', path + '.focus', f'Unknown focus: {name}.')
        if kind == 'object' and any(name not in objects for name in focus):
            fail('shot', path + '.focus', 'Object shots require object-only focus.')
        if kind == 'follow' and (len(focus) != 1 or focus[0] not in actors):
            fail('shot', path + '.focus', 'Follow shots require exactly one actor focus.')
        times = {shot['start'], end}
        for event in events:
            for time in (event['start'], event['start'] + event['duration']):
                if shot['start'] <= time <= end:
                    times.add(time)
        boxes = {}
        for name in focus:
            entity = entities[name]
            positions = [position_at(name, t, actors, events) if name in actors
                         else entity['position'] for t in sorted(times)]
            width, depth, height = entity['bounds']
            boxes[name] = [min(p[0] for p in positions) - width / 2,
                           min(p[2] for p in positions),
                           max(p[0] for p in positions) + width / 2,
                           max(p[2] for p in positions) + height,
                           min(p[1] for p in positions) - depth / 2]
        left = min(b[0] for b in boxes.values())
        bottom = min(b[1] for b in boxes.values())
        right = max(b[2] for b in boxes.values())
        top = max(b[3] for b in boxes.values())
        cx, cz = (left + right) / 2, (bottom + top) / 2
        scale = max((right - left) / (ASPECT * .84), (top - bottom) / .52) * PADDING[kind]
        cy = min(b[4] for b in boxes.values()) - max(10, scale)
        if (not all(finite(v) for v in (cx, cy, cz, scale, scale * ASPECT))
                or scale * ASPECT <= 0):
            fail('geometry', path, 'Derived camera geometry is nonfinite or degenerate; revise positions and bounds.')
        projected = {name: [.5 + (b[0] - cx) / (scale * ASPECT),
                            .5 + (b[1] - cz) / scale,
                            .5 + (b[2] - cx) / (scale * ASPECT),
                            .5 + (b[3] - cz) / scale] for name, b in boxes.items()}
        camera = {'projection': 'ORTHO', 'location': [cx, cy, cz],
                  'view_direction': [0, 1, 0], 'up': [0, 0, 1],
                  'ortho_scale': scale, 'safe_rect': list(SAFE),
                  'transition': 'cut', 'tracking': None}
        if kind == 'follow':
            # Track along depth only; lateral/vertical swept framing remains exact.
            a = position_at(focus[0], shot['start'], actors, events)
            b = position_at(focus[0], end, actors, events)
            camera['tracking'] = {'axis': 'Y', 'start': a[1], 'end': b[1],
                                  'mode': 'timeline_position'}
        result.append(dict(shot, end=end, camera=camera, projected_bounds=projected,
                           start_positions={a: position_at(a, shot['start'], actors, events) for a in actors},
                           end_positions={a: position_at(a, end, actors, events) for a in actors}))
    if previous_end != duration:
        fail('coverage', '$.shots', 'Shots must cover the complete scene duration.')
    return result
