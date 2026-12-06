"""Load catalog actions onto explicitly private mannequin rigs; save a walking scene, never render."""
import argparse
import json
import math
from pathlib import Path
import sys

import bpy
from mathutils import Vector

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT/'scripts') not in sys.path:
    sys.path.insert(0, str(ROOT/'scripts'))
BUNDLE = ROOT / 'assets/animations/mixamo-animation-catalog-v1'
OUTPUT = ROOT / 'projects/phase6-walking'


def catalog(bundle=BUNDLE):
    return json.loads((Path(bundle)/'catalog.json').read_text())


def clip_entry(action_id, bundle=BUNDLE):
    entries = [c for c in catalog(bundle)['clips'] if c['id'] == action_id]
    if len(entries) != 1:
        raise ValueError(f'Unknown animation_id: {action_id}')
    return entries[0]


def load_action(action_id, bundle=BUNDLE):
    """Append/reuse an immutable shared action by catalog identity, not display name.

    Name collisions are left untouched. Does not set scene FPS or assign animation.
    Caller must not edit shared actions; copy an action before editing keyframes.
    """
    bundle = Path(bundle).resolve()
    entry = clip_entry(action_id, bundle)
    info = catalog(bundle)
    library = bundle/'library.blend'
    if not library.is_file():
        raise FileNotFoundError(library)
    identity = dict(animation_id=action_id, animation_library=str(library),
                    animation_library_sha256=info['library']['sha256'])
    for action in bpy.data.actions:
        if action.library is None and all(action.get(k) == v for k,v in identity.items()):
            return action
    with bpy.data.libraries.load(str(library), link=False) as (available, loaded):
        if entry['id'] not in available.actions:
            raise ValueError(f'Action missing from library: {action_id}')
        loaded.actions = [entry['id']]
    action = loaded.actions[0]
    for k,v in identity.items():
        action[k] = v
    return action


def create_character(name='AnimatedMannequin', scene=None, location=(0,0,0)):
    """Clone the existing loader's entire object dependency graph, never its shared rig.

    Rig/mesh datablocks, hierarchy, modifier targets and animation state are private.
    Materials and immutable actions can be shared. No source rest/basis is changed.
    Returns collection, rig and mesh. Destination scene/settings stay untouched.
    """
    from load_mannequin_asset import load_asset
    scene = bpy.context.scene if scene is None else scene
    position = tuple(float(v) for v in location)
    if len(position) != 3 or not all(math.isfinite(v) for v in position):
        raise ValueError('location must contain three finite meter coordinates')
    if not isinstance(scene, bpy.types.Scene) or scene.library:
        raise ValueError('scene must be a local Blender Scene')
    if not isinstance(name, str) or not name.strip():
        raise ValueError('name must be nonempty')
    instance = load_asset(scene=scene)
    source = instance.instance_collection
    collection = bpy.data.collections.new(name)
    scene.collection.children.link(collection)
    mapping = {}
    for original in source.all_objects:
        obj = original.copy()
        if original.data is not None:
            obj.data = original.data.copy()
        obj.animation_data_clear()
        collection.objects.link(obj)
        mapping[original] = obj
    for original, obj in mapping.items():
        obj.parent = mapping.get(original.parent)
        for modifier in obj.modifiers:
            if modifier.type == 'ARMATURE':
                modifier.object = mapping[modifier.object]
        if obj.parent is None:
            obj.location += Vector(position)
    bpy.data.objects.remove(instance, do_unlink=True)
    rig, = [o for o in mapping.values() if o.type == 'ARMATURE']
    mesh, = [o for o in mapping.values() if o.type == 'MESH']
    rig['animation_private_collection'] = collection.name
    return dict(collection=collection, rig=rig, mesh=mesh)


def validate_rig(rig):
    if not isinstance(rig, bpy.types.Object) or rig.type != 'ARMATURE' or rig.library:
        raise ValueError('Expected a local private armature object')
    collection = bpy.data.collections.get(rig.get('animation_private_collection', ''))
    if (collection is None or rig not in list(collection.objects) or rig.data.users != 1
            or len(rig.users_collection) != 1
            or any(o.instance_collection == collection for o in bpy.data.objects)):
        raise ValueError('Rig must belong to a private character from create_character')


