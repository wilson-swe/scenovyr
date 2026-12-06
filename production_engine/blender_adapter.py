"""Blender-only composition seam; never invoke shorts_production.build_demo."""
from dataclasses import asdict
import json
from pathlib import Path
import sys

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / 'scripts'))


def bind_assets(root):
    """Bind constants AND captured defaults, before movement imports its aliases.

    These overrides live only in this fresh Blender subprocess. Original loaders,
    catalogs, derivative actions and assets remain unchanged on disk.
    """
    import load_vault_asset as vault
    import load_mannequin_asset as mannequin
    import load_animation_asset as animation
    vault.MANIFEST = root / 'assets/industrial-vault-v1/manifest.json'
    vault.LIBRARY = vault.MANIFEST.with_name('library.blend')
    mannequin.BUNDLE = root / 'assets/characters/mixamo-mannequin-v1'
    animation.BUNDLE = root / 'assets/animations/mixamo-animation-catalog-v1'
    for name in ('catalog', 'clip_entry', 'load_action', 'apply_action'):
        function = getattr(animation, name)
        # Preserve positional calls between loaders: partial(bundle=...) would
        # supply bundle twice when clip_entry calls catalog(bundle).
        function.__defaults__ = (*function.__defaults__[:-1], animation.BUNDLE)
    import movement_controller as movement
    movement.ROOT = root
    movement.WALK = root / 'projects/phase6-walking-quality/demo-v2/reusable.blend'
    return vault, movement


