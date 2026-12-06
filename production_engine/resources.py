"""Existing Catalog/director adapter; isolated visual probes, no acquisition or scene binding."""
from pathlib import Path

from asset_library import Catalog, read_json, text
from asset_library.audio import AudioLibrary, select_audio
from audio_director.mixing import build_timeline
from .config import fields


def resolve(document, base_dir):
    """Return normalized options, honest selection report and mixer-ready clips.

    Required enforcement belongs to consume(), not the read-only planning command.
    Even an available catalog asset is only a proposal until an exact director
    clip survives the director's own selection, bounds and overlap checks.
    """
    fields(document, ('root', 'needs'), ('catalog', 'trusted_audio_root', 'audio_production',
            'trusted_visual_root', 'visual_bundles'), 'resources')
    options = dict(document)
    for key in ('root', 'catalog', 'trusted_audio_root', 'trusted_visual_root', 'visual_bundles'):
        if key in options:
            options[key] = str((Path(base_dir) / text(options[key])).absolute())
    needs = options['needs']
    if not isinstance(needs, list) or len(needs) > 128:
        raise ValueError('resources needs must be a bounded list')
    catalog_options = dict(trusted_audio_root=options.get('trusted_audio_root'),
        trusted_visual_root=options.get('trusted_visual_root'), visual_bundles=options.get('visual_bundles'))
    catalog = (Catalog.from_file(options['catalog'], options['root'], **catalog_options)
               if 'catalog' in options else Catalog(options['root'], **catalog_options))
    entries, ids, cue_ids = [], set(), set()
    for entry in needs:
        fields(entry, ('id', 'need', 'required'), ('cue_id', 'binding'), 'resource need')
        identity = text(entry['id'])
        if identity != entry['id'] or identity in ids or type(entry['required']) is not bool:
            raise ValueError('resource IDs must be unique and required must be boolean')
        ids.add(identity)
        if 'cue_id' in entry:
            cue_id = text(entry['cue_id'])
            if cue_id != entry['cue_id'] or cue_id in cue_ids:
                raise ValueError('resource cue IDs must be unique')
            cue_ids.add(cue_id)
        entries.append(dict(id=identity, required=entry['required'],
                            selection=catalog.select(entry['need'], limit=1),
                            ready=False, reason='No wired consumer for this selection'))
    for entry, result in zip(needs, entries):
        if 'binding' not in entry:
            continue
        from .config import coordinate
        binding = entry['binding']
        category = entry['need']['category']
        expected = {'model': {'location'}, 'material': {'target'}, 'hdri': set()}
        if (category not in expected or not isinstance(binding, dict) or
                set(binding) != expected[category] or 'cue_id' in entry):
            raise ValueError('invalid visual binding')
        if category == 'model':
            coordinate(binding['location'])
        if category == 'material':
            text(binding['target'])
        assets = result['selection']['assets']
        if result['selection']['status'] == 'available' and assets and 'visual_binding' in assets[0]:
            result['visual'] = dict(assets[0]['visual_binding'], **binding)
            result.update(ready=True, reason='Exact visual pinned and decoded; binding pending in Blender')
    clips, director = {}, None
    if 'audio_production' in options:
        if 'trusted_audio_root' not in options:
            raise ValueError('resource audio_production requires trusted_audio_root')
        root = options['trusted_audio_root']
        director = select_audio(options['audio_production'], trusted_audio_root=root)
        # Existing director regenerates selections and skips overlaps; report
        # selections are never accepted as authority by the timeline adapter.
        cache = AudioLibrary(trusted_audio_root=root)
        audio = build_timeline(director['production'], cache.library)
        cues = {cue['id']: cue for cue in director['plan']['cues']}
        actual = {clip['cue_id']: clip for clip in audio['clips']}
        for entry, result in zip(needs, entries):
            cue_id = entry.get('cue_id')
            cue, clip = cues.get(cue_id), actual.get(cue_id)
            assets = result['selection']['assets']
            if (result['selection']['status'] == 'available' and assets
                    and assets[0]['category'] == 'sound_effect' and cue and clip
                    and cue['status'] == 'selected'
                    and Path(clip['path']) == Path(options['root']) / assets[0]['path']
                    and clip['asset_id'] == cue['asset']['id']):
                result.update(ready=True, reason='Exact catalog asset survived director timeline checks')
                clips[result['id']] = clip
    report = dict(needs=entries, selected_ids=sorted({a['id'] for r in entries
                    for a in r['selection']['assets']}),
                  ready_ids=[r['id'] for r in entries if r['ready']],
                  consumed_ids=[], consumed_audio_ids=[],
                  director=director, visual_integration=(
                      'Exact visual bindings pending Blender import; animation retargeting unavailable'
                      if any('visual' in r for r in entries) else
                      'unavailable: no imports or animation retargeting'))
    return options, report, clips


def plan(path):
    return resolve(read_json(path), Path(path).absolute().parent)[1]


def consume(document, base_dir, timeline):
    options, report, clips = resolve(document, base_dir)
    # Reject before modifying even the in-memory timeline, let alone output dirs.
    unavailable = [r['id'] for r in report['needs'] if r['required'] and not r['ready']]
    if unavailable:
        raise ValueError('Required resources unavailable for consumption: ' + ', '.join(unavailable))
    if any(c['start'] + c['duration'] > timeline['duration'] for c in clips.values()):
        raise ValueError('resource audio exceeds production duration')
    timeline['clips'].extend(clips.values())
    timeline['clips'].sort(key=lambda c: (c['start'], c['asset_id']))
    report['consumed_ids'] = sorted({r['selection']['assets'][0]['id']
                                     for r in report['needs'] if r['id'] in clips})
    report['consumed_audio_ids'] = sorted({c['asset_id'] for c in clips.values()})
    timeline['resources'] = report
    limitations = [f"Resource {r['id']}: {r['selection']['status']}; not consumed"
                   for r in report['needs'] if not r['ready']]
    limitations.append(report['visual_integration'])
    return options, limitations
