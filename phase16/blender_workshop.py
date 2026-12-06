"""Blender-only production layout for El taller del eco (local and read-only inputs)."""
import math
from pathlib import Path
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import bpy
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Vector

from cinematic_audio.__main__ import read_json, write_json
from production_engine.blender_adapter import bind_assets, load_scene, render
from production_engine.config import load_request
from production_engine.pipeline import execute, executable
from production_engine.visual_assets import apply_resources
from scripts.shorts_core import apply_profile
from scripts.shorts_overlay import create_overlays
from scripts.shorts_production import adapt_events


DIAL = (0, 1.58, 1.075)
DOOR = (0, -8.69, 1.55)


def material(name, color, *, metal=0, rough=.5, wear=0):
    value = bpy.data.materials.new(name)
    value.diffuse_color = (*color, 1)
    value.use_nodes = True
    nodes, links = value.node_tree.nodes, value.node_tree.links
    surface = nodes.get('Principled BSDF')
    surface.inputs['Base Color'].default_value = (*color, 1)
    surface.inputs['Metallic'].default_value = metal
    surface.inputs['Roughness'].default_value = rough
    if wear:
        noise = nodes.new('ShaderNodeTexNoise')
        coords = nodes.new('ShaderNodeTexCoord')
        links.new(coords.outputs['Object'], noise.inputs['Vector'])
        noise.inputs['Scale'].default_value = 23
        ramp = nodes.new('ShaderNodeValToRGB')
        ramp.color_ramp.elements[0].color = (*(c * .37 for c in color), 1)
        ramp.color_ramp.elements[1].color = (*(c * 1.28 for c in color), 1)
        links.new(noise.outputs['Fac'], ramp.inputs[0])
        links.new(ramp.outputs['Color'], surface.inputs['Base Color'])
        bump = nodes.new('ShaderNodeBump')
        bump.inputs['Strength'].default_value = wear
        bump.inputs['Distance'].default_value = .017
        links.new(noise.outputs['Fac'], bump.inputs['Height'])
        links.new(bump.outputs[0], surface.inputs['Normal'])
    return value


def finish(name, mat, bevel):
    obj = bpy.context.object
    obj.name = name
    if mat:
        obj.data.materials.append(mat)
    if bevel:
        mod = obj.modifiers.new('Worked edges', 'BEVEL')
        mod.width, mod.segments = bevel, 3
        obj.modifiers.new('Face normals', 'WEIGHTED_NORMAL')
    return obj


def box(name, at, size, mat=None, bevel=.01):
    bpy.ops.mesh.primitive_cube_add(size=1, location=at)
    bpy.context.object.dimensions = size
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    return finish(name, mat, bevel)


def cylinder(name, at, radius, depth, mat, sides=48):
    bpy.ops.mesh.primitive_cylinder_add(vertices=sides, radius=radius, depth=depth, location=at)
    return finish(name, mat, .003 if radius > .03 else .001)


