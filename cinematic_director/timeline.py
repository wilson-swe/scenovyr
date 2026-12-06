"""Reusable, side-effect-free validation and half-open event timeline primitives."""
import math


class PlanError(ValueError):
    """First actionable diagnostic; no input or external state is modified."""

    def __init__(self, code, path, message):
        self.diagnostics = [{'code': code, 'path': path, 'message': message}]
        super().__init__(f'{code} at {path}: {message}')


def fail(code, path, message):
    raise PlanError(code, path, message)


def record(value, path, allowed, required=()):
    if not isinstance(value, dict):
        fail('structure', path, 'Expected an object.')
    unknown = set(value) - set(allowed)
    if unknown:
        fail('field', path, 'Unknown fields: ' + ', '.join(sorted(map(str, unknown))) + '.')
    for key in required:
        if key not in value:
            fail('field', path + '.' + key, 'Required field is missing.')


def sequence(value, path, nonempty=False):
    if not isinstance(value, list) or (nonempty and not value):
        fail('structure', path, 'Expected a nonempty array.' if nonempty else 'Expected an array.')
    return value


def text(value, path):
    if not isinstance(value, str) or not value.strip():
        fail('text', path, 'Expected a nonempty string.')
    return value


def finite(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def number(value, path, positive=False):
    if not finite(value) or (value <= 0 if positive else value < 0):
        fail('number', path, 'Expected a finite number ' + ('greater than zero.' if positive else 'at least zero.'))
    return value


def vector(value, path, positive=False):
    if (not isinstance(value, list) or len(value) != 3
            or any(not finite(v) or (positive and v <= 0) for v in value)):
        fail('position', path, 'Expected three positive finite dimensions.' if positive else 'Expected three finite coordinates.')
    return value


def unique_id(value, seen, kind, path):
    text(value, path)
    if value in seen:
        fail('duplicate', path, f'Duplicate {kind} id: {value}.')
    seen.add(value)


def interval(item, path, duration, kind='Event'):
    start = number(item.get('start'), path + '.start')
    length = number(item.get('duration'), path + '.duration', positive=True)
    end = start + length
    if not math.isfinite(end) or end > duration:
        fail('timing', path, f'{kind} ends after scene duration.')
    return end


def validate_timeline(events, duration):
    """Validate IDs, bounds and finish-to-start edges; return chronological copies.

    Positive durations and finish-to-start prerequisites also rule out cycles.
    Equal-time events retain author order. Intervals are [start, end).
    """
    seen = set()
    for index, event in enumerate(sequence(events, '$.events')):
        path = f'$.events[{index}]'
        record(event, path, ('id', 'action', 'actor', 'target', 'destination', 'clip',
                             'trigger', 'start', 'duration', 'depends_on'),
               ('id', 'action', 'start', 'duration', 'depends_on'))
        unique_id(event['id'], seen, 'event', path + '.id')
        interval(event, path, duration)
        deps = sequence(event['depends_on'], path + '.depends_on')
        dep_seen = set()
        for dep in deps:
            unique_id(dep, dep_seen, 'dependency', path + '.depends_on')
    by_id = {e['id']: e for e in events}
    for index, event in enumerate(events):
        for dep in event['depends_on']:
            path = f'$.events[{index}].depends_on'
            if dep not in by_id:
                fail('reference', path, f'Unknown event: {dep}.')
            prior = by_id[dep]
            if prior['start'] + prior['duration'] > event['start']:
                fail('prerequisite', path, f'Prerequisite {dep} must finish before {event["id"]} starts.')
    return sorted(enumerate(events), key=lambda pair: (pair[1]['start'], pair[0]))


def position_at(actor, time, actors, events):
    """Evaluate linear travel, holding the endpoint after each completed move."""
    position = list(actors[actor]['position'])
    for event in events:
        if event.get('actor') != actor or event['action'] not in ('move', 'approach'):
            continue
        if time < event['start']:
            break
        fraction = min(1.0, (time - event['start']) / event['duration'])
        position = [a + (b - a) * fraction for a, b in zip(event['origin'], event['destination'])]
    return position
