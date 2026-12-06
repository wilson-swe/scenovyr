"""Compile a bounded structured narrative to an asset-independent execution plan."""
import copy
import json
import math

from .camera import plan_shots
from .timeline import (PlanError, fail, number, position_at, record, sequence,
                       text, unique_id, validate_timeline, vector)

CLIPS = {'walking': 'AN_Mixamo_Walking', 'running': 'AN_Mixamo_Running',
         'idle': 'AN_Mixamo_Idle', 'sitting': 'AN_Mixamo_Sitting',
         'stand_up': 'AN_Mixamo_Stand_Up', 'looking_around': 'AN_Mixamo_Looking_Around'}
ACTIONS = ('move', 'approach', 'stop', 'turn', 'look', 'clip', 'reaction', 'open_safe')


def _entities(plan, kind, seen):
    result = {}
    actor = kind == 'actors'
    allowed = ('id', 'asset', 'position', 'bounds', 'objective') if actor else (
        'id', 'asset', 'position', 'bounds', 'interaction_point', 'interactions')
    for index, entity in enumerate(sequence(plan.get(kind), '$.' + kind, nonempty=actor)):
        path = f'$.{kind}[{index}]'
        record(entity, path, allowed, allowed)
        unique_id(entity['id'], seen, 'entity', path + '.id')
        text(entity['asset'], path + '.asset')
        vector(entity['position'], path + '.position')
        vector(entity['bounds'], path + '.bounds', positive=True)
        if actor:
            text(entity['objective'], path + '.objective')
        else:
            vector(entity['interaction_point'], path + '.interaction_point')
            interactions = sequence(entity['interactions'], path + '.interactions')
            if interactions not in ([], ['open_safe']):
                fail('interaction', path + '.interactions', 'Supported interactions: [] or ["open_safe"].')
        result[entity['id']] = entity
    return result


def _reference(value, entities, kind, path):
    text(value, path)
    if value not in entities:
        fail('reference', path, f'Unknown {kind}: {value}.')
    return entities[value]


def _events(source, duration, actors, objects):
    compiled, channels = [], {}
    for index, event in validate_timeline(source, duration):
        path = f'$.events[{index}]'
        action = text(event['action'], path + '.action')
        if action not in ACTIONS:
            fail('action', path + '.action', f'Unsupported action {action}; choose ' + ', '.join(ACTIONS) + '.')
        _reference(event.get('actor'), actors, 'actor', path + '.actor')
        actor = event['actor']
        specific = {
            'move': {'destination', 'clip'}, 'approach': {'target', 'clip'},
            'stop': {'target'}, 'turn': {'target', 'destination'},
            'look': {'target', 'destination'}, 'clip': {'clip'},
            'reaction': {'clip', 'trigger'}, 'open_safe': {'target'}}[action]
        for field in ('target', 'destination', 'clip', 'trigger'):
            if field in event and field not in specific:
                fail('field', path + '.' + field, f'Field is not used by {action}.')
        item = dict(event, end=event['start'] + event['duration'])
        target = None
        if action in ('approach', 'stop', 'open_safe'):
            target = _reference(event.get('target'), objects, 'object', path + '.target')
        if action in ('turn', 'look'):
            if ('target' in event) == ('destination' in event):
                fail('target', path, 'Supply exactly one target entity or destination point.')
            if 'target' in event:
                _reference(event['target'], dict(objects, **actors), 'entity', path + '.target')
            else:
                vector(event['destination'], path + '.destination')
        if action in ('move', 'approach', 'clip', 'reaction'):
            clip = event.get('clip')
            if not isinstance(clip, str) or clip not in CLIPS:
                fail('clip', path + '.clip', f'Unsupported clip {clip}; choose ' + ', '.join(CLIPS) + '.')
            if action in ('move', 'approach') and clip not in ('walking', 'running'):
                fail('clip', path + '.clip', 'Movement requires walking or running.')
            item['clip_id'] = CLIPS[clip]
        if action == 'reaction':
            text(event.get('trigger'), path + '.trigger')
            if event['trigger'] not in event['depends_on']:
                fail('prerequisite', path + '.trigger', 'Reaction trigger must be listed in depends_on.')
        channel = 'gaze' if action == 'look' else 'object' if action == 'open_safe' else 'body'
        owner = event['target'] if channel == 'object' else actor
        key = (channel, owner)
        prior = channels.get(key)
        if prior and prior['end'] > event['start']:
            fail('conflict', path, f'Overlapping {channel} events {prior["id"]} and {event["id"]} on {owner}.')
        channels[key] = item
        origin = position_at(actor, event['start'], actors, compiled)
        if action in ('move', 'approach'):
            destination = target['interaction_point'] if target else event.get('destination')
            vector(destination, path + '.destination')
            if math.dist(origin, destination) <= .000001:
                fail('destination', path + '.destination', 'Movement needs a destination different from its start.')
            item.update(origin=origin, destination=list(destination))
        if action in ('stop', 'open_safe'):
            if math.dist(origin, target['interaction_point']) > .05:
                fail('reach', path, f'Actor {actor} must reach {event["target"]} interaction_point before {action} (tolerance 0.05m).')
            # An interaction cannot occur while this actor is still travelling.
            if any(e.get('actor') == actor and e['action'] in ('move', 'approach')
                   and e['start'] <= event['start'] < e['end'] for e in compiled):
                fail('reach', path, 'Interaction requires completed movement.')
        if action == 'open_safe' and 'open_safe' not in target['interactions']:
            fail('interaction', path + '.target', f'Object {event["target"]} does not support open_safe.')
        if action == 'stop':
            item['clip_id'] = CLIPS['idle']
        item['channel'] = channel
        compiled.append(item)
    # Object and body channels are independent, but an interaction pins its actor.
    # Check the complete timeline so author ordering cannot hide later travel.
    for index, event in enumerate(source):
        if event['action'] not in ('move', 'approach'):
            continue
        for interaction in compiled:
            if (interaction['action'] == 'open_safe'
                    and interaction['actor'] == event['actor']
                    and event['start'] < interaction['end']
                    and interaction['start'] < event['start'] + event['duration']):
                fail('conflict', f'$.events[{index}]',
                     f'Movement {event["id"]} overlaps interaction {interaction["id"]} for {event["actor"]}.')
    return compiled