def room(scene, turn_start, turn_stop):
    brick = material('Soot and mortar', (.12, .105, .082), wear=.37)
    wall_nodes = brick.node_tree.nodes
    masonry = wall_nodes.new('ShaderNodeTexBrick')
    xyz = wall_nodes.new('ShaderNodeSeparateXYZ')
    uvw = wall_nodes.new('ShaderNodeCombineXYZ')
    links = brick.node_tree.links
    links.new(wall_nodes.get('Texture Coordinate').outputs['Object'], xyz.inputs[0])
    links.new(xyz.outputs['Y'], uvw.inputs['X'])
    links.new(xyz.outputs['Z'], uvw.inputs['Y'])
    links.new(uvw.outputs[0], masonry.inputs['Vector'])
    masonry.inputs['Scale'].default_value = 1
    masonry.inputs['Brick Width'].default_value = .29
    masonry.inputs['Row Height'].default_value = .105
    masonry.inputs['Mortar Size'].default_value = .009
    masonry.inputs['Color1'].default_value = (.16, .085, .046, 1)
    masonry.inputs['Color2'].default_value = (.065, .047, .035, 1)
    masonry.inputs['Mortar'].default_value = (.05, .047, .041, 1)
    links.new(masonry.outputs['Color'], wall_nodes.get('Principled BSDF').inputs['Base Color'])
    plaster = material('Spalled rear stucco', (.12, .125, .11), wear=.35)
    steel = material('Oiled blue-gray steel', (.045, .075, .082), metal=.73, wear=.23)
    rubber = material('Oily green enamel', (.045, .088, .078), metal=.4, wear=.42)
    brass = material('Oxidized lathe-turned brass', (.38, .205, .065), metal=.81, rough=.28, wear=.14)
    index = material('Ivory index marks', (.74, .59, .34), rough=.38)
    dial = material('Black ceramic dial', (.019, .021, .016), rough=.25)
    amber = material('Needle tip enamel', (.58, .095, .022), metal=.35, rough=.23)
    box('WorkshopSlab', (0, -2.2, -.1), (6.5, 14.6, .2), bevel=0)
    floor = bpy.context.object
    for loop in floor.data.loops:
        co = floor.data.vertices[loop.vertex_index].co
        floor.data.uv_layers.active.data[loop.index].uv = (co.x / 1.6, co.y / 1.6)
    for side in (-1, 1):
        box('Long brick skin', (side * 3.2, -2.2, 2.05), (.26, 14.55, 4.1), brick)
        box('Skirting', (side * 3.03, -2.2, .17), (.12, 14, .34), plaster)
        for y in (-7.5, -4.4, -1.1, 2.5, 4.45):
            box('Riveted upright', (side * 3, y, 2.03), (.21, .24, 4.06), steel)
            box('Roof truss tie', (0, y, 3.86), (6.25, .16, .30), steel)
            box('Column shoe', (side * 3, y, .065), (.37, .38, .13), steel)
    box('Interior far wall', (0, 5.03, 2.0), (6.5, .26, 4.0), plaster)
    for x in (-2.14, 2.14):
        box('Entrance flank', (x, -8.88, 2.0), (2.28, .25, 4.0), plaster)
    box('Entrance lintel', (0, -8.88, 3.35), (2.0, .3, 1.32), plaster)
    for x in (-.48, .48):
        box('Weathered roller-door leaf', (x, -8.79, 1.36), (.938, .13, 2.72), rubber)
        for row in range(22):
            box('Horizontal pressed panel seam', (x, -8.71, .12 * row + .08), (.932, .045, .027), steel, .004)
    for x in (-1.01, 1.01):
        box('Door rail', (x, -8.68, 1.37), (.097, .13, 2.74), steel)
    # Visible cool light through the closed door’s narrow center seam.
    gap = material('Daylight beyond slit', (.15, .245, .37))
    bsdf = gap.node_tree.nodes.get('Principled BSDF')
    bsdf.inputs['Emission Color'].default_value = (.24, .47, .84, 1)
    bsdf.inputs['Emission Strength'].default_value = 1.7
    box('Exterior light line', (0, -8.99, 1.31), (.03, .025, 2.62), gap, 0)
    box('Bench work surface', (0, 1.69, .994), (2.2, 1.0, .113), steel, .035)
    box('Bench lower brace', (0, 1.69, .24), (2.05, .82, .055), steel)
    for x in (-.97, .97):
        for y in (1.25, 2.13):
            box('Bench angle leg', (x, y, .47), (.093, .093, .94), rubber)
    for x in (-.61, .64):
        for j in range(3):
            cylinder('Loose turned spacer', (x + .058 * j, 1.86 + j * .061, 1.059), .025, .018, brass, 12)
    for i in range(3):
        box('Rear metal cabinet', (-1.95 + .8*i, 4.56, .86), (.72, .61, 1.72), rubber, .028)
        for j in range(5):
            box('Cabinet drawer face', (-1.95 + .8*i, 4.24, .35 + .24*j), (.63, .055, .205), steel)
            box('Drawer pull', (-1.95 + .8*i, 4.19, .35 + .24*j), (.22, .055, .03), brass)
    cylinder('Mystery instrument brass body', DIAL, .257, .069, brass, 80)
    cylinder('Ceramic inset', (0, DIAL[1], 1.109), .222, .014, dial, 80)
    for i in range(24):
        angle = i * math.tau / 24
        length = .036 if i % 6 == 0 else .019
        at = (.193 * math.cos(angle), DIAL[1] + .193 * math.sin(angle), 1.119)
        box('Engraved scale mark', at, (length, .006, .005), index, .001).rotation_euler.z = angle
    for x in (-.17, .17):
        for y in (-.17, .17):
            cylinder('Brass rim screw', (x, DIAL[1] + y, 1.112), .009, .006, steel, 12)
    center = Vector((0, DIAL[1], 1.134))
    mesh = bpy.data.meshes.new('Tapered directional needle')
    mesh.from_pydata([(0, -.176, 0), (.026, .022, 0), (0, .083, 0), (-.026, .022, 0)], [], [(0, 1, 2, 3)])
    mesh.materials.append(amber)
    needle = bpy.data.objects.new('Needle points to entrance along minus Y at rest', mesh)
    scene.collection.objects.link(needle)
    needle.location = center
    needle.modifiers.new('Stamped metal thickness', 'SOLIDIFY').thickness = .007
    for frame, radians in ((1, 0), (turn_start, math.tau * 2.2), (turn_stop, math.tau * 4),
                           (scene.frame_end, math.tau * 4)):
        needle.rotation_euler.z = radians
        needle.keyframe_insert('rotation_euler', frame=frame)
    cylinder('Needle axle boss', (0, DIAL[1], 1.14), .029, .026, brass)


