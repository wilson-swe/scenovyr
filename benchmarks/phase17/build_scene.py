"""Build Beacon Shift and sample its evaluated scene; does not render."""

import argparse
import json
import math
from pathlib import Path
import sys

import bpy
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Vector

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from reference import (
    CLIP, COMPARISON_FIELDS, COMPARISON_SCHEMA_VERSION, FEET, FPS, LIGHT, PRESS,
    ROLES, SCHEMA_VERSION, SHOTS, SIZE, SOURCE, VARIANTS, measure, measure_comparison,
)

# Keep the original swing windows; brake by shortening only the last two targets.
BASE_STRIDE = 1.20
CINEMATIC_STRIDES = (BASE_STRIDE,) * 4 + (1.14, .86)


def material(name, color, metal=0):
    mat = bpy.data.materials.new(name)
    if mat.node_tree is None:
        mat.use_nodes = True
    shader = mat.node_tree.nodes.get('Principled BSDF')
    shader.inputs['Base Color'].default_value = (*color, 1)
    shader.inputs['Metallic'].default_value = metal
    shader.inputs['Roughness'].default_value = .38
    return mat


def box(name, xyz, size, mat, edge=.025):
    bpy.ops.mesh.primitive_cube_add(size=1, location=xyz)
    obj = bpy.context.object
    obj.name, obj.dimensions = name, size
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    obj.data.materials.append(mat)
    bevel = obj.modifiers.new('Soft edges', 'BEVEL')
    bevel.width, bevel.segments = edge, 2
    obj.modifiers.new('Face normals', 'WEIGHTED_NORMAL')
    return obj


def aim(obj, target):
    obj.rotation_euler = (Vector(target) - obj.location).to_track_quat('-Z', 'Y').to_euler()


def set_location(obj, xyz, f):
    obj.location = xyz
    obj.keyframe_insert(data_path='location', frame=f)


def segment(obj, a, b, f):
    axis = b - a
    set_location(obj, (a + b) / 2, f)
    obj.rotation_euler = axis.to_track_quat('Z', 'Y').to_euler()
    obj.scale.z = axis.length
    for prop in ('rotation_euler', 'scale'):
        obj.keyframe_insert(data_path=prop, frame=f)


def smooth(t):
    t = min(1, max(0, t))
    return t * t * (3 - 2 * t)


def swing_progress(f, step):
    return (f - 1 - 12 * step) / 12


def walk(f, side, strides):
    """Alternating 12-frame swings with stationary stance targets."""
    x = -3 + (-.30 if side == 0 else .30)
    z, planted = .084, True
    for step in range(side, len(strides), 2):
        t = swing_progress(f, step)
        x += strides[step] * smooth(t)
        if 0 < t < 1:
            z += .15 * math.sin(math.pi * t) ** 2 * (strides[step] / BASE_STRIDE)
            planted = False
    return Vector((x, .19 if side == 0 else -.19, z)), planted


