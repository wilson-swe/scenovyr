"""Canonical v1 input uses scene-relative times; output uses production-absolute times."""
from copy import deepcopy
import re

from cinematic_audio.library import finite_number

MAX_DURATION = 86400
KINDS = {'walking', 'safe_open', 'door_open', 'mechanical', 'discovery', 'reveal', 'transition',
         'typing', 'door_knock'}


def _text(value, name, empty=False):
    if not isinstance(value, str) or len(value) > 10000 or (not empty and not value.strip()):
        raise ValueError(name + ' must be bounded text')


def _fields(value, required, optional=()):
    if not isinstance(value, dict) or not set(required) <= set(value) or set(value) - set(required) - set(optional):
        raise ValueError('missing or unknown fields')


def _list(value, name, limit):
    if not isinstance(value, list) or len(value) > limit:
        raise ValueError(name + ' must be a bounded list')


def _interval(value, bound):
    finite_number(value['start'], 'start')
    finite_number(value['duration'], 'duration', positive=True)
    if value['start'] + value['duration'] > bound:
        raise ValueError('interval exceeds bounds')


def validate_production(document):
    """Return a detached validated v1 document. Never coerce times or infer aliases."""
    _fields(document, {'version', 'scenes'})
    if type(document['version']) is not int or document['version'] != 1:
        raise ValueError('unsupported production version')
    _list(document['scenes'], 'scenes', 100)
    ids, event_ids, end = set(), set(), 0
    for scene in document['scenes']:
        _fields(scene, {'id', 'start', 'duration', 'description'},
                {'environment', 'tone', 'actions', 'events', 'narration', 'transition'})
        _text(scene['id'], 'scene id')
        if scene['id'] in ids:
            raise ValueError('duplicate scene id')
        ids.add(scene['id'])
        _interval(scene, MAX_DURATION)
        if scene['start'] < end:
            raise ValueError('scenes must be ordered and nonoverlapping')
        end = scene['start'] + scene['duration']
        for key in ['description', 'environment', 'tone']:
            _text(scene.get(key, ''), key, empty=True)
        if (not isinstance(scene.get('transition', 'none'), str)
                or scene.get('transition', 'none') not in {'none', 'cut', 'fade', 'dissolve'}):
            raise ValueError('unknown transition')
        for key in ['actions', 'events', 'narration']:
            entries = scene.get(key, [])
            _list(entries, key, 128)
            for entry in entries:
                if key == 'narration':
                    _fields(entry, {'start', 'duration', 'text'}, {'id', 'anchor_event_id'})
                    _text(entry['text'], 'narration text')
                    if 'anchor_event_id' in entry:
                        _text(entry['anchor_event_id'], 'anchor_event_id')
                else:
                    _fields(entry, {'kind', 'start', 'duration'}, {'id', 'contacts', 'description'})
                    if not isinstance(entry['kind'], str) or entry['kind'] not in KINDS:
                        raise ValueError('unsupported event kind')
                    if 'description' in entry:
                        _text(entry['description'], 'event description', empty=True)
                    if 'contacts' in entry and (entry['kind'] != 'walking'
                            or type(entry['contacts']) is not int or not 1 <= entry['contacts'] <= 64):
                        raise ValueError('walking contacts must be an integer from 1 to 64')
                if 'id' in entry:
                    _text(entry['id'], 'entry id')
                    if entry['id'] in event_ids:
                        raise ValueError('duplicate entry id')
                    event_ids.add(entry['id'])
                _interval(entry, scene['duration'])
    return deepcopy(document)


def tokens(text):
    return set(re.findall(r'[a-z0-9]+', text.casefold()))


def plan_audio(document, library=None):
    """Produce deterministic explained cues; absent/weak assets are never substitutes.

    Walking contacts are evenly distributed heuristics, not measured foot contact.
    Uncounted walking remains one semantic cue; T3 owns mixing, ducking and fades.
    """
    from .assets import VerifiedAssets, rank_assets
    production = validate_production(document)
    if library is not None and not isinstance(library, VerifiedAssets):
        raise ValueError('library must come from load_cache')
    result = dict(version=1, duration=0, cues=[], narration=[], warnings=[])
    for scene in production['scenes']:
        result['duration'] = max(result['duration'], scene['start'] + scene['duration'])
        for segment in scene.get('narration', []):
            result['narration'].append(dict(segment, scene_id=scene['id'],
                                            start=scene['start'] + segment['start']))

        def cue(category, start, duration, tags, reason, source=None, timing='semantic'):
            entry = dict(id=f"{scene['id']}:cue-{len(result['cues']) + 1}", scene_id=scene['id'],
                         source_event_id=source, category=category,
                         start=scene['start'] + start, duration=duration,
                         tags=tags, mood=scene.get('tone', ''),
                         description=scene['description'], loop=category == 'ambience',
                         timing=timing, status='missing', asset=None, score=None, reason=reason)
            if library is not None:
                ranked = rank_assets(entry, library)
                if ranked:
                    best = ranked[0]
                    entry.update(status=best['status'], asset=best['asset'], score=best['score'],
                                 reason=reason + '; ' + best['explanation'])
                    if not entry['loop']:
                        entry['duration'] = min(duration, best['asset']['duration'])
            if entry['status'] == 'missing':
                entry['reason'] += '; no verified eligible asset in this category'
            if entry['status'] != 'selected':
                result['warnings'].append(entry['id'] + ': ' + entry['status'])
            result['cues'].append(entry)

        context = tokens(scene['description'] + ' ' + scene.get('environment', ''))
        if 'warehouse' in context:
            cue('ambience', 0, scene['duration'], ['warehouse', 'ambience'], 'warehouse environment')
        elif scene.get('environment', '').strip():
            cue('ambience', 0, scene['duration'], sorted(tokens(scene['environment'])), 'environment bed')
        mapping = {'typing': ('environmental', ['typing', 'keyboard']),
                   'door_knock': ('doors', ['door', 'knock']),
                   'safe_open': ('doors', ['metal', 'safe', 'opening']),
                   'door_open': ('doors', ['door', 'opening']),
                   'mechanical': ('doors', ['mechanical', 'metal']),
                   'discovery': ('suspense_effects', ['discovery', 'effect']),
                   'reveal': ('metallic_impacts', ['subtle', 'cinematic', 'impact']),
                   'transition': ('transitions', ['transition'])}
        for event in scene.get('actions', []) + scene.get('events', []):
            if event['kind'] == 'walking':
                count = event.get('contacts', 1)
                for index in range(count):
                    cue('footsteps', event['start'] + index * event['duration'] / count,
                        min(.25, event['duration'] / count), ['footsteps', 'walking'],
                        'walking: evenly spaced heuristic contacts' if 'contacts' in event else 'walking: semantic cue, contacts unspecified',
                        event.get('id'), 'heuristic' if 'contacts' in event else 'semantic')
            else:
                category, tags = mapping[event['kind']]
                cue(category, event['start'], event['duration'], tags, event['kind'],
                    event.get('id'), 'explicit_event')
        if scene.get('transition', 'none') != 'none':
            duration = min(.5, scene['duration'])
            cue('transitions', scene['duration'] - duration, duration, ['transition'], 'scene transition')
    result['cues'].sort(key=lambda c: (c['start'], c['id']))
    return result
