"""Place the packaged mannequin, or save an exclusive studio preview scene; never render."""
import argparse
import json
import math
from pathlib import Path
import sys

import bpy
from mathutils import Vector

ROOT = Path(__file__).resolve().parents[1]
BUNDLE = ROOT / 'assets/characters/mixamo-mannequin-v1'
OUTPUT = ROOT / 'projects/phase6-mannequin'
ASSET = 'CH_MixamoMannequin'


def load_asset(asset_id=ASSET, mode='append', location=(0, 0, 0), scene=None):
    """Return an independent instance; reuse internals by library identity and mode.

    Coordinates are meters. Destination units/settings/active scene are untouched.
    Appended internals and animation are shared; use instance transforms for placement.
    """
    if mode not in ('append', 'link'):
        raise ValueError(f'Invalid mode: {mode}; expected append or link')
    if asset_id != ASSET:
        raise ValueError(f'Unknown asset_id: {asset_id}')
    position = tuple(float(v) for v in location)
    if len(position) != 3 or not all(math.isfinite(v) for v in position):
        raise ValueError('location must contain three finite meter coordinates')
    scene = bpy.context.scene if scene is None else scene
    if not isinstance(scene, bpy.types.Scene) or scene.library:
        raise ValueError('scene must be a local Blender Scene')
    library = (BUNDLE / 'library.blend').resolve()
    if not library.is_file():
        raise FileNotFoundError(f'Asset library not found: {library}')
    manifest = json.loads((BUNDLE / 'manifest.json').read_text())
    provenance = dict(mannequin_asset_id=ASSET, mannequin_mode=mode,
                      mannequin_library=str(library), mannequin_version=manifest['version'],
                      mannequin_source_sha256=manifest['source']['sha256'],
                      mannequin_library_sha256=manifest['outputs']['library.blend']['sha256'])
    collection = None
    for candidate in bpy.data.collections:
        if mode == 'link':
            owned = (candidate.library and candidate.name == ASSET and
                     Path(bpy.path.abspath(candidate.library.filepath)).resolve() == library and
                     candidate.get('source_sha256') == manifest['source']['sha256'])
        else:
            owned = candidate.library is None and all(candidate.get(k) == v for k, v in provenance.items())
        if owned:
            collection = candidate
            break
    if collection is None:
        with bpy.data.libraries.load(str(library), link=(mode == 'link')) as (available, loaded):
            if ASSET not in available.collections:
                raise ValueError(f'Asset collection missing from library: {ASSET}')
            loaded.collections = [ASSET]
        collection = loaded.collections[0]
        if mode == 'append':
            for key, value in provenance.items():
                collection[key] = value
    instance = bpy.data.objects.new(f'{ASSET}_{mode}_Instance', None)
    instance.instance_type = 'COLLECTION'
    instance.instance_collection = collection
    instance.location = position
    for key, value in provenance.items():
        instance[key] = value
    scene.collection.objects.link(instance)
    return instance


def build_demo(output=OUTPUT):
    """Save only a new dedicated studio scene with relative library links; no render.

    Existing destinations (including symlinks) are refused before any allocation.
    The caller's scene remains active. Failed writes may leave a partial directory.
    """
    output = Path(output).absolute()
    if output.exists() or output.is_symlink():
        raise FileExistsError(f'Refusing existing demo directory: {output}')
    output.mkdir(parents=True, exist_ok=False)
    scene = bpy.data.scenes.new('CH_MannequinPreview')
    scene.unit_settings.system = 'METRIC'
    scene.unit_settings.scale_length = 1
    scene.render.engine = 'CYCLES'
    scene.cycles.samples = 16
    scene.render.resolution_x = scene.render.resolution_y = 640
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = 'PNG'
    scene.render.filepath = '//preview'
    scene.frame_start = scene.frame_end = 1
    load_asset(mode='link', scene=scene)
    world = bpy.data.worlds.new('CH_PreviewWorld')
    world.use_nodes = True
    world.node_tree.nodes['Background'].inputs['Color'].default_value = (.16, .16, .16, 1)
    world.node_tree.nodes['Background'].inputs['Strength'].default_value = .4
    scene.world = world

    def aim(obj, target):
        obj.rotation_euler = (Vector(target)-obj.location).to_track_quat('-Z', 'Y').to_euler()

    for name, xyz, power, size in [('Key', (2, -3, 4), 450, 3),
                                    ('Fill', (-3, -2, 2), 230, 3),
                                    ('Rim', (1, 2, 3), 500, 2)]:
        light = bpy.data.lights.new('CH_' + name, 'AREA')
        light.energy, light.size = power, size
        obj = bpy.data.objects.new(light.name, light)
        scene.collection.objects.link(obj)
        obj.location = xyz
        aim(obj, (0, 0, .9))
    camera = bpy.data.cameras.new('CH_PreviewCamera')
    camera.type = 'ORTHO'
    camera.ortho_scale = 2.6
    obj = bpy.data.objects.new(camera.name, camera)
    scene.collection.objects.link(obj)
    obj.location = (3, -5, 2.5)
    aim(obj, (0, 0, .9))
    scene.camera = obj
    scene['description'] = 'Full-body three-quarter neutral mannequin studio; no rendered preview yet.'
    bpy.data.libraries.write(str(output / 'scene.blend'), {scene}, path_remap='RELATIVE')
    return scene


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=OUTPUT,
                        help='exclusive NEW directory for scene.blend; existing paths refused')
    args = parser.parse_args(sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else [])
    try:
        scene = build_demo(args.output)
    except FileExistsError as exc:
        parser.error(str(exc))
    print(f'Saved {scene.name}: {args.output / "scene.blend"}; 640x640; no render')


if __name__ == '__main__':
    main()