def technician(shell, trim, glass, cinematic):
    strides = CINEMATIC_STRIDES if cinematic else (BASE_STRIDE,) * 6
    body = box('Ochre chassis', (0, 0, 0), (.40, .55, .48), shell, .06)
    head = box('Helmet', (0, 0, 0), (.39, .42, .30), shell, .065)
    visor = box('Visor', (0, 0, 0), (.04, .34, .15), glass)
    belt = box('Hip block', (0, 0, 0), (.34, .48, .18), trim)
    rigs, hero = [], [body, head, visor, belt]
    for side in FEET:
        parts = [box(f'{side} {part}', (0, 0, 0), size, mat) for part, size, mat in (
            ('boot', (.33, .22, .15), trim), ('thigh', (.15, .17, 1), shell),
            ('shin', (.12, .13, 1), trim), ('upper arm', (.13, .15, 1), shell),
            ('forearm', (.12, .13, 1), trim), ('glove', (.14, .14, .12), shell),
        )]
        hero.extend(parts)
        rigs.append(parts)
    stance = {}
    for f in ROLES:
        t = min(6, (f - 1) / 12)
        x, bob = -3 + .6 * t, .032 * math.sin(math.pi * t) ** 2
        if cinematic:
            # Ease the chassis toward the new stance midpoint, without shifting planted targets.
            x += sum((stride - BASE_STRIDE) * smooth(swing_progress(f, step))
                     for step, stride in enumerate(strides)) / 2
        reach = smooth((f - 84) / 10) * (1 - smooth((f - 97) / 9))
        for obj, xyz in ((body, (x, 0, 1.10 + bob)), (head, (x + .04, 0, 1.50 + bob)),
                         (visor, (x + .24, 0, 1.51 + bob)), (belt, (x, 0, .80 + bob))):
            set_location(obj, xyz, f)
        stance[f] = []
        for i, (boot, thigh, shin, upper, fore, glove) in enumerate(rigs):
            foot, planted = walk(f, i, strides)
            stance[f].append(planted)
            set_location(boot, foot, f)
            hip = Vector((x, foot.y, .79 + bob))
            ankle = foot + Vector((-.06, 0, .07))
            axis = hip - ankle
            bend = math.sqrt(max(0, .40 ** 2 - (axis.length / 2) ** 2))
            knee = (hip + ankle) / 2 + Vector((axis.z, 0, -axis.x)).normalized() * bend
            segment(thigh, hip, knee, f)
            segment(shin, knee, ankle, f)
            y = .34 if i == 0 else -.34
            shoulder = Vector((x, y, 1.28 + bob))
            hand = Vector((x - .46 * (foot.x - x), y, .78 + bob))
            if i == 1:
                hand = hand.lerp(Vector((1.04, -.27, 1.122 if cinematic else 1.115)), reach)
            elbow = shoulder.lerp(hand, .48) + Vector((-.10, math.copysign(.02, y), -.035))
            segment(upper, shoulder, elbow, f)
            segment(fore, elbow, hand, f)
            set_location(glove, hand, f)
    return hero, rigs, stance


