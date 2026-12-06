"""Package user-supplied local FBX actions into an exclusive evaluated catalog; never render."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import sys

import bpy
from mathutils import Vector

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT/'scripts') not in sys.path:
    sys.path.insert(0, str(ROOT/'scripts'))
SOURCE = ROOT/'assets/animations'
OUTPUT = SOURCE/'mixamo-animation-catalog-v1'
EXPECTED = ('Walking.fbx','Running.fbx','Idle.fbx','Sitting.fbx','Stand Up.fbx','Looking Around.fbx')
IMPORT_SETTINGS = dict(use_anim=True, automatic_bone_orientation=False)
LICENSE = 'Project-internal use only; redistribution rights unverified.'


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def fingerprint(rig, include_rest=False):
    bones = {b.name: dict(parent=b.parent.name if b.parent else None) for b in rig.data.bones}
    if include_rest:
        for b in rig.data.bones:
            bones[b.name]['matrix'] = [list(row) for row in b.matrix_local]
    return hashlib.sha256(json.dumps(bones, sort_keys=True).encode()).hexdigest()


def channels(action, slot):
    return [fc for layer in action.layers for strip in layer.strips
            for bag in strip.channelbags if bag.slot_handle == slot.handle for fc in bag.fcurves]


def preflight(source, output):
    if output.exists() or output.is_symlink():
        raise FileExistsError(f'Refusing existing output bundle: {output}')
    if not source.is_dir():
        raise ValueError(f'Source directory missing: {source}')
    paths = sorted(p for p in source.iterdir() if p.is_file() and p.suffix.lower() == '.fbx')
    if source == SOURCE.resolve():
        missing = sorted(set(EXPECTED)-{p.name for p in paths})
        if missing:
            raise ValueError(f'Missing supplied clips: {missing}')
    if not paths:
        raise ValueError('No local FBX clips discovered')
    ids = ['AN_Mixamo_'+re.sub(r'[^A-Za-z0-9]+','_',p.stem).strip('_') for p in paths]
    if len(set(ids)) != len(ids):
        raise ValueError('Discovered clip names produce duplicate action IDs')
    for path in paths:
        with path.open('rb') as stream:
            if not stream.read(23).startswith(b'Kaydara FBX Binary'):
                raise ValueError(f'Unusable binary FBX: {path}')
    return list(zip(paths,ids))


def compatibility(source, target):
    if fingerprint(source) != fingerprint(target):
        raise ValueError('Source skeleton bone names/parents differ from mannequin')
    deltas = {}
    for bone in source.data.bones:
        other = target.data.bones[bone.name]
        a, b = source.matrix_world @ bone.matrix_local, target.matrix_world @ other.matrix_local
        angle = a.to_quaternion().rotation_difference(b.to_quaternion()).angle
        deltas[bone.name] = dict(origin_delta_m=(a.translation-b.translation).length,
            orientation_delta_degrees=math.degrees(min(angle, 2*math.pi-angle)),
            max_local_matrix_delta=max(abs(x-y) for row,otherrow in zip(bone.matrix_local,other.matrix_local)
                                       for x,y in zip(row,otherrow)))
    mismatches = sum(d['max_local_matrix_delta'] > 1e-6 for d in deltas.values())
    return dict(names_and_parents_match=True, bone_count=len(deltas), rest_mismatch_bones=mismatches,
                rest_deltas=deltas, source_rest_fingerprint=fingerprint(source,True),
                target_rest_fingerprint=fingerprint(target,True),
                label='direct-action evaluated compatible; rest mismatch; not retarget fidelity proof',
                limitation='Five sampled frames; not exhaustive contact, foot-slide or retarget validation.')


def evaluate(scene, rig, mesh, action, slot, frames):
    for b in rig.pose.bones:
        b.rotation_mode = 'QUATERNION'
    rig.animation_data_create()
    rig.animation_data.action = action
    rig.animation_data.action_slot = slot
    samples, hips = [], []
    for frame in frames:
        scene.frame_set(frame)
        obj = mesh.evaluated_get(bpy.context.evaluated_depsgraph_get())
        points = [obj.matrix_world @ v.co for v in obj.data.vertices]
        if len(points) != 14442 or not all(math.isfinite(c) for p in points for c in p):
            raise ValueError('Nonfinite or unexpected evaluated mannequin geometry')
        samples.append(points)
        hips.append(list(rig.matrix_world @ rig.pose.bones['mixamorig1:Hips'].matrix.translation))
    movement = max((p-q).length for sample in samples[1:] for p,q in zip(sample,samples[0]))
    if movement <= .001:
        raise ValueError('No meaningful sampled mesh deformation')
    return dict(frames=frames, vertices=14442, finite=True, maximum_displacement_m=movement), hips


def export_catalog(source=SOURCE, output=OUTPUT):
    """Write a NEW bundle only. Import failures retain the allocated new output.

    Intended for a disposable Blender process; imports live in dedicated scenes.
    Destination objects, active scene, units and FPS are never modified. All actual
    top-level FBX files are discovered; the default six-file inventory is required.
    No partial-success mode: absent actions, ambiguity or incompatibility fail.
    """
    from load_animation_asset import create_character
    source, output = Path(source).resolve(), Path(output).absolute()
    discovered = preflight(source, output)
    previous = bpy.context.window.scene
    output.mkdir(parents=True, exist_ok=False)
    entries, actions = [], set()
    try:
        for path, action_id in discovered:
            scene = bpy.data.scenes.new(action_id+'_Validation')
            bpy.context.window.scene = scene
            scene.unit_settings.system = 'METRIC'
            scene.unit_settings.scale_length = 1
            bpy.ops.import_scene.fbx(filepath=str(path), **IMPORT_SETTINGS)
            rigs = [o for o in scene.objects if o.type == 'ARMATURE']
            if len(rigs) != 1 or any(o.type == 'MESH' for o in scene.objects):
                raise ValueError(f'Expected one animation-only armature: {path}')
            imported = rigs[0]
            if not imported.animation_data or not imported.animation_data.action:
                raise ValueError(f'No usable action: {path}')
            action = imported.animation_data.action
            slot = imported.animation_data.action_slot
            if slot is None or slot.target_id_type != 'OBJECT' or len(action.slots) != 1:
                raise ValueError(f'Expected one assigned OBJECT action slot: {path}')
            original_name = action.name
            curves = channels(action,slot)
            if not curves:
                raise ValueError(f'Empty action: {path}')
            start,end = map(float,action.frame_range)
            fps = scene.render.fps/scene.render.fps_base
            if start != int(start) or end != int(end) or end <= start or fps <= 0:
                raise ValueError(f'Invalid frame range/FPS: {path}')
            actor = create_character(scene=scene)
            # Imported object transforms and copied hierarchy must be evaluated
            # before comparing world-meter rest origins (FBX uses scaled rigs).
            scene.frame_set(1)
            bpy.context.view_layer.update()
            result = compatibility(imported,actor['rig'])
            paths = sorted({fc.data_path for fc in curves})
            for data_path in paths:
                try:
                    actor['rig'].path_resolve(data_path)
                except (ValueError,KeyError) as exc:
                    raise ValueError(f'Unresolved animation channel: {data_path}') from exc
            frames = sorted(set(round(start+(end-start)*i/4) for i in range(5)))
            evaluated, hips = evaluate(scene,actor['rig'],actor['mesh'],action,slot,frames)
            result['evaluated'] = evaluated
            name = path.stem
            tags = ['animation','mixamo',name.lower().replace(' ','-'),'v1']
            action.name = action_id
            if action.name != action_id:
                raise ValueError(f'Action ID already allocated: {action_id}')
            action.use_fake_user = True
            action.asset_mark()
            action.asset_data.description = result['label']+'. '+LICENSE
            for tag in tags:
                action.asset_data.tags.new(tag)
            source_hash = sha256(path)
            action['animation_id'] = action_id
            action['source_sha256'] = source_hash
            action['license'] = LICENSE
            root_paths = [p for p in paths if not p.startswith('pose.bones[')]
            displacement = (Vector(hips[-1])-Vector(hips[0])).length
            extent = max((Vector(p)-Vector(hips[0])).length for p in hips)
            entries.append(dict(id=action_id,name=name,tags=tags,
                duration=dict(start_frame=start,end_frame=end,fps=fps,frames=int(end-start+1),
                              elapsed_seconds=(end-start)/fps,playback_seconds=(end-start+1)/fps),
                source=dict(path=str(path.relative_to(ROOT)) if path.is_relative_to(ROOT) else str(path),
                            bytes=path.stat().st_size,sha256=source_hash,original_action_name=original_name),
                source_slot=dict(identifier=slot.identifier,target_id_type=slot.target_id_type),
                import_settings=IMPORT_SETTINGS,blender=bpy.app.version_string,
                skeleton=dict(fingerprint=fingerprint(imported),bones=len(imported.data.bones),
                    names=sorted(b.name for b in imported.data.bones),
                    parents={b.name:b.parent.name if b.parent else None for b in imported.data.bones}),
                data_paths=paths,curve_count=len(curves),compatibility=result,
                motion=dict(method='five evaluated target samples, world meters',hips_samples_m=hips,
                    hips_endpoint_displacement_m=displacement,hips_sample_extent_m=extent,
                    hips_classification='translating' if displacement>.05 else 'near-in-place endpoints',
                    root_classification='object channels present' if root_paths else 'no object channels; hips-driven',
                    root_data_paths=root_paths)))
            actions.add(action)
        library = output/'library.blend'
        bpy.data.libraries.write(str(library),actions,fake_user=True,path_remap='RELATIVE')
        result = dict(schema_version=1,version='1.0.0',blender=bpy.app.version_string,
            provenance='User-supplied local Mixamo-identifying FBX files; no download/account/license verification.',
            license=LICENSE,discovery='All top-level FBX files; default supplied six are required; no silent skips.',
            missing_or_unusable=[],clips=entries,library=dict(path='library.blend',bytes=library.stat().st_size,sha256=sha256(library)))
        with (output/'catalog.json').open('x') as stream:
            json.dump(result,stream,indent=2)
            stream.write('\n')
        return result
    except Exception as exc:
        with (output/'failure.json').open('x') as stream:
            json.dump(dict(error=str(exc),completed_clip_ids=[e['id'] for e in entries],partial_success=False),stream,indent=2)
        raise
    finally:
        bpy.context.window.scene = previous


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source',type=Path,default=SOURCE,help='local top-level binary FBX directory, read only')
    parser.add_argument('--output',type=Path,default=OUTPUT,help='exclusive NEW bundle directory; failed output retained')
    args = parser.parse_args(sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else [])
    try:
        result = export_catalog(args.source,args.output)
    except (FileExistsError,ValueError) as exc:
        parser.error(str(exc))
    print(f'Packaged {len(result["clips"])} actions: {args.output}; no render')


if __name__ == '__main__':
    main()