def apply_action(rig, action, bundle=BUNDLE):
    """Assign catalog action and explicit OBJECT slot after mutation-free validation.

    Requires create_character's local private rig. Quaternion channel interpretation
    is set on pose bones; source/target rest matrices and object basis are untouched.
    No general retargeting, FPS change, or rest-pose fidelity guarantee is provided.
    """
    from package_animation_catalog import fingerprint
    validate_rig(rig)
    action_id = action if isinstance(action, str) else action.get('animation_id') if isinstance(action, bpy.types.Action) else None
    entry = clip_entry(action_id, bundle)
    if fingerprint(rig) != entry['skeleton']['fingerprint']:
        raise ValueError('Skeleton bone names/parents do not match catalog')
    for path in entry['data_paths']:
        try:
            rig.path_resolve(path)
        except (ValueError, KeyError) as exc:
            raise ValueError(f'Unresolved action path: {path}') from exc
    if isinstance(action, str):
        action = load_action(action, bundle)
    slots = [s for s in action.slots if s.identifier == entry['source_slot']['identifier'] and s.target_id_type == 'OBJECT']
    if len(slots) != 1 or action.get('source_sha256') != entry['source']['sha256']:
        raise ValueError('Action provenance/slot does not match catalog')
    for bone in rig.pose.bones:
        bone.rotation_mode = 'QUATERNION'
    rig.animation_data_create()
    rig.animation_data.action = action
    rig.animation_data.action_slot = slots[0]
    return action


def build_demo(output=OUTPUT):
    """Exclusive new dedicated scene, relative-independent local dependencies, no render."""
    output = Path(output).absolute()
    if output.exists() or output.is_symlink():
        raise FileExistsError(f'Refusing existing demo directory: {output}')
    # Validate persisted clip before allocating output or scene.
    clip_entry('AN_Mixamo_Walking')
    output.mkdir(parents=True, exist_ok=False)
    previous = bpy.context.window.scene
    scene = bpy.data.scenes.new('AN_WalkingPreview')
    try:
        bpy.context.window.scene = scene
        scene.unit_settings.system = 'METRIC'
        scene.unit_settings.scale_length = 1
        scene.render.fps = 30
        scene.render.engine = 'CYCLES'
        scene.cycles.samples = 16
        scene.render.resolution_x = scene.render.resolution_y = 640
        scene.render.resolution_percentage = 100
        scene.render.image_settings.file_format = 'PNG'
        scene.render.filepath = '//preview'
        actor = create_character(scene=scene)
        apply_action(actor['rig'], 'AN_Mixamo_Walking')
        scene.frame_start, scene.frame_end = 1, 32
        measurements = []
        baseline = None
        for frame in (1,8,16):
            scene.frame_set(frame)
            obj = actor['mesh'].evaluated_get(bpy.context.evaluated_depsgraph_get())
            points = [obj.matrix_world @ v.co for v in obj.data.vertices]
            if baseline is None:
                baseline = points
            measurements.append(dict(frame=frame, lowest_vertex_z_m=min(p.z for p in points),
                                     maximum_deformation_m=max((p-q).length for p,q in zip(points,baseline))))
        chosen = next(m['frame'] for m in measurements[1:] if m['maximum_deformation_m'] > .01)
        scene.frame_set(chosen)
        world = bpy.data.worlds.new('AN_NeutralStudio')
        world.use_nodes = True
        world.node_tree.nodes['Background'].inputs['Color'].default_value = (.16,.16,.16,1)
        world.node_tree.nodes['Background'].inputs['Strength'].default_value = .4
        scene.world = world
        def aim(obj):
            obj.rotation_euler = (Vector((0,0,.9))-obj.location).to_track_quat('-Z','Y').to_euler()
        for name,xyz,power,size in [('Key',(2,-3,4),450,3),('Fill',(-3,-2,2),230,3),('Rim',(1,2,3),500,2)]:
            light = bpy.data.lights.new('AN_'+name,'AREA')
            light.energy, light.size = power,size
            obj = bpy.data.objects.new(light.name,light)
            scene.collection.objects.link(obj)
            obj.location = xyz
            aim(obj)
        camera = bpy.data.cameras.new('AN_WalkingCamera')
        camera.type, camera.ortho_scale = 'ORTHO',2.6
        obj = bpy.data.objects.new(camera.name,camera)
        scene.collection.objects.link(obj)
        obj.location = (3,-5,2.5)
        aim(obj)
        scene.camera = obj
        scene['preview_frame'] = chosen
        scene['foot_plane_note'] = 'Measured lowest mesh vertex only; no contact or foot-slide guarantee. No ground added.'
        bpy.data.libraries.write(str(output/'scene.blend'), {scene}, path_remap='RELATIVE')
        (output/'scene.json').write_text(json.dumps(dict(preview_frame=chosen, measurements=measurements,
            foot_plane_note=scene['foot_plane_note'], rendered=False,
            action_library=str(BUNDLE/'library.blend'), mannequin_library='assets/characters/mixamo-mannequin-v1/library.blend'),indent=2)+'\n')
        return scene
    finally:
        bpy.context.window.scene = previous


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=OUTPUT, help='exclusive NEW walking scene directory; never overwrite')
    args = parser.parse_args(sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else [])
    try:
        scene = build_demo(args.output)
    except (FileExistsError, ValueError) as exc:
        parser.error(str(exc))
    print(f'Saved {scene.name}: {args.output / "scene.blend"}; no render')


if __name__ == '__main__':
    main()