def build(run):
    import bpy
    from mathutils import Vector
    from cinematic_audio.__main__ import read_json, write_json
    from production_engine.config import load_request
    from scripts.shorts_core import apply_profile
    from scripts.shorts_camera import SafeZone, create_tracking_camera
    from scripts.shorts_overlay import create_overlays
    from scripts.shorts_production import adapt_events, project_important

    config, timeline, _ = load_request(run / 'request.json')
    if 'station_story' in config:
        from phase12c.blender import build as build_station
        return build_station(run, config)
    if 'narrative' in config:
        from phase12a.blender import build as build_story
        return build_story(run, config)
    vault, movement = bind_assets(Path(config['asset_root']))
    scene = bpy.data.scenes.new('IntegratedProduction')
    bpy.context.window.scene = scene
    apply_profile(scene, config['profile'])
    # Eevee's identifier changed again in Blender 5.x. Both are Eevee,
    # never a silent fallback to Cycles or Workbench.
    try:
        scene.render.engine = 'BLENDER_EEVEE_NEXT'
    except TypeError:
        scene.render.engine = 'BLENDER_EEVEE'
    scene.unit_settings.system = 'METRIC'
    scene.unit_settings.scale_length = 1
    scene.frame_start, scene.frame_end = 1, round(config['duration'] * config['fps'])
    scene.render.image_settings.file_format = 'PNG'
    scene.render.film_transparent = False
    scene.render.threads_mode = 'FIXED'
    scene.render.threads = 2
    for asset in config['environment']['assets']:
        vault.load_asset(asset['id'], location=asset['location'], scene=scene)
    clips = movement.prepare_clips(scene)
    character = config['character']
    actor = movement.move(character['start'], character['destination'],
                          config['duration'] - character['idle_tail'], character['animation'],
                          clips=clips, scene=scene, idle_tail=character['idle_tail'])
    # Real keyed deformation + root movement, not procedural humanoid geometry.
    samples = tuple(sorted({1, max(2, scene.frame_end // 2), scene.frame_end}))
    rig = create_tracking_camera(scene, [actor['mesh']], samples,
                                 preset=config['camera']['preset'],
                                 lens_mm=config['camera']['lens_mm'],
                                 safe_zone=SafeZone(.18, .74, .34, .73))
    scene.camera = rig.camera
    rig.camera.data.clip_start = .01
    rig.camera.data.clip_end = max(100, rig.camera.data.clip_end)
    protected, _ = project_important(scene, rig.camera, {'mannequin': actor['mesh']}, samples)
    _, events = adapt_events(config['overlays'])
    overlays = create_overlays(scene, rig.camera, events, protected=protected)
    if overlays.plan.suppressed:
        raise ValueError('required overlays suppressed: ' + str(overlays.plan.suppressed))
    world = bpy.data.worlds.new('IntegratedWorld')
    world.use_nodes = True
    world.node_tree.nodes['Background'].inputs['Color'].default_value = (.07, .09, .14, 1)
    world.node_tree.nodes['Background'].inputs['Strength'].default_value = .4
    scene.world = world
    resources = None
    if 'resources' in config:
        from production_engine.visual_assets import apply_resources
        resources = apply_resources(config['resources'], run, scene, expected=timeline['resources'])
        audio_report = timeline['resources']
        resources['consumed_audio_ids'] = audio_report['consumed_audio_ids']
        resources['consumed_ids'] = sorted(set(resources['consumed_ids'] + audio_report['consumed_ids']))
    center = (Vector(character['start']) + Vector(character['destination'])) / 2
    for name, offset, power, size in (
            ('Key', (1, -4, 6), 1500, 6), ('Fill', (-4, -2, 3), 700, 5), ('Rim', (1, 3, 5), 1800, 5)):
        data = bpy.data.lights.new('Integration' + name, 'AREA')
        data.energy, data.size = power, size
        obj = bpy.data.objects.new(data.name, data)
        scene.collection.objects.link(obj)
        obj.location = center + Vector(offset)
        obj.rotation_euler = (center + Vector((0, 0, 1)) - obj.location).to_track_quat('-Z', 'Y').to_euler()
    roots = []
    deformation = []
    baseline = None
    for frame in samples:
        scene.frame_set(frame)
        bpy.context.view_layer.update()
        evaluated = actor['mesh'].evaluated_get(bpy.context.evaluated_depsgraph_get())
        points = [evaluated.matrix_world @ v.co for v in evaluated.data.vertices]
        if baseline is None:
            baseline = [p.copy() for p in points]
        roots.append({'frame': frame, 'location': list(actor['root'].location)})
        deformation.append({'frame': frame, 'max_world_vertex_delta_m': max((p - q).length for p, q in zip(points, baseline))})
    if character['start'] != character['destination'] and (Vector(roots[-1]['location']) - Vector(roots[0]['location'])).length < .01:
        raise ValueError('moving character has no measured root displacement')
    # Measure adjacent-frame root displacement (not skeletal/skin continuity).
    jumps = []
    previous = None
    for frame in range(1, scene.frame_end + 1):
        scene.frame_set(frame)
        position = actor['root'].location.copy()
        if previous is not None:
            jumps.append({'time': (frame - 1) / config['fps'], 'magnitude': (position - previous).length})
        previous = position
    cues = []
    for placement in overlays.plan.placements:
        if placement.kind not in ('subtitle', 'caption'):
            continue
        rect = placement.rect
        cues.append({'start': placement.start, 'end': placement.end, 'text': placement.text,
                     'x': rect.x0, 'y': rect.y0, 'width': rect.width, 'height': rect.height})
    report = {'scene': scene.name, 'profile': config['profile'], 'engine': scene.render.engine,
              'frames': scene.frame_end, 'camera_samples': list(samples),
              'root_samples': roots, 'mesh_samples': deformation,
              'calibration': {k: {'period': v['period'], 'fidelity': v['fidelity'],
                                 'stance_speed_m_s': v.get('stance_speed_m_s')} for k, v in clips.items()},
              'overlay_plan': asdict(overlays.plan),
              'subtitles': {'provenance': {'method': 'blender-actual-font-overlay-plan-v1',
                                         'source': str(run / 'scene.blend'),
                                         'limitations': ['Layout plan, not OCR verification of rendered frames.']}, 'cues': cues},
              'animation': {'provenance': {'method': 'blender-root-adjacent-frame-displacement-v1',
                                         'source': str(run / 'scene.blend'),
                                         'limitations': ['Root translation only; not skin continuity or foot sliding.']},
                            'discontinuities': jumps},
              'limitations': ['Camera protection sampled only at three poses.',
                              'No collision solver, foot-slide certification or cinematic approval.',
                              'Running/idle preparation uses original FBX and requires Blender numpy.']}
    if resources is not None:
        report['resources'] = resources
    scene.frame_set(1)
    scene.render.filepath = str(run / 'frames' / '') + '/'
    write_json(run / 'composition.json', report)
    bpy.data.libraries.write(str(run / 'scene.blend'), {scene}, path_remap='ABSOLUTE')


def load_scene(run):
    import bpy
    from production_engine.visual_assets import validate_saved_resources
    validate_saved_resources(run)
    with bpy.data.libraries.load(str(run / 'scene.blend'), link=False) as (available, loaded):
        if 'IntegratedProduction' not in available.scenes:
            raise ValueError('integrated scene missing')
        loaded.scenes = ['IntegratedProduction']
    scene = loaded.scenes[0]
    bpy.context.window.scene = scene
    return scene


def render(run, preview=False):
    import bpy
    scene = load_scene(run)
    if preview:
        from cinematic_audio.__main__ import read_json
        config = read_json(run / 'request.json')
        if 'station_story' in config:
            from phase12c.blender import preview as preview_station
            return preview_station(run, scene)
        if 'narrative' in config:
            from phase12a.blender import preview as preview_story
            return preview_story(run, scene)
        # Exactly one small still; temporary percentage preserves the fitted aspect.
        scene.render.resolution_percentage = max(1, 32000 // max(scene.render.resolution_x, scene.render.resolution_y))
        scene.frame_set(min(scene.frame_end, 31))
        scene.render.filepath = str(run / 'preview.png')
        bpy.ops.render.render(write_still=True, scene=scene.name)
    else:
        scene.render.resolution_percentage = 100
        scene.render.filepath = str(run / 'frames') + '/'
        # Blender default frame padding is four digits; request six explicitly.
        scene.render.filepath += '######'
        bpy.ops.render.render(animation=True, scene=scene.name)


if __name__ == '__main__':
    command, directory = sys.argv[sys.argv.index('--') + 1:]
    run = Path(directory).resolve()
    if command == 'build':
        build(run)
    elif command in ('preview', 'render'):
        render(run, preview=command == 'preview')
    else:
        raise ValueError('unknown Blender adapter command')