def aim(obj, position, subject):
    obj.location = position
    obj.rotation_euler = (Vector(subject) - obj.location).to_track_quat('-Z', 'Y').to_euler()


def area(scene, name, position, target, energy, size, color):
    data = bpy.data.lights.new(name, 'AREA')
    data.energy, data.size, data.color = energy, size, color
    obj = bpy.data.objects.new(name, data)
    scene.collection.objects.link(obj)
    aim(obj, position, target)


def camera(scene, shot, lens):
    data = bpy.data.cameras.new(shot['name'])
    data.lens, data.clip_start, data.clip_end = lens, .04, 55
    obj = bpy.data.objects.new(shot['name'], data)
    scene.collection.objects.link(obj)
    marker = scene.timeline_markers.new(shot['name'], frame=shot['first'])
    marker.camera = obj
    return obj


def camera_rigs(scene, shots, actor):
    locations = (
        # Inside the threshold, the lens looks diagonally back across the door;
        # the walking path is outside this view from the first frame.
        ('Umbral', 36, (1.82, -7.88, 1.60), DOOR),
        ('Pasillo', 37, None, None),
        ('Banco', 28, (2.53, -.82, 1.75), (0, .65, 1.12)),
        ('Aguja', 42, (.55, 2.17, 1.76), (0, 1.58, 1.09)),
        # Rear-right elevation separates the far door, actor and near dial by parallax.
        ('Salida', 28, (2.01, 4.7, 2.50), (-.93, -3.18, 1.16)),
    )
    cameras = []
    for shot, (name, lens, position, subject) in zip(shots, locations):
        if shot['name'] != name:
            raise ValueError('Unexpected workshop cut order')
        cam = camera(scene, shot, lens)
        cameras.append(cam)
        if position:
            aim(cam, position, subject)
        else:
            # Calibrated rig movement leads the camera, not vice versa.
            aim(cam, (1.52, 2.14, 1.63), (0, .09, .97))
            follow = cam.constraints.new('COPY_LOCATION')
            follow.target = actor['root']
            follow.use_x = follow.use_z = False
            follow.use_offset = True
        if name == 'Umbral':
            cam.data.dof.use_dof = True
            cam.data.dof.focus_distance = (Vector(DOOR) - cam.location).length
            cam.data.dof.aperture_fstop = 3.5
    return cameras


