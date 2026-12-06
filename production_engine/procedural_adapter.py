"""Blender adapter for Signal Bench, an original procedural bench receiver.

Run with Blender --background --factory-startup --disable-autoexec
--python-exit-code 1 --python production_engine/procedural_adapter.py -- COMMAND RUN.
The adapter owns its outputs in one explicit run, not the pipeline transaction.
"""
import argparse
import json
import math
from pathlib import Path
from shutil import copyfileobj
import sys
from tempfile import TemporaryDirectory


TITLE = 'Signal Bench'
WIDTH, HEIGHT = 360, 202
FPS, FRAMES, THREADS = 12, 24, 2
PREVIEW = 16
FRAME_PATTERN = '######'
# frame, story beat, dial angle in degrees, signal strength, camera location
BEATS = (
    (1, 'Standby', -50, .15, (4.4, -8.8, 4.7)),
    (8, 'Sweep', 42, 2, (3.7, -8.7, 4.5)),
    (PREVIEW, 'Lock', 0, 5, (3.0, -8.6, 4.35)),
    (FRAMES, 'Hold', 0, 2.7, (2.7, -8.65, 4.3)),
)


def exists(path):
    return path.exists() or path.is_symlink()


def require_new(path):
    if exists(path):
        raise ValueError(f'output already exists: {path.name}')


def prepare_run(directory, command):
    if not directory:
        raise ValueError('RUN must not be empty')
    run = Path(directory).absolute()
    if any(p.is_symlink() for p in (run, *run.parents)):
        raise ValueError('RUN must not traverse symlinks')
    run = run.resolve()
    if command == 'build':
        if not run.exists():
            run.mkdir()
        if not run.is_dir():
            raise ValueError('RUN must be a directory')
        for name in ('scene.blend', 'composition.json'):
            require_new(run / name)
    else:
        blend = run / 'scene.blend'
        if blend.is_symlink() or not blend.is_file():
            raise ValueError('scene.blend must be a regular file in RUN')
        if command == 'preview':
            require_new(run / 'preview.png')
        else:
            frames = run / 'frames'
            if frames.is_symlink() or (frames.exists() and not frames.is_dir()):
                raise ValueError('frames must be a directory in RUN')
            if frames.exists() and any(frames.iterdir()):
                raise ValueError('frames directory must be empty')
    return run


def configure_render(scene):
    render = scene.render
    try:
        render.engine = 'BLENDER_EEVEE_NEXT'
    except TypeError:
        render.engine = 'BLENDER_EEVEE'
    scene.frame_start, scene.frame_end, scene.frame_step = 1, FRAMES, 1
    render.fps, render.fps_base = FPS, 1
    render.resolution_x, render.resolution_y, render.resolution_percentage = WIDTH, HEIGHT, 100
    render.threads_mode, render.threads = 'FIXED', THREADS
    render.image_settings.file_format = 'PNG'
    render.image_settings.color_mode = 'RGB'
    render.use_file_extension = True
    render.use_overwrite = False
    render.use_placeholder = False
    render.use_multiview = False
    render.use_compositing = False
    render.use_sequencer = False
    render.film_transparent = False
    # Eevee's render samples API is not present in every supported version.
    eevee = getattr(scene, 'eevee', None)
    if eevee is not None and hasattr(eevee, 'taa_render_samples'):
        eevee.taa_render_samples = 16