def _anchors(items, kind, events, duration, entities):
    result, seen = [], set()
    by_id = {e['id']: e for e in events}
    for index, item in enumerate(sequence(items, '$.' + kind)):
        path = f'$.{kind}[{index}]'
        fields = ('id', 'event', 'offset', 'text', 'duration_seconds') if kind == 'narration' else (
            'id', 'event', 'offset', 'category', 'target', 'metadata')
        required = fields if kind == 'narration' else (
            'id', 'event', 'offset', 'category', 'metadata')
        record(item, path, fields, required)
        unique_id(item['id'], seen, 'anchor', path + '.id')
        event = _reference(item['event'], by_id, 'event', path + '.event')
        offset = number(item['offset'], path + '.offset')
        time = event['start'] + offset
        if time > duration:
            fail('timing', path + '.offset', 'Anchor time must lie within the scene.')
        text(item.get('text') if kind == 'narration' else item.get('category'), path + ('.text' if kind == 'narration' else '.category'))
        if kind == 'narration':
            length = number(item['duration_seconds'], path + '.duration_seconds', positive=True)
            if time + length > event['end']:
                fail('timing', path, 'Narration interval must fit inside its anchor event interval.')
        else:
            if item['category'] not in ('footsteps', 'door_open', 'reaction', 'reveal', 'transition'):
                fail('category', path + '.category', 'Choose footsteps, door_open, reaction, reveal, transition.')
            if 'target' in item:
                _reference(item['target'], entities, 'entity', path + '.target')
            if not isinstance(item['metadata'], dict):
                fail('structure', path + '.metadata', 'Expected an object.')
            length = number(item['metadata'].get('duration_seconds'), path + '.metadata.duration_seconds', positive=True)
            text(item['metadata'].get('description'), path + '.metadata.description')
            if time + length > duration:
                fail('timing', path, 'Audio cue interval must fit inside the scene.')
        result.append(dict(item, event_id=item['event'], time_seconds=time))
    return result


def compile_plan(scene):
    """Return a detached JSON-compatible plan or raise PlanError.

    No assets are opened, no prose inferred, no files written, no Blender imported.
    World positions are explicit; output is a semantic adapter contract, not proof
    of asset geometry, animation fidelity, collision clearance or render quality.
    """
    if not isinstance(scene, dict):
        fail('structure', '$', 'Provide a structured scene object; prose is not executable. See docs/CINEMATIC_DIRECTOR.md.')
    fields = ('version', 'asset_root', 'duration', 'objectives', 'actors', 'objects',
              'events', 'shots', 'narration', 'audio_cues')
    record(scene, '$', fields, fields)
    if type(scene['version']) is not int or scene['version'] != 1:
        fail('version', '$.version', 'Supported version is integer 1.')
    text(scene['asset_root'], '$.asset_root')
    duration = number(scene['duration'], '$.duration', positive=True)
    for objective in sequence(scene['objectives'], '$.objectives', nonempty=True):
        text(objective, '$.objectives')
    # Work only on detached JSON data. Reject NaN, opaque Python objects and cycles.
    try:
        plan = json.loads(json.dumps(scene, allow_nan=False))
    except (TypeError, ValueError, OverflowError, RecursionError):
        fail('json', '$', 'Scene must contain only finite JSON data without cycles.')
    seen = set()
    actors = _entities(plan, 'actors', seen)
    objects = _entities(plan, 'objects', seen)
    events = _events(plan['events'], duration, actors, objects)
    shots = plan_shots(plan['shots'], duration, actors, objects, events)
    anchors = {kind: _anchors(plan[kind], kind, events, duration, dict(objects, **actors))
               for kind in ('narration', 'audio_cues')}
    result = dict(plan, events=events, shots=shots, **anchors)
    result.update(render={'width': 540, 'height': 960, 'fps': 30, 'engine': 'BLENDER_EEVEE_NEXT'},
                  final_positions={a: position_at(a, duration, actors, events) for a in actors},
                  continuity={'coordinates': 'world_metres_Z_up', 'camera_side': 'negative_Y',
                              'interpolation': 'linear', 'reach_tolerance_m': .05})
    try:
        json.dumps(result, allow_nan=False)
    except (ValueError, OverflowError):
        fail('geometry', '$', 'Derived geometry is nonfinite; reduce coordinate magnitudes.')
    return copy.deepcopy(result)