def build(run):
    config, timeline, _ = load_request(run / 'request.json')
    plan = read_json(Path(config['audio']['metadata']).with_name('cuts.json'))
    shots = plan['shots']
    if timeline['warnings'] or timeline['resources']['consumed_audio_ids'] != ['commons-16918997', 'commons-34803865']:
        raise ValueError('Workshop requires only validated wind and knock alongside narration')
    if sorted(c['layer'] for c in timeline['clips']) != ['ambience', 'foley', 'narration']:
        raise ValueError('Unexpected workshop audio tracks')
    if timeline['narration_intervals'] != [[p['start'], p['end']] for p in plan['phrases']]:
        raise ValueError('Measured narration intervals changed after scheduling')
    scene = bpy.data.scenes.new('IntegratedProduction')
    bpy.context.window.scene = scene
    apply_profile(scene, config['profile'])
    try:
        scene.render.engine = 'BLENDER_EEVEE_NEXT'
    except TypeError:
        scene.render.engine = 'BLENDER_EEVEE'
    scene.frame_start, scene.frame_end = 1, plan['frames']
    scene.unit_settings.system = 'METRIC'
    scene.render.image_settings.file_format = 'PNG'
    scene.render.image_settings.color_mode = 'RGB'
    scene.render.threads_mode, scene.render.threads = 'FIXED', 2
    if hasattr(scene.eevee, 'taa_render_samples'):
        scene.eevee.taa_render_samples = 16
    scene.view_settings.view_transform = 'AgX'
    room(scene, shots[3]['first'], shots[4]['first'])
    vault, movement = bind_assets(Path(config['asset_root']))
    for asset in config['environment']['assets']:
        vault.load_asset(asset['id'], location=asset['location'], scene=scene)
    resources = apply_resources(config['resources'], run, scene, expected=timeline['resources'])
    resources['consumed_audio_ids'] = timeline['resources']['consumed_audio_ids']
    resources['consumed_ids'] = sorted(set(resources['consumed_ids'] + timeline['resources']['consumed_ids']))
    if resources['consumed_ids'] != timeline['resources']['selected_ids']:
        raise ValueError('A planned Phase 15 source was not consumed')
    scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value = .24
    area(scene, 'Cold door spill', (-1.1, -7.55, 2.8), DOOR, 185, 2.1, (.57, .74, 1))
    area(scene, 'Soft skylight in aisle', (1.1, -4.1, 3.66), (0, -3, 1.05), 312, 3, (.56, .74, 1))
    area(scene, 'Rear blue bounce', (1.6, 4.33, 2.91), (-.5, 1.2, .87), 255, 2.6, (.57, .70, 1))
    area(scene, 'Amber inspection pool', (-.77, 1.12, 2.55), (0, 1.58, 1.08), 130, .86, (1, .66, .36))
    area(scene, 'Bronze grazing kicker', (.88, 2.43, 1.66), DIAL, 46, .8, (.76, .88, 1))
    character = config['character']
    clips = movement.prepare_clips(scene)
    actor = movement.move(character['start'], character['destination'], config['duration'] - character['idle_tail'],
                          'walking', clips=clips, scene=scene, idle_tail=character['idle_tail'])
    if len(actor['rig'].data.bones) != 65:
        raise ValueError('Original 65-bone investigator rig is missing')
    cameras = camera_rigs(scene, shots, actor)
    _, events = adapt_events(config['overlays'])
    captions, composition = [], []
    for shot, cam in zip(shots, cameras):
        begin, end = (shot['first'] - 1) / 30, shot['last'] / 30
        subset = [dict(e, start=max(e['start'], begin), end=min(e['end'], end)) for e in events
                  if min(e['end'], end) > max(e['start'], begin)]
        if subset:
            if shot['name'] == 'Salida':
                from scripts.shorts_overlay import Rect
                subset = [dict(e, style=dict(e['style'], safe=Rect(.075, .12, .86, .22)))
                          for e in subset]
            overlays = create_overlays(scene, cam, subset, name='Caption ' + shot['name'])
            if overlays.plan.suppressed or len(overlays.plan.placements) != len(subset):
                raise ValueError('Required Spanish caption did not fit: ' + shot['name'])
            for cue in overlays.plan.placements:
                rect = cue.rect
                captions.append(dict(start=cue.start, end=cue.end, text=cue.text, shot=shot['name'],
                                     x=rect.x0, y=rect.y0, width=rect.width, height=rect.height))
        samples = []
        for frame in sorted({shot['first'], shot['preview'], shot['last']}):
            scene.frame_set(frame)
            bpy.context.view_layer.update()
            if scene.camera != cam:
                raise ValueError('Camera marker does not bind shot ' + shot['name'])
            primary = (Vector(DOOR) if shot['name'] in ('Umbral', 'Salida') else Vector(DIAL)
                       if shot['name'] in ('Banco', 'Aguja') else actor['root'].location + Vector((0, 0, 1)))
            p = world_to_camera_view(scene, cam, primary)
            if not (.06 < p.x < .94 and .12 < p.y < .94 and p.z > 0):
                raise ValueError(f'Primary story subject is outside composition in {shot["name"]} at {frame}: {tuple(p)}')
            samples.append(dict(frame=frame, subject_uv_depth=list(p), root=list(actor['root'].location)))
        composition.append(dict(shot, camera=cam.name, lens_mm=cam.data.lens, samples=samples))
    scene.frame_set(120)
    mesh = actor['mesh']
    def pose(frame):
        scene.frame_set(frame)
        bpy.context.view_layer.update()
        return [v.co.copy() for v in mesh.evaluated_get(bpy.context.evaluated_depsgraph_get()).data.vertices]
    deformation = max((a - b).length for a, b in zip(pose(120), pose(129)))
    if deformation < .01 or composition[2]['samples'][-1]['root'][1] < 0:
        raise ValueError('Workshop walk-to-idle choreography was not realized')
    write_json(run / 'composition.json', dict(scene=scene.name, engine=scene.render.engine, frames=scene.frame_end,
        shots=composition, resources=resources, narration_intervals=timeline['narration_intervals'],
        animation=dict(bones=65, walking_cadence=actor['cadence'], vertex_deformation_between_frames_120_129=deformation),
        subtitles=dict(provenance='Measured whole generated PCM phrases; layout only, not OCR or word alignment', cues=captions),
        limitations=['Geometry and subject projections sampled; no pixel visibility or collision/foot-slide certification.',
                     'Precise contact actions and background music intentionally absent.']))
    scene.frame_set(1)
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=str(run / 'scene.blend'), relative_remap=False)


