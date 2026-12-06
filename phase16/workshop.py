"""Local production commands for El taller del eco; no implicit previews or render."""
import argparse
import json
from pathlib import Path
import sys
import wave

from asset_library import Catalog
from cinematic_audio.__main__ import read_json, write_json
from cinematic_audio.narration import load_narration
from production_engine import pipeline

HERE = Path(__file__).resolve().parent
FPS = 30
KNOCK_START = 0.2
KNOCK_DURATION = 1.473922902494331
MOVE_END = 8.5
SHOT_NAMES = ('Umbral', 'Pasillo', 'Banco', 'Aguja', 'Salida')
CAPTIONS = (
    'El taller llevaba veinte años cerrado.\nPero algo golpeó desde dentro.',
    'La investigadora siguió el eco\nhasta el último banco.',
    'Sobre el banco, una aguja de latón\nseguía girando.',
    'No marcaba la hora.\nSeñalaba hacia la puerta.',
)


def cut_plan(samples, rate):
    """Frame-exact cuts and whole-utterance intervals from measured PCM counts."""
    if len(samples) != 4 or type(rate) is not int or rate < FPS or rate % FPS or any(
            type(n) is not int or n <= 0 for n in samples):
        raise ValueError('Expected four nonempty PCM phrases at a 30-divisible sample rate')
    samples_per_frame = rate // FPS
    start = 57  # knock resolves before the narrator enters
    phrases = []
    for n in samples:
        end = (start * samples_per_frame + n) / rate
        phrases.append(dict(start_frame=start, start=start / FPS, end=end, samples=n))
        start += (n + samples_per_frame - 1) // samples_per_frame + 9
    frames = start + 25
    if not 15 * FPS <= frames <= 25 * FPS:
        raise ValueError('Measured workshop timeline must be 15–25 seconds')
    cuts = [0, phrases[0]['start_frame'], *(p['start_frame'] for p in phrases[1:]), frames]
    if any(b <= a for a, b in zip(cuts, cuts[1:])):
        raise ValueError('Measured phrases do not support the planned five cuts')
    shots = [dict(name=name, first=a + 1, last=b, preview=(a + b + 1) // 2)
             for name, a, b in zip(SHOT_NAMES, cuts, cuts[1:])]
    return dict(frames=frames, phrases=phrases, shots=shots)


def request_resources(media_root, draft, duration):
    examples = media_root / 'examples/phase15'
    visual_root = media_root / 'assets/acquired/phase15'
    audio_root = media_root / 'assets/audio-cache/commons'
    descriptor = examples / 'visual-bundles.json'
    audio = read_json(examples / 'permanent-audio-resources.json')
    audio_needs = {need['id']: need for need in audio['needs']}
    bindings = dict(workshop={}, power_box_01={'location': [-2.3, -.65, 1.1]},
                    industrial_pipe_lamp={'location': [1.9, 2.9, 2.3]},
                    concrete_floor_01={'target': 'WorkshopSlab'})
    catalog = Catalog(media_root, trusted_visual_root=visual_root,
                      visual_bundles=descriptor, trusted_audio_root=audio_root)
    visual = {a['subcategory']: a for a in read_json(examples / 'visual-manifest.json')['assets']}
    catalog.ingest({'assets': [dict(visual[key], path=str(
        (visual_root / 'polyhaven' / visual[key]['path']).relative_to(media_root))) for key in bindings]})
    catalog.ingest(read_json(examples / 'permanent-audio-catalog.json'))
    catalog_path = draft / 'catalog.json'
    catalog.save(catalog_path)
    needs = [dict(id=key, required=True, binding=binding, need=dict(
        category=visual[key]['category'], subcategory=key, tags=visual[key]['tags'],
        scene_types=[], actions=[], technical={})) for key, binding in bindings.items()]
    needs += [dict(audio_needs[key], cue_id=f'workshop:cue-{i}')
              for i, key in enumerate(('wind', 'door_knock'), 1)]
    return dict(root=str(media_root), catalog=str(catalog_path), trusted_audio_root=str(audio_root),
                trusted_visual_root=str(visual_root), visual_bundles=str(descriptor), needs=needs,
                audio_production=dict(version=1, scenes=[dict(id='workshop', start=0,
                    duration=duration, description='A sealed industrial shop answers with a knock.',
                    environment='howling wind', events=[dict(id='knock', kind='door_knock',
                    start=KNOCK_START, duration=KNOCK_DURATION)])]))


def prepare(voice_root, draft, asset_root, media_root):
    draft = pipeline.run_path(draft, new=True)
    voice_root = pipeline.run_path(voice_root)
    sources, counts, pcm = {}, [], []
    for index, caption in enumerate(CAPTIONS, 1):
        bundle = voice_root / f'voice-{index:02}' / 'audio/narration'
        wav, manifest, original = (bundle / name for name in ('narration.wav', 'manifest.json', 'original.txt'))
        info = load_narration(wav, manifest)
        if (' '.join(original.read_text(encoding='utf-8').split()) != caption.replace('\n', ' ')
                or info['metadata']['audio']['sha256'] != pipeline.digest(wav)):
            raise ValueError('Narration source does not match this workshop phrase')
        with wave.open(str(wav), 'rb') as reader:
            if (reader.getnchannels(), reader.getsampwidth(), reader.getframerate()) != (1, 2, 24000):
                raise ValueError('Workshop narration requires 24 kHz mono PCM16')
            pcm.append(reader.readframes(info['frames']))
        counts.append(info['frames'])
        sources.update({str(path): pipeline.digest(path) for path in (wav, manifest, original)})
    rate = 24000
    plan = cut_plan(counts, rate)
    duration = plan['frames'] / FPS
    if not plan['shots'][2]['first'] <= round(MOVE_END * FPS) + 1 <= plan['shots'][2]['last']:
        raise ValueError('Narration timing does not place the walking stop in Pasillo/Banco continuity')
    draft.mkdir()
    overlays, intervals = [], []
    narration = draft / 'narration.wav'
    with narration.open('xb') as stream, wave.open(stream, 'wb') as writer:
        writer.setparams((1, 2, rate, 0, 'NONE', 'not compressed'))
        position = 0
        for cue, caption, chunk in zip(plan['phrases'], CAPTIONS, pcm):
            start = cue['start_frame'] * (rate // FPS)
            writer.writeframesraw(bytes((start - position) * 2))
            writer.writeframesraw(chunk)
            position = start + cue['samples']
            intervals.append([cue['start'], cue['end']])
            overlays.append(dict(kind='subtitle', text=caption, start=cue['start'], end=cue['end'],
                                 style=dict(safe=[.075, .17, .86, .285], animation='none', size=.028)))
    metadata = draft / 'narration.json'
    write_json(metadata, dict(status='complete', segments=intervals, source_sha256=sources,
        timing='PCM phrase bounds, including pauses within each generated utterance; not word alignment'))
    # Procedural workshop + one validated collection (no station/safe scene).
    config = dict(version=1, asset_root=str(asset_root), profile='shorts_preview', duration=duration,
        fps=FPS, engine='BLENDER_EEVEE_NEXT', environment=dict(assets=[dict(
            id='IV_ServicePipe', location=[-2.65, 2.25, 0])]),
        character=dict(id='CH_MixamoMannequin', animation='walking', start=[0, -7.72, 0],
                       destination=[0, .03, 0], idle_tail=duration - MOVE_END),
        camera=dict(preset='full_body', lens_mm=32), overlays=dict(version=1, events=overlays),
        audio=dict(manifest=str(HERE / 'empty-audio.json'), narration=str(narration),
                   metadata=str(metadata), events=[], allow_technical_placeholders=False),
        resources=request_resources(media_root, draft, duration))
    write_json(draft / 'cuts.json', plan)
    write_json(draft / 'request.json', config)
    return dict(status='prepared', draft=str(draft), frames=plan['frames'], duration=duration)


def verify_pins(pins):
    for path, expected in pins.items():
        if pipeline.digest(path) != expected:
            raise ValueError('Workshop preflight input changed: ' + path)


def preflight(draft, run, blender=None):
    draft = pipeline.run_path(draft)
    run = pipeline.run_path(run, new=True)
    request = draft / 'request.json'
    raw = read_json(request)
    metadata = Path(raw['audio']['metadata'])
    pins = read_json(metadata)['source_sha256']
    paths = [request, draft / 'cuts.json', metadata, raw['resources']['visual_bundles'],
             HERE / 'workshop.py', HERE / 'blender_workshop.py']
    pins.update({str(path): pipeline.digest(path) for path in paths})
    verify_pins(pins)
    result = pipeline.build(request, run, blender)
    composition = read_json(run / 'composition.json')
    pins.update({str(run / name): pipeline.digest(run / name)
                 for name in ('composition.json', 'timeline.json', 'inputs.json')})
    verify_pins(pins)
    write_json(run / 'workshop-preflight.json', dict(pins=pins, shots=composition['shots']))
    return dict(result, shots=composition['shots'])


def ready(run):
    run = pipeline.run_path(run)
    verify_pins(read_json(run / 'workshop-preflight.json')['pins'])
    verify_pins(read_json(run / 'inputs.json'))
    return run


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    prep = commands.add_parser('prepare', help='Assemble measured phrasing, story and references; no Blender')
    for name in ('voice-root', 'draft', 'asset-root', 'media-root'):
        prep.add_argument('--' + name, required=True, type=Path)
    check = commands.add_parser('preflight', help='Validate and build one new static scene, never render')
    check.add_argument('--draft', required=True, type=Path)
    check.add_argument('--blender', help=pipeline.BLENDER_HELP)
    for command, help_text in [('preflight', None), ('preview', 'Render one five-shot inspection strip'),
            ('approve-preview', 'Record explicit approval after inspecting that strip'),
            ('produce', 'Render and verify one complete attempt; approval required')]:
        (check if help_text is None else commands.add_parser(command, help=help_text)).add_argument(
            '--run', required=True, type=Path)
    commands.choices['approve-preview'].add_argument('--sha256', required=True)
    args = parser.parse_args(argv)
    adapter = pipeline.ADAPTER
    pipeline.ADAPTER = HERE / 'blender_workshop.py'
    try:
        if args.command == 'prepare':
            result = prepare(args.voice_root, args.draft, args.asset_root.resolve(), args.media_root.resolve())
        elif args.command == 'preflight':
            result = preflight(args.draft, args.run, args.blender)
        elif args.command == 'approve-preview':
            result = pipeline.approve_preview(ready(args.run), args.sha256)
        else:
            result = getattr(pipeline, args.command)(ready(args.run))
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (ValueError, OSError, KeyError, TypeError, wave.Error) as error:
        print(f'error: {error}', file=sys.stderr)
        return 2
    finally:
        pipeline.ADAPTER = adapter
    return 0


if __name__ == '__main__':
    sys.exit(main())
