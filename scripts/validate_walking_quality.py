"""Full-duration walking evidence and an exclusive private derivative; never edit sources."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import sys

sys.dont_write_bytecode = True
import bpy
import numpy as np
from mathutils import Vector

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from load_animation_asset import create_character, apply_action, load_action
from package_animation_catalog import IMPORT_SETTINGS, channels, fingerprint

OUTPUT = ROOT / 'projects/phase6-walking-quality/demo-v2'


def shortest_degrees(a, b):
    angle = a.rotation_difference(b).angle
    return math.degrees(min(angle, 2 * math.pi - angle))


def fresh_scene():
    scene = bpy.data.scenes.new('WalkingQuality')
    bpy.context.window.scene = scene
    scene.render.fps = 30
    scene.unit_settings.system = 'METRIC'
    scene.unit_settings.scale_length = 1
    return scene


def source_rig(scene):
    before = set(scene.objects)
    bpy.ops.import_scene.fbx(filepath=str(ROOT / 'assets/animations/Walking.fbx'), **IMPORT_SETTINGS)
    rig, = [o for o in scene.objects if o not in before and o.type == 'ARMATURE']
    scene.frame_set(1)
    bpy.context.view_layer.update()
    return rig


def rest_metrics(source, target):
    bpy.context.view_layer.update()
    assert fingerprint(source) == fingerprint(target)
    result = {}
    for bone in source.data.bones:
        other = target.data.bones[bone.name]
        a = source.matrix_world @ bone.matrix_local
        b = target.matrix_world @ other.matrix_local
        result[bone.name] = dict(origin_m=(a.translation - b.translation).length,
            angle_degrees=shortest_degrees(a.to_quaternion(), b.to_quaternion()),
            local_matrix_max=max(abs(x-y) for r,s in zip(bone.matrix_local, other.matrix_local) for x,y in zip(r,s)),
            length_ratio=(source.matrix_world.to_3x3() @ (bone.tail_local-bone.head_local)).length /
                         (target.matrix_world.to_3x3() @ (other.tail_local-other.head_local)).length)
    return dict(bones=result, mismatch_count=sum(v['local_matrix_max'] > 1e-6 for v in result.values()),
                max_origin_m=max(v['origin_m'] for v in result.values()),
                max_angle_degrees=max(v['angle_degrees'] for v in result.values()))


def pose_error(source, target, reference=None):
    bpy.context.view_layer.update()
    angles, positions = [], []
    for bone in source.pose.bones:
        a = reference[bone.name] if reference is not None else source.matrix_world @ bone.matrix
        b = target.matrix_world @ target.pose.bones[bone.name].matrix
        angles.append(shortest_degrees(a.to_quaternion(), b.to_quaternion()))
        positions.append((a.translation - b.translation).length)
    return dict(max_angle_degrees=max(angles), rms_angle_degrees=float(np.sqrt(np.mean(np.square(angles)))),
                max_origin_m=max(positions))


def private_action(action, name):
    """Copy without catalog cache identity: derivatives must never shadow originals."""
    private = action.copy()
    private.name = name
    private['source_animation_id'] = action.get('source_animation_id', action.get('animation_id', 'AN_Mixamo_Walking'))
    for key in ('animation_id', 'animation_library', 'animation_library_sha256'):
        if key in private:
            del private[key]
    private['animation_derivative'] = True
    return private


def bake_source_pose(scene, source, actor):
    """Private full-transform source-pose transfer, retaining the target bind data."""
    rig = actor['rig']
    shared = apply_action(rig, 'AN_Mixamo_Walking')
    private = private_action(shared, 'WalkingQuality_SourcePose_Private')
    rig.animation_data.action = private
    rig.animation_data.action_slot = private.slots[0]
    for layer in private.layers:
        for strip in layer.strips:
            for bag in strip.channelbags:
                for curve in list(bag.fcurves):
                    bag.fcurves.remove(curve)
    previous = {}
    for frame in range(1, 33):
        scene.frame_set(frame)
        bpy.context.view_layer.update()
        transform = rig.matrix_world.inverted() @ source.matrix_world
        desired = {p.name: transform @ p.matrix for p in source.pose.bones}
        for bone in rig.pose.bones:
            options = dict(parent_matrix=desired[bone.parent.name],
                parent_matrix_local=bone.parent.bone.matrix_local) if bone.parent else {}
            basis = bone.bone.convert_local_to_pose(desired[bone.name], bone.bone.matrix_local,
                                                   invert=True, **options)
            bone.matrix_basis = basis
            if bone.name in previous and bone.rotation_quaternion.dot(previous[bone.name]) < 0:
                bone.rotation_quaternion.negate()
            previous[bone.name] = bone.rotation_quaternion.copy()
            for path in ('location', 'rotation_quaternion', 'scale'):
                bone.keyframe_insert(path, frame=frame)
    for curve in channels(private, private.slots[0]):
        for key in curve.keyframe_points:
            key.interpolation = 'LINEAR'
    private['correction'] = 'Full source world pose transferred through target object inverse; unchanged target bind.'
    private.use_fake_user = True
    return private


def loop_action(rig, corrected):
    """Repeat 31 elapsed intervals; frame 32 duplicates 1, not a held 32nd pose."""
    private = private_action(corrected, 'WalkingQuality_Periodic_Private')
    for curve in channels(private, private.slots[0]):
        values = [curve.evaluate(f) for f in range(1,32)]
        curve.keyframe_points.clear()
        for frame in range(0,95):
            i = (frame-1) % 31
            value = values[i]
            slope = (values[(i+1) % 31]-values[(i-1) % 31])/2
            key = curve.keyframe_points.insert(frame, value, options={'FAST'})
            key.interpolation = 'BEZIER'
            key.handle_left_type = key.handle_right_type = 'FREE'
            key.handle_left = (frame-1/3, value-slope/3)
            key.handle_right = (frame+1/3, value+slope/3)
        curve.update()
    rig.animation_data.action = private
    rig.animation_data.action_slot = private.slots[0]
    private.use_fake_user = True
    return private


def mesh_points(mesh):
    evaluated = mesh.evaluated_get(bpy.context.evaluated_depsgraph_get())
    values = np.empty(len(evaluated.data.vertices) * 3, dtype=np.float64)
    evaluated.data.vertices.foreach_get('co', values)
    matrix = np.array(evaluated.matrix_world)
    return values.reshape((-1, 3)) @ matrix[:3, :3].T + matrix[:3, 3]


def foot_patches(actor):
    """Fixed skin patches, not bone endpoints: split strongly foot-weighted vertices."""
    mesh, rig = actor['mesh'], actor['rig']
    rest = np.array([tuple(mesh.matrix_world @ v.co) for v in mesh.data.vertices])
    result = {}
    for side in ('Left', 'Right'):
        names = ('mixamorig1:' + side + 'Foot', 'mixamorig1:' + side + 'ToeBase')
        groups = {mesh.vertex_groups[n].index for n in names}
        indices = [v.index for v in mesh.data.vertices if sum(g.weight for g in v.groups if g.group in groups) > .5]
        foot = rig.matrix_world @ rig.data.bones[names[0]].head_local
        toe = rig.matrix_world @ rig.data.bones[names[1]].head_local
        axis = np.array(tuple((toe-foot).normalized()))
        along = rest[indices] @ axis
        result[side] = dict(all=np.array(indices),
            heel=np.array(indices)[along <= np.quantile(along, .2)],
            toe=np.array(indices)[along >= np.quantile(along, .8)])
    return result


def summarize(rows, samples, fps, ground=0):
    points = np.array(samples)
    dt = np.diff([r['frame'] for r in rows]) / fps
    speeds = np.linalg.norm(np.diff(points, axis=0), axis=2) / dt[:, None]
    feet = {}
    for side in ('Left', 'Right'):
        foot = [r['feet'][side] for r in rows]
        minimum = np.array([f['minimum_z_m'] for f in foot])
        entry = dict(minimum_z_m=float(minimum.min()), maximum_clearance_m=float(minimum.max()-ground))
        for patch in ('heel', 'toe'):
            p = np.array([f[patch] for f in foot])
            velocity = np.diff(p, axis=0) / dt[:, None]
            # Heuristic: sole within 25 mm of floor, low vertical patch velocity.
            patch_minimum = np.array([f[patch+'_minimum_z_m'] for f in foot])
            contact = (patch_minimum[:-1]-ground < .025) & (patch_minimum[1:]-ground < .025) & (np.abs(velocity[:, 2]) < .25)
            horizontal = np.linalg.norm(velocity[:, :2], axis=1)
            windows, current = [], []
            for i, yes in enumerate(contact):
                if yes:
                    current.append(i)
                elif current:
                    windows.append(current); current = []
            if current:
                windows.append(current)
            entry[patch] = dict(contact_intervals=int(contact.sum()),
                max_world_contact_speed_m_s=float(horizontal[contact].max()) if contact.any() else None,
                mean_world_contact_speed_m_s=float(horizontal[contact].mean()) if contact.any() else None,
                windows=[dict(start_frame=rows[w[0]]['frame'], end_frame=rows[w[-1]+1]['frame'],
                    horizontal_path_m=float(np.sum(horizontal[w]*dt[w])),
                    horizontal_endpoint_m=float(np.linalg.norm(p[w[-1]+1,:2]-p[w[0],:2]))) for w in windows])
        feet[side] = entry
    root = np.array([r['hips_world_m'] for r in rows])
    seam_dt = 1 / fps
    seam_speed = np.linalg.norm(points[0]-points[-1], axis=1) / seam_dt
    vfirst = (points[1]-points[0]) / dt[0]
    vlast = (points[-1]-points[-2]) / dt[-1]
    return dict(sample_count=len(rows), frame_start=rows[0]['frame'], frame_end=rows[-1]['frame'],
        vertices=points.shape[1], all_vertices_finite=bool(np.isfinite(points).all()),
        ground_minimum_z_m=float(points[:,:,2].min()), maximum_penetration_m=max(0, ground-float(points[:,:,2].min())),
        max_vertex_speed_m_s=float(speeds.max()), rms_vertex_speed_m_s=float(np.sqrt(np.mean(speeds**2))),
        max_edge_stretch_ratio=max(r['edge_stretch_max'] for r in rows),
        min_edge_stretch_ratio=min(r['edge_stretch_min'] for r in rows),
        max_edge_p99_ratio=max(r['edge_stretch_p99'] for r in rows),
        min_edge_p01_ratio=min(r['edge_stretch_p01'] for r in rows), feet=feet,
        root=dict(hips_endpoint_m=float(np.linalg.norm(root[-1]-root[0])),
                  hips_axis_range_m=np.ptp(root,axis=0).tolist(),
                  object_origin_range_m=np.ptp(np.array([r['rig_world_m'] for r in rows]),axis=0).tolist()),
        endpoint_seam=dict(max_vertex_gap_m=float(np.linalg.norm(points[-1]-points[0],axis=1).max()),
            implied_max_speed_m_s=float(seam_speed.max()),
            max_velocity_difference_m_s=float(np.linalg.norm(vfirst-vlast,axis=1).max())),
        source_fidelity=dict(max_angle_degrees=max(r['source_error']['max_angle_degrees'] for r in rows),
            max_origin_m=max(r['source_error']['max_origin_m'] for r in rows)))


def measure(scene, actor, source, frames, ground=0, reference_poses=None):
    mesh, rig = actor['mesh'], actor['rig']
    bpy.context.view_layer.update()
    patches = foot_patches(actor)
    edges = np.array([tuple(e.vertices) for e in mesh.data.edges])
    rest = np.array([tuple(mesh.matrix_world @ v.co) for v in mesh.data.vertices])
    lengths = np.linalg.norm(rest[edges[:,0]]-rest[edges[:,1]], axis=1)
    mask = lengths > 1e-7
    rows, samples = [], []
    for frame in frames:
        scene.frame_set(int(frame), subframe=frame-int(frame))
        bpy.context.view_layer.update()
        points = mesh_points(mesh)
        if not np.isfinite(points).all():
            raise ValueError(f'Nonfinite evaluated mesh at {frame}')
        stretch = np.linalg.norm(points[edges[:,0]]-points[edges[:,1]],axis=1)[mask]/lengths[mask]
        feet = {side: dict(heel=points[p['heel']].mean(axis=0).tolist(),
                           toe=points[p['toe']].mean(axis=0).tolist(),
                           heel_minimum_z_m=float(points[p['heel'],2].min()),
                           toe_minimum_z_m=float(points[p['toe'],2].min()),
                           minimum_z_m=float(points[p['all'],2].min())) for side,p in patches.items()}
        rows.append(dict(frame=float(frame), feet=feet, edge_stretch_min=float(stretch.min()),
            edge_stretch_p01=float(np.quantile(stretch,.01)), edge_stretch_p99=float(np.quantile(stretch,.99)),
            edge_stretch_max=float(stretch.max()), hips_world_m=list(rig.matrix_world @ rig.pose.bones['mixamorig1:Hips'].matrix.translation),
            rig_world_m=list(rig.matrix_world.translation),
            source_error=pose_error(source,rig,reference_poses[1+(frame-1)%31] if reference_poses else None)))
        samples.append(points)
    return dict(summary=summarize(rows,samples,scene.render.fps,ground), frames=rows), samples


def exclusive_output(output):
    output = Path(output).absolute()
    if output.exists() or output.is_symlink():
        raise FileExistsError(f'Refusing existing quality directory: {output}')
    return output


def seam_metrics(scene, mesh):
    result = []
    for frame in (32,63):
        positions = []
        for time in (frame-.05, frame, frame+.05):
            scene.frame_set(int(time), subframe=time-int(time))
            bpy.context.view_layer.update()
            positions.append(mesh_points(mesh))
        left = (positions[1]-positions[0])*600
        right = (positions[2]-positions[1])*600
        scene.frame_set(frame-31)
        bpy.context.view_layer.update()
        result.append(dict(frame=frame,
            periodic_pose_gap_m=float(np.linalg.norm(positions[1]-mesh_points(mesh),axis=1).max()),
            near_seam_velocity_difference_m_s=float(np.linalg.norm(right-left,axis=1).max()),
            max_seam_speed_m_s=float(np.linalg.norm((left+right)/2,axis=1).max())))
    return result


def studio(scene, ground):
    engines = scene.render.bl_rna.properties['engine'].enum_items.keys()
    scene.render.engine = 'BLENDER_EEVEE' if 'BLENDER_EEVEE' in engines else 'BLENDER_EEVEE_NEXT'
    scene.render.resolution_x, scene.render.resolution_y = 640,360
    scene.render.resolution_percentage = 100
    scene.frame_start, scene.frame_end = 1,90
    if hasattr(scene.eevee, 'taa_render_samples'):
        scene.eevee.taa_render_samples = 16
    scene.render.image_settings.file_format = 'PNG'
    scene.render.film_transparent = False
    world = bpy.data.worlds.new('WalkingQualityWorld')
    world.use_nodes = True
    world.node_tree.nodes['Background'].inputs['Color'].default_value = (.12,.14,.18,1)
    world.node_tree.nodes['Background'].inputs['Strength'].default_value = .45
    scene.world = world
    bpy.ops.mesh.primitive_plane_add(size=20, location=(0,0,ground))
    floor = bpy.context.object
    floor.name = 'Static_Checker_Floor'
    mat = bpy.data.materials.new('WalkingQuality_Floor')
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    checker = nodes.new('ShaderNodeTexChecker')
    checker.inputs['Color1'].default_value = (.16,.19,.23,1)
    checker.inputs['Color2'].default_value = (.26,.29,.33,1)
    checker.inputs['Scale'].default_value = 40
    mat.node_tree.links.new(checker.outputs['Color'], nodes['Principled BSDF'].inputs['Base Color'])
    nodes['Principled BSDF'].inputs['Roughness'].default_value = .85
    floor.data.materials.append(mat)
    def aim(obj):
        obj.rotation_euler = (Vector((0,0,.92))-obj.location).to_track_quat('-Z','Y').to_euler()
    for name, position, power, size in [('Key',(2,-3,4),650,2),('Fill',(-3,-1,3),250,3),('Rim',(1,3,3),450,2)]:
        data = bpy.data.lights.new('WalkingQuality_'+name,'AREA')
        data.energy, data.shape, data.size = power,'DISK',size
        obj = bpy.data.objects.new(data.name,data)
        scene.collection.objects.link(obj)
        obj.location = position
        aim(obj)
    data = bpy.data.cameras.new('WalkingQuality_Camera')
    data.type, data.ortho_scale = 'ORTHO',4.4
    camera = bpy.data.objects.new(data.name,data)
    scene.collection.objects.link(camera)
    camera.location = (3,-5,2.6)
    aim(camera)
    scene.camera = camera
    bpy.context.view_layer.update()


def framing(scene, samples):
    depsgraph = bpy.context.evaluated_depsgraph_get()
    projection = scene.camera.calc_matrix_camera(depsgraph,x=640,y=360)
    matrix = np.array(projection @ scene.camera.matrix_world.inverted())
    low, high = np.array([1.,1.]), np.array([0.,0.])
    for points in samples:
        homogeneous = np.column_stack((points,np.ones(len(points)))) @ matrix.T
        xy = (homogeneous[:,:2]/homogeneous[:,3,None]+1)/2
        low, high = np.minimum(low,xy.min(axis=0)), np.maximum(high,xy.max(axis=0))
    if not (np.all(low > .02) and np.all(high < .98)):
        raise ValueError(f'Full-body framing failed: {low}, {high}')
    return dict(minimum_xy=low.tolist(), maximum_xy=high.tolist(), all_vertices_all_samples_inside=True)


def prepare(output=OUTPUT):
    output = exclusive_output(output)
    scene = fresh_scene()
    source = source_rig(scene)
    actor = create_character('QualityWalker')
    shared = apply_action(actor['rig'], 'AN_Mixamo_Walking')
    rest = rest_metrics(source,actor['rig'])
    frames = [1+i/2 for i in range(63)]
    baseline, _ = measure(scene,actor,source,frames)
    corrected = bake_source_pose(scene,source,actor)
    correction, _ = measure(scene,actor,source,frames)
    # Explicit shipment gate: source fidelity and worst expansion must not regress.
    a,b = baseline['summary'], correction['summary']
    if b['source_fidelity']['max_angle_degrees'] >= .1 or b['max_edge_stretch_ratio'] > a['max_edge_stretch_ratio']*1.02:
        raise ValueError('Correction failed source-fidelity/deformation gate')
    reference = {}
    for frame in frames[:-1]:
        scene.frame_set(int(frame),subframe=frame-int(frame))
        bpy.context.view_layer.update()
        reference[frame] = {p.name: source.matrix_world @ p.matrix for p in source.pose.bones}
    loop_action(actor['rig'],corrected)
    demo_frames = [1+i/2 for i in range(179)]
    demo, samples = measure(scene,actor,source,demo_frames,reference_poses=reference)
    if demo['summary']['source_fidelity']['max_angle_degrees'] > a['source_fidelity']['max_angle_degrees']:
        raise ValueError('Periodic interpolation worsened source fidelity beyond direct reuse')
    ground = demo['summary']['ground_minimum_z_m']-.001
    # Reclassify contact using the actual static floor; do not move/hide the feet.
    demo['summary'] = summarize(demo['frames'],samples,30,ground)
    seams = seam_metrics(scene,actor['mesh'])
    studio(scene,ground)
    bounds = framing(scene,samples)
    source.hide_render = True
    scene['walking_quality_note'] = 'In-place treadmill; moving soles on static floor, not grounded locomotion or collision proof.'
    scene['period_frames'] = 31
    scene['floor_height_m'] = ground
    scene.frame_set(1)
    output.mkdir(parents=True,exist_ok=False)
    scene.render.filepath = str(output/'frames/frame_')
    (output/'frames').mkdir()
    result = dict(blender=bpy.app.version_string,rest=rest,baseline=baseline,corrected=correction,demo=demo,
        demo_integer_source_fidelity=dict(max_angle_degrees=max(r['source_error']['max_angle_degrees'] for r in demo['frames'] if r['frame'].is_integer()),
            max_origin_m=max(r['source_error']['max_origin_m'] for r in demo['frames'] if r['frame'].is_integer())),
        source_reference='Explicit cached source world poses at 1+((demo_frame-1)%31); no per-curve cycle assumptions.',
        seams=seams,framing=bounds,ground_z_m=ground,
        duration=dict(source_frames=32,source_elapsed_s=31/30,source_inclusive_playback_s=32/30,
            loop_period_frames=31,demo_frames=90,demo_fps=30,demo_seconds=3),
        correction='Full source world pose baked into private target local channels; target rest/mesh unchanged. Source proportions retained in animation.',
        loop='Source frame32 duplicates1; omit duplicate held endpoint. Central cyclic Bezier tangents change subframe interpolation, not integer poses. No time stretch.',
        limitations=['In-place treadmill; substantial world-space contact sliding remains on static floor.',
            'Heuristic weighted skin heel/toe patches: 25mm floor proximity and <0.25m/s vertical centroid speed; no physical collision proof.',
            'Edge extremes include severe localized compression; robust 1/99 percentiles are reported, not a no-artifact claim.',
            'Ground plane set 1mm below global sampled demo minimum; not IK or foot locking. Between half-frame samples unproven.',
            'Final frame90 is not a loop endpoint: endpoint_seam for demo is hypothetical90-to1, not an actual playback transition. See seams32/63.'])
    (output/'metrics.json').write_text(json.dumps(result,indent=2)+'\n')
    bpy.data.libraries.write(str(output/'scene.blend'),{scene,corrected},path_remap='RELATIVE')
    print('Prepared full-duration evidence and reusable scene:',output)
    print(json.dumps(dict(baseline=a,corrected=b,demo=demo['summary'],seams=seams,framing=bounds)))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=OUTPUT, help='NEW exclusive evidence/scene directory; never overwrite')
    args = parser.parse_args(sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else [])
    try:
        prepare(args.output)
    except (FileExistsError,ValueError) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    main()