def preview(run):
    scene = load_scene(run)
    scene.render.resolution_percentage = 40
    shots = read_json(run / 'composition.json')['shots']
    files = []
    for i, shot in enumerate(shots, 1):
        scene.frame_set(shot['preview'])
        if scene.camera.name != shot['camera']:
            raise ValueError('Saved camera does not match preflight')
        path = run / f'preview-{i:02d}.png'
        if path.exists():
            raise ValueError('Workshop preview frame already exists')
        files.append(path)
        scene.render.filepath = str(path)
        bpy.ops.render.render(write_still=True, scene=scene.name)
    inputs = [arg for path in files for arg in ('-i', path)]
    execute([executable('ffmpeg'), '-nostdin', '-n', '-threads', '2', '-filter_complex_threads', '2',
             *inputs, '-filter_complex', 'hstack=inputs=5', '-frames:v', '1', '-update', '1',
             run / 'preview.png'], run / 'strip.log')


if __name__ == '__main__':
    command, output = sys.argv[sys.argv.index('--') + 1:]
    run = Path(output).resolve()
    if bpy.context.preferences.filepaths.use_scripts_auto_execute:
        raise ValueError('Workshop requires factory startup without automatic scripts')
    {'build': build, 'preview': preview, 'render': render}[command](run)