def build(scene, cinematic):
    slate = material('Ink enamel', (.045, .073, .09), .16)
    concrete = material('Petrol concrete', (.11, .17, .19))
    gold = material('Ochre lacquer', (.68, .32, .055), .20)
    teal = material('Teal glass', (.05, .43, .43), .32)
    amber = material('Beacon phosphor', (.56, .19, .025))
    box('Floor', (0, 0, -.11), (15, 13, .22), concrete)
    box('Workshop wall', (0, 2.7, 1.8), (15, .2, 3.6), slate)
    for x in range(-6, 7, 2):
        box('Wall panel', (x, 2.55, 1.65), (1.85, .12, 2.65), concrete)
        box('Wall rib', (x - .9, 2.46, 1.65), (.075, .12, 2.95), slate)
    for x in range(-5, 4):
        box('Lane dash', (x, -.72, .008), (.63, .045, .016), gold, .004)
    console = box('Console cabinet', (1.33, -.05, .47), (.56, .80, .94), slate)
    box('Console deck', (1.34, -.05, .96), (.76, .90, .10), concrete)
    box('Console display', (1.50, .13, 1.026), (.31, .39, .045), teal)
    button = box('Activation pad', (1.04, -.27, 1.055), (.17, .22, .09), gold)
    for f, z in ((90, 1.055), (PRESS, 1.015), (97, 1.015), (102, 1.055)):
        set_location(button, (1.04, -.27, z), f)
    box('Beacon pedestal', (2.43, .68, .63), (.30, .30, 1.26), slate)
    box('Beacon collar', (2.43, .68, 1.26), (.50, .50, .14), slate)
    beacon = box('Beacon lens', (2.43, .68, 1.47), (.38, .38, .34), amber, .07)
    shader = amber.node_tree.nodes.get('Principled BSDF')
    shader.inputs['Emission Color'].default_value = (1, .28, .035, 1)
    practical = None
    if cinematic:
        bpy.ops.object.light_add(type='POINT', location=(2.43, .38, 1.57))
        practical = bpy.context.object.data
        practical.color, practical.shadow_soft_size = (1, .24, .045), .22
    for f, active in ((LIGHT - 1, False), (LIGHT, True)):
        socket = shader.inputs['Emission Strength']
        socket.default_value = (8 if cinematic else 4) if active else 0
        socket.keyframe_insert(data_path='default_value', frame=f)
        if practical is not None:
            practical.energy = 45 if active else 0
            practical.keyframe_insert(data_path='energy', frame=f)
    scene.world = bpy.data.worlds.new('Workshop world')
    if scene.world.node_tree is None:
        scene.world.use_nodes = True
    ambient = .055 if cinematic else .18
    scene.world.node_tree.nodes.get('Background').inputs['Color'].default_value = (ambient,) * 3 + (1,)
    if cinematic:
        lights = (
            ((-3.4, -3.3, 3.8), (-1, 0, 1), 830, 2.8, (1, .78, .55)),
            ((3.4, -2.5, 2.9), (1, 0, 1), 240, 3.5, (.48, .67, 1)),
            ((-.6, 1.75, 3.1), (-.3, 0, 1), 680, 2.2, (.32, .75, 1)),
        )
    else:
        lights = (
            ((-3, -3.5, 5), (-1, 0, 0), 1000, 5, (1, 1, 1)),
            ((3, -1, 4), (1, 0, 1), 550, 4, (1, 1, 1)),
            ((-1, 1.8, 4), (-1, 0, 1), 850, 3, (1, 1, 1)),
        )
    for xyz, target, watts, width, color in lights:
        bpy.ops.object.light_add(type='AREA', location=xyz)
        lamp = bpy.context.object
        lamp.data.energy, lamp.data.size, lamp.data.color = watts, width, color
        aim(lamp, target)
    hero, rigs, stance = technician(gold, slate, teal, cinematic)
    # Same side of the action axis throughout; only the crossing shot tracks.
    cross = ((.6, -5.4, 2.25), (-.9, 0, .91), 43)
    if cinematic:
        views = (
            ((.1, -7.2, 2.75), (-.7, .15, .94), 34),
            cross,
            ((2.9, -3.85, 2.08), (.55, 0, .90), 43),
            ((2.45, -2.4, 1.65), (1.13, -.25, 1.12), 62),
            ((3.55, -3.85, 1.95), (1.41, .16, .97), 44),
        )
    else:
        views = (
            ((.5, -8.1, 3.6), (-.5, .2, .92), 34),
            cross,
            ((3.4, -4.6, 2.25), (.82, 0, .91), 40),
            ((2.75, -3.2, 2.3), (1.02, -.16, 1.14), 58),
            ((3.75, -5.8, 2.50), (1.47, .12, .93), 46),
        )
    for (role, first, last), (xyz, target, lens) in zip(SHOTS, views):
        bpy.ops.object.camera_add(location=xyz)
        camera = bpy.context.object
        camera.name, camera.data.lens = role, lens
        camera.data.clip_start, camera.data.clip_end = CLIP
        aim(camera, target)
        if role == 'cross':
            set_location(camera, Vector(xyz) - Vector((.57, 0, 0)), first)
            set_location(camera, Vector(xyz) + Vector((.57, 0, 0)), last)
        scene.timeline_markers.new(role, frame=first).camera = camera
    return hero, rigs, stance, console, beacon, button, amber


def world_bounds(obj, graph):
    evaluated = obj.evaluated_get(graph)
    return [evaluated.matrix_world @ Vector(corner) for corner in evaluated.bound_box]


def projection_bounds(scene, camera, points):
    x, y, z = zip(*(world_to_camera_view(scene, camera, point) for point in points))
    return [min(x), min(y), max(x), max(y), min(z), max(z)]


