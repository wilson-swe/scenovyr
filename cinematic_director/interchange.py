"""Canonical flat audio intent, independent of any audio implementation."""
from .plan import compile_plan
from .timeline import number, text


def audio_interchange(compiled, *, scene_id, scene_start=0):
    """Revalidate native plan, then convert local seconds to absolute once.

    Flat output is deliberately NOT accepted as input. No WAV, word timing or
    peer compatibility is implied; narration duration can be authored intent.
    """
    text(scene_id, '$.scene_id')
    number(scene_start, '$.scene_start')
    fields = ('version', 'asset_root', 'duration', 'objectives', 'actors', 'objects',
              'events', 'shots', 'narration', 'audio_cues')
    # Strip only compiler-owned fields, leaving author fields for validation.
    source = {k: compiled[k] for k in fields if k in compiled}
    source['events'] = [{k: v for k, v in e.items() if k not in (
        'end', 'channel', 'origin', 'clip_id') and not (k == 'destination' and e['action'] == 'approach')}
        for e in source.get('events', [])]
    source['shots'] = [{k: e[k] for k in ('id', 'kind', 'focus', 'start', 'duration')}
                       for e in source.get('shots', [])]
    for kind in ('narration', 'audio_cues'):
        source[kind] = [{k: v for k, v in e.items() if k not in ('event_id', 'time_seconds')}
                        for e in source.get(kind, [])]
    plan = compile_plan(source)
    return {'cues': [dict(id=c['id'], scene_id=scene_id,
                          time_seconds=scene_start + c['time_seconds'],
                          category=c['category'], metadata=c['metadata'],
                          **({'target': c['target']} if 'target' in c else {}))
                     for c in plan['audio_cues']],
            'narration': [dict(id=n['id'], start_seconds=scene_start + n['time_seconds'],
                               duration_seconds=n['duration_seconds'],
                               anchor_event_id=n['event_id'], offset_seconds=n['offset'])
                          for n in plan['narration']]}