def create_scene(bpy):
    from mathutils import Vector

    # This is a factory-startup scene. Work in its active view layer so mesh
    # creation and evaluated camera samples use the same scene that gets saved.
    scene = bpy.context.scene
    scene.name = TITLE
    for obj in tuple(scene.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    configure_render(scene)
    scene.render.filepath = f'//frames/{FRAME_PATTERN}'
    scene.view_settings.view_transform = 'AgX'
    scene.world = bpy.data.worlds.new('Blue-hour studio')
    scene.world.use_nodes = True
    background = scene.world.node_tree.nodes['Background']
    background.inputs['Color'].default_value = (.12, .19, .27, 1)
    background.inputs['Strength'].default_value = .32

    def material(name, rgb, metallic=0, rough=.39):
        mat = bpy.data.materials.new(name)
        mat.diffuse_color = (*rgb, 1)
        mat.use_nodes = True
        shader = mat.node_tree.nodes['Principled BSDF']
        shader.inputs['Base Color'].default_value = mat.diffuse_color
        shader.inputs['Metallic'].default_value = metallic
        shader.inputs['Roughness'].default_value = rough
        return mat

    def luminous(name, rgb):
        mat = material(name, rgb, rough=.29)
        shader = mat.node_tree.nodes['Principled BSDF']
        shader.inputs['Emission Color'].default_value = (*rgb, 1)
        return mat, shader.inputs['Emission Strength']

    enamel = material('Petrol baked enamel', (.037, .19, .22), .42)
    carbon = material('Graphite polymer', (.021, .03, .043), .14)
    metal = material('Satin aluminium', (.43, .56, .58), .66)
    ochre = material('Safety orange ceramic', (.83, .24, .038), .18)
    floor = material('Slate studio surface', (.055, .074, .102), rough=.74)
    cyan, signal = luminous('Ice-blue receiver pulse', (.027, .65, .78))
    amber, status = luminous('Amber status lamp', (1, .34, .037))

    hero = []

    def finish(name, mat, radius=0, tracked=True, smooth=False):
        obj = bpy.context.object
        obj.name = name
        obj.data.materials.append(mat)
        if tracked:
            hero.append(obj)
        if smooth:
            for face in obj.data.polygons:
                face.use_smooth = True
        if radius:
            edge = obj.modifiers.new('Soft machined corners', 'BEVEL')
            edge.width, edge.segments = radius, 3
            obj.modifiers.new('Machined normals', 'WEIGHTED_NORMAL')
        return obj

    def box(name, xyz, dims, mat, radius=.04, tracked=True):
        bpy.ops.mesh.primitive_cube_add(size=1, location=xyz)
        obj = bpy.context.object
        # Scale the mesh itself so the bevel width remains in scene units.
        for vertex in obj.data.vertices:
            for axis, dim in enumerate(dims):
                vertex.co[axis] *= dim
        return finish(name, mat, radius, tracked)

    def cylinder(name, xyz, radius, depth, mat, front=False, vertices=48):
        bpy.ops.mesh.primitive_cylinder_add(vertices=vertices, radius=radius, depth=depth,
                                          location=xyz, rotation=(math.pi / 2 if front else 0, 0, 0))
        return finish(name, mat, min(.034, depth / 4), smooth=True)

    def ring(name, xyz, radius, tube, mat):
        bpy.ops.mesh.primitive_torus_add(location=xyz, rotation=(math.pi / 2, 0, 0),
                                       major_segments=48, minor_segments=8,
                                       major_radius=radius, minor_radius=tube)
        return finish(name, mat, smooth=True)

    def beam(name, start, end, width, depth, mat):
        delta = Vector(end) - Vector(start)
        obj = box(name, (Vector(start) + Vector(end)) / 2, (width, depth, delta.length), mat)
        obj.rotation_euler = delta.to_track_quat('Z', 'Y').to_euler()
        return obj

    box('Seamless slate floor', (0, 0, -.09), (200, 200, .15), floor, radius=0, tracked=False)
    for x in (-1.83, 1.83):
        for y in (-.68, .68):
            cylinder('Vibration isolation foot', (x, y, .095), .23, .19, carbon, vertices=24)
    box('Bench power enclosure', (0, 0, .28), (4.72, 2.12, .38), carbon, .13)
    box('Suspended enamel top plate', (0, 0, .51), (4.84, 2.21, .19), enamel, .08)
    box('Bright leading edge', (0, -1.107, .5), (4.3, .025, .037), metal, .008)
    for x in (-1.95, 1.95):
        box('Front corner protector', (x, -1.071, .28), (.52, .12, .22), ochre, .042)

    # A low left console leaves negative space below and to the left of the
    # receiver. A slanted yoke cradles its round silhouette on the right.
    box('Meter housing', (-1.34, -.12, .94), (1.48, 1.32, .68), enamel, .105)
    box('Meter face', (-1.34, -.801, .96), (1.24, .09, .46), carbon, .044)
    box('Meter reference line', (-1.52, -.856, .82), (.7, .025, .027), metal, .008)
    for index in range(5):
        h = .08 + index * .044
        box('Stepped amber readout', (-1.8 + .137 * index, -.865, .87 + h / 2),
            (.074, .028, h), amber, .01)
    cylinder('Console trim knob', (-.91, -.88, .96), .135, .16, ochre, front=True, vertices=24)
    box('Trim knob pointer', (-.91, -.968, 1.024), (.023, .025, .071), carbon, .006)
    for index in range(6):
        box('Cooling grille', (-1.8 + index * .17, -.15, 1.284), (.083, .45, .028), carbon, .013)

    cx, cz = .78, 1.99
    box('Receiver mounting shoe', (cx, .23, .663), (2.46, 1.2, .15), metal, .057)
    for side in (-1, 1):
        a = (cx + side * .56, .28, .69)
        b = (cx + side * 1.12, .18, 1.88)
        beam('Outrigger yoke', a, b, .24, .52, ochre)
        cylinder('Yoke captive bolt', (b[0], -.12, b[2]), .12, .093, metal, front=True, vertices=24)
    cylinder('Receiver rear cap', (cx, .35, cz), .91, .35, enamel, front=True)
    cylinder('Receiver outer body', (cx, .08, cz), 1.09, .52, carbon, front=True)
    cylinder('Receiver brushed bezel', (cx, -.174, cz), 1.105, .15, metal, front=True)
    cylinder('Recessed receiver face', (cx, -.259, cz), .968, .072, enamel, front=True)
    ring('Circular cyan receiver trace', (cx, -.31, cz), .83, .027, cyan)
    ring('Inset reference ring', (cx, -.31, cz), .56, .017, metal)
    for index in range(12):
        angle = index * math.tau / 12
        tick = box('Dial index', (cx + .927 * math.sin(angle), -.318, cz + .927 * math.cos(angle)),
                   (.043, .029, .083 if index % 3 == 0 else .054), ochre if index == 0 else metal, .009)
        tick.rotation_euler.y = angle

    dial = bpy.data.objects.new('Sweep dial pivot', None)
    scene.collection.objects.link(dial)
    dial.location = (cx, -.36, cz)
    hand = box('Sweep needle', (0, 0, .374), (.073, .07, .63), ochre, .03)
    hand.parent = dial
    head = cylinder('Needle luminous head', (0, -.041, .67), .088, .048, amber, front=True, vertices=24)
    head.parent = dial
    cylinder('Dial central boss', (cx, -.409, cz), .226, .17, carbon, front=True)
    cylinder('Dial signal core', (cx, -.509, cz), .136, .056, cyan, front=True)
    ring('Signal core trim', (cx, -.531, cz), .171, .024, metal)

    def point_at(obj, target):
        obj.rotation_euler = (Vector(target) - obj.location).to_track_quat('-Z', 'Y').to_euler()

    for name, xyz, rgb, power, size in (
            ('Warm softbox', (-3.4, -4.6, 6.6), (1, .78, .58), 900, 4.4),
            ('Blue edge light', (2.9, 3.2, 5.1), (.33, .73, 1), 1250, 3.2),
            ('Soft frontal bounce', (3.3, -4.0, 2.5), (.64, .80, 1), 180, 4.0)):
        light = bpy.data.lights.new(name, 'AREA')
        light.color, light.energy, light.size = rgb, power, size
        obj = bpy.data.objects.new(name, light)
        scene.collection.objects.link(obj)
        obj.location = xyz
        point_at(obj, (0, 0, 1.1))

    optics = bpy.data.cameras.new('38 mm showcase lens')
    optics.lens = 38
    camera = bpy.data.objects.new('Receiver reveal', optics)
    scene.collection.objects.link(camera)
    scene.camera = camera
    for frame, beat, degrees, strength, xyz in BEATS:
        scene.timeline_markers.new(beat, frame=frame)
        dial.rotation_euler.y = math.radians(degrees)
        dial.keyframe_insert(data_path='rotation_euler', index=1, frame=frame)
        for channel, value in ((signal, strength), (status, strength * .67)):
            channel.default_value = value
            channel.keyframe_insert(data_path='default_value', frame=frame)
        camera.location = xyz
        point_at(camera, (0, 0, 1.32))
        for prop in ('location', 'rotation_euler'):
            camera.keyframe_insert(data_path=prop, frame=frame)
    return scene, hero, dial, signal


def composition(bpy, scene, hero, dial, signal):
    from bpy_extras.object_utils import world_to_camera_view
    from mathutils import Vector

    # A factory-startup file containing only generated meshes, lights and
    # shaders should have no file-backed inputs to package or redistribute.
    external = sorted({item.filepath for group in (bpy.data.libraries, bpy.data.images,
                                                  bpy.data.fonts, bpy.data.sounds, bpy.data.movieclips)
                       for item in group if item.filepath and item.filepath != '<builtin>'})
    if external:
        raise ValueError('generated scene must not use file-backed inputs')
    report = {'scene': scene.name, 'engine': scene.render.engine,
              'resolution': [scene.render.resolution_x, scene.render.resolution_y],
              'fps': scene.render.fps, 'frames': scene.frame_end,
              'duration': scene.frame_end / scene.render.fps,
              'threads': scene.render.threads, 'format': scene.render.image_settings.file_format,
              'preview_frame': PREVIEW, 'external_inputs': external, 'beat_samples': [], 'hero_bounds_xy': [],
              'frame_files': [],
              'limitations': ['Evaluated mesh bounds and keyed values, not rendered visual or playback approval.']}
    beats = {marker.frame: marker.name for marker in scene.timeline_markers}
    for frame in range(scene.frame_start, scene.frame_end + 1):
        scene.frame_set(frame)
        report['frame_files'].append('frames/' + Path(scene.render.frame_path(frame=frame)).name)
        depsgraph = bpy.context.evaluated_depsgraph_get()
        camera = scene.camera.evaluated_get(depsgraph)
        points = []
        for obj in hero:
            evaluated = obj.evaluated_get(depsgraph)
            points.extend(world_to_camera_view(scene, camera, evaluated.matrix_world @ Vector(corner))
                          for corner in evaluated.bound_box)
        bounds = [min(p.x for p in points), min(p.y for p in points),
                  max(p.x for p in points), max(p.y for p in points)]
        report['hero_bounds_xy'].append([round(n, 5) for n in bounds])
        if frame in beats:
            report['beat_samples'].append({'frame': frame, 'beat': beats[frame],
                                           'camera_location': [round(n, 4) for n in camera.location],
                                           'dial_degrees': round(math.degrees(dial.rotation_euler.y), 4),
                                           'signal_strength': round(signal.default_value, 4)})
    return report


def publish_new(staged, destination):
    # Blender can replace an existing file. Keep its native writes in a unique
    # work directory and publish with exclusive creation at the final path.
    with staged.open('rb') as source, destination.open('xb') as handle:
        copyfileobj(source, handle)


def build(bpy, run):
    scene, hero, dial, signal = create_scene(bpy)
    report = composition(bpy, scene, hero, dial, signal)
    scene.frame_set(1)
    with TemporaryDirectory(prefix='.signal-bench-', dir=run) as directory:
        staged = Path(directory) / 'scene.blend'
        bpy.data.libraries.write(str(staged), {scene}, path_remap='NONE')
        publish_new(staged, run / staged.name)
    with (run / 'composition.json').open('x', encoding='utf-8') as handle:
        json.dump(report, handle, indent=2, sort_keys=True)
        handle.write('\n')


def render(bpy, run, preview):
    with bpy.data.libraries.load(str(run / 'scene.blend'), link=False) as (available, loaded):
        if TITLE not in available.scenes:
            raise ValueError(f'{TITLE} scene missing')
        loaded.scenes = [TITLE]
    scene = loaded.scenes[0]
    bpy.context.window.scene = scene
    configure_render(scene)
    with TemporaryDirectory(prefix='.signal-bench-', dir=run) as directory:
        staged = Path(directory)
        if preview:
            scene.frame_set(PREVIEW)
            scene.render.filepath = str(staged / 'preview.png')
            bpy.ops.render.render(write_still=True, scene=scene.name)
            publish_new(staged / 'preview.png', run / 'preview.png')
        else:
            scene.render.filepath = str(staged / FRAME_PATTERN)
            bpy.ops.render.render(animation=True, scene=scene.name)
            names = [f'{frame:06d}.png' for frame in range(1, FRAMES + 1)]
            if {path.name for path in staged.iterdir()} != set(names):
                raise ValueError('Blender did not produce the expected frame sequence')
            frames = run / 'frames'
            frames.mkdir(exist_ok=True)
            if frames.is_symlink() or any(frames.iterdir()):
                raise ValueError('frames must remain an empty directory in RUN')
            for name in names:
                publish_new(staged / name, frames / name)


def main(arguments):
    parser = argparse.ArgumentParser(prog='procedural_adapter.py', description=__doc__,
                                     epilog='build: scene.blend and composition.json; preview: preview.png; '
                                            'render: frames/000001.png through frames/000024.png. '
                                            'Use an explicit RUN you control; existing artifacts are refused.')
    parser.add_argument('command', choices=('build', 'preview', 'render'))
    parser.add_argument('run', metavar='RUN')
    args = parser.parse_args(arguments)
    try:
        run = prepare_run(args.run, args.command)
        import bpy
        if args.command == 'build':
            build(bpy, run)
        else:
            render(bpy, run, preview=args.command == 'preview')
    except (OSError, ValueError) as error:
        print(f'{parser.prog}: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    exit_code = main(sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else [])
    if exit_code:
        raise SystemExit(exit_code)