def evaluate(scene, hero, rigs, stance, console, beacon, button, amber, comparison):
    samples = []
    for frame in ROLES:
        scene.frame_set(frame)
        graph = bpy.context.evaluated_depsgraph_get()
        camera = scene.camera.evaluated_get(graph)
        points = (point for part in hero for point in world_bounds(part, graph))

        def position(obj):
            return obj.evaluated_get(graph).matrix_world.translation

        glove = rigs[1][-1]
        shader = amber.node_tree.evaluated_get(graph).nodes.get('Principled BSDF')
        sample = dict(frame=frame, camera=camera.name, hero=projection_bounds(scene, camera, points),
                      console=list(position(console)), beacon=list(position(beacon)),
                      hand_distance=(position(glove) - position(button)).length,
                      lit=shader.inputs['Emission Strength'].default_value > 0,
                      **{side: list(position(rig[0])) if plant else None
                         for side, rig, plant in zip(FEET, rigs, stance[frame])})
        if comparison:
            sample['beacon_bounds'] = projection_bounds(scene, camera, world_bounds(beacon, graph))
            sample['pad_z'] = position(button).z
            sample['pad_gap'] = (min(p.z for p in world_bounds(glove, graph))
                                 - max(p.z for p in world_bounds(button, graph)))
        samples.append(sample)
    return samples


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path, help='new run directory (parent must exist)')
    parser.add_argument('--variant', choices=VARIANTS, default='baseline')
    parser.add_argument('--comparison-report', action='store_true',
                        help='also emit a v2 comparison.json for the baseline')
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else [])
    cinematic = args.variant == 'cinematic'
    if cinematic and args.comparison_report:
        parser.error('cinematic already emits v2 in report.json; omit --comparison-report')
    comparison = cinematic or args.comparison_report
    args.output.mkdir()  # Exclusive; never overwrite a prior run.
    (args.output / 'frames').mkdir()
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end, scene.render.fps = 1, len(ROLES), FPS
    scene.render.resolution_x, scene.render.resolution_y = SIZE
    scene.render.resolution_percentage = 100
    scene.render.engine = 'BLENDER_EEVEE'
    scene.render.image_settings.file_format = 'PNG'
    scene.render.filepath = '//frames/'
    samples = evaluate(scene, *build(scene, cinematic), comparison)
    metrics = measure(samples)
    if metrics['camera_mismatch_frames'] or metrics['beacon_state_mismatch_frames']:
        raise RuntimeError(f"Timeline mismatch: cameras={metrics['camera_mismatch_frames']}, "
                           f"beacon={metrics['beacon_state_mismatch_frames']}")
    report = dict(schema_version=SCHEMA_VERSION, shots=SHOTS, samples=samples, metrics=metrics,
                  source=dict(script=SOURCE, variant=args.variant, fps=scene.render.fps, size=SIZE,
                              blender=bpy.app.version_string, build=bpy.app.build_hash.decode('ascii')))
    reports = {'report.json': report}
    if comparison:
        comparison_metrics = measure_comparison(samples)
        if comparison_metrics['pad_press_frame'] != PRESS:
            raise RuntimeError(f"Pad reached its lowest point on {comparison_metrics['pad_press_frame']}, "
                               f"expected {PRESS}")
        enriched = dict(report, schema_version=COMPARISON_SCHEMA_VERSION,
                        metrics=dict(metrics, **comparison_metrics))
        if cinematic:
            reports['report.json'] = enriched
        else:
            reports['comparison.json'] = enriched
            report['samples'] = [{k: v for k, v in sample.items() if k not in COMPARISON_FIELDS}
                                 for sample in samples]
    scene.frame_set(scene.frame_start)
    bpy.ops.wm.save_as_mainfile(filepath=str((args.output / 'reference.blend').resolve()))
    for name, data in reports.items():
        (args.output / name).write_text(json.dumps(data, indent=2, allow_nan=False) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
