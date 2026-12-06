"""Additive production-to-engine adapter. Cue plans are reports, never authority."""
from cinematic_audio import mixer, narration as voice, schedule
from cinematic_audio.library import finite_number

from .assets import VerifiedAssets, load_cache
from .planning import _fields, _list, plan_audio


def build_timeline(document, library, *, narration=(), allow_weak=False, format='shorts'):
    """Regenerate selections; accept explicit local WAV bundles, never plan paths.

    narration items: {path, start, manifest?}; start is production-absolute.
    Planned text requires one matching whole WAV per segment. No synthesis/trim.
    One bed per layer and at most one effect at a time favor voice intelligibility.
    """
    if not isinstance(library, VerifiedAssets) or type(allow_weak) is not bool:
        raise ValueError('verified cache and boolean allow_weak required')
    plan = plan_audio(document, load_cache(library.root))
    narration = list(narration)
    _list(narration, 'narration bundles', 12800)
    bundles, intervals = [], []
    for item in narration:
        _fields(item, {'path', 'start'}, {'manifest'})
        finite_number(item['start'], 'narration start')
        loaded = voice.load_narration(item['path'], item.get('manifest'))
        bundles.append(dict(path=loaded['path'], start=item['start'], duration=loaded['duration']))
        intervals.extend([[item['start'] + a, item['start'] + b] for a, b in loaded['intervals']])
    expected = sorted((n['start'], n['duration']) for n in plan['narration'])
    actual = sorted((n['start'], n['duration']) for n in bundles)
    if expected and expected != actual:
        raise ValueError('planned narration requires matching whole narration WAV bundles')
    # Reuse the engine scheduler for narration clip/bounds/format invariants.
    timeline = schedule.build_timeline(None, duration=plan['duration'], format=format,
                                       narration=bundles)
    timeline['narration_intervals'] = sorted(intervals)
    timeline['warnings'].extend(plan['warnings'])
    timeline['provenance'] = []
    # Recheck current records immediately before converting selections to clips.
    current = {asset['id']: asset for asset in load_cache(library.root).assets()}
    occupied = {'ambience': [], 'effects': []}
    for cue in plan['cues']:
        if cue['status'] == 'missing' or (cue['status'] == 'weak' and not allow_weak):
            continue
        asset = cue['asset']
        if current.get(asset['id']) != asset:
            raise ValueError('selected asset changed before timeline consumption')
        category = cue['category']
        layer = category if category == 'ambience' else (
            'transition' if category == 'transitions' else 'foley')
        group = layer if layer == 'ambience' else 'effects'
        start, length = cue['start'], cue['duration']
        if any(start < end and start + length > begin for begin, end in occupied[group]):
            timeline['warnings'].append(cue['id'] + ': overlap skipped to protect narration')
            continue
        finite_number(start, 'cue start')
        finite_number(length, 'cue duration', positive=True)
        if start + length > timeline['duration'] or (not cue['loop'] and length > asset['duration']):
            raise ValueError('cue exceeds bounds')
        occupied[group].append((start, start + length))
        fade = min(.5 if cue['loop'] else .03, length / 2)
        gain = {'ambience': -32, 'foley': -20, 'transition': -24}[layer]
        # Scheduler cannot express an explicitly selected arbitrary-category clip;
        # preserve its engine clip shape and bounds/fade/loop invariants here.
        timeline['clips'].append(dict(asset_id=asset['id'], path=asset['path'], layer=layer,
            start=start, duration=length, loop=cue['loop'], gain_db=gain,
            fade_in=fade, fade_out=fade, cue_id=cue['id']))
        if asset not in timeline['provenance']:
            timeline['provenance'].append(asset)
        if asset['attribution']:
            timeline['attributions'].append(asset['attribution'])
    timeline['clips'].sort(key=lambda c: (c['start'], c['asset_id']))
    timeline['attributions'] = sorted(set(timeline['attributions']))
    return timeline


def mix_audio(document, library, output, *, narration=(), allow_weak=False, format='shorts'):
    """Mix fresh selections using existing ducking, mastering and decode checks."""
    timeline = build_timeline(document, library, narration=narration,
                              allow_weak=allow_weak, format=format)
    if not timeline['clips']:
        raise ValueError('at least one audible clip required; no suitable assets or narration')
    report = mixer.mix(timeline, output)
    report['provenance'] = timeline['provenance']
    return report
