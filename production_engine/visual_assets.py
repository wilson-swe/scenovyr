"""Blender-only bounded decoding and actual scene binding; no asset scripts."""
import array
import math
from pathlib import Path
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from asset_library import read_json
from asset_library.visual import bundle_at


def decode(path):
    import bpy
    image = bpy.data.images.load(str(path), check_existing=False)
    width, height = image.size
    if not 0 < width <= 4096 or not 0 < height <= 4096 or not 1 <= image.channels <= 4:
        raise ValueError('visual image dimensions out of bounds')
    pixels = array.array('f', [0]) * len(image.pixels)
    image.pixels.foreach_get(pixels)
    if len(pixels) != width * height * image.channels or not all(math.isfinite(v) for v in pixels):
        raise ValueError('incomplete or nonfinite full pixel decode')
    return image, dict(path=str(path), dimensions=[width, height], decoded_values=len(pixels), finite=True)


def bind(root, bundle, scene, *, target=None, location=(0, 0, 0)):
    """Recheck pins immediately before/after import; return only actual bindings."""
    import bpy
    if bpy.context.preferences.filepaths.use_scripts_auto_execute:
        raise ValueError('visual imports require disabled automatic execution')
    root = Path(root)
    paths = bundle_at(root, bundle)
    images, evidence = {}, []
    for name, path in paths.items():
        if Path(name).suffix.lower() != '.fbx':
            image, facts = decode(path)
            images[name] = image
            evidence.append(facts)
    category = bundle['category']
    objects, nodes = [], []
    bpy.context.window.scene = scene
    if category == 'model':
        before = set(bpy.data.objects)
        before_images = set(bpy.data.images)
        result = bpy.ops.import_scene.fbx(filepath=paths[bundle['path']], use_anim=False, use_image_search=False)
        imported = set(bpy.data.objects) - before
        meshes = [o for o in imported if o.type == 'MESH']
        if result != {'FINISHED'} or not meshes:
            raise ValueError('visual FBX imported no meshes')
        # Ignore embedded locations, including absolute paths. Only operator
        # basename remaps to fully hashed and decoded dependencies may be bound.
        refs = bundle['references']
        for image in set(bpy.data.images) - before_images:
            basename = image.filepath.replace('\\', '/').rsplit('/', 1)[-1]
            if basename not in refs:
                raise ValueError('unmapped FBX texture dependency: ' + basename)
            image.user_remap(images[refs[basename]])
        for obj in meshes:
            if not obj.data.vertices or not obj.data.polygons or len(obj.data.vertices) > 500000:
                raise ValueError('invalid or oversized model geometry')
            coordinates = [obj.matrix_world @ vertex.co for vertex in obj.data.vertices]
            if not all(math.isfinite(v) for co in coordinates for v in co):
                raise ValueError('nonfinite model geometry')
            dimensions = [max(co[i] for co in coordinates) - min(co[i] for co in coordinates) for i in range(3)]
            if max(dimensions) > 20 or max(dimensions) < .001:
                raise ValueError('model scale outside lightweight metre bounds')
            if not all(math.isfinite(v) for row in obj.matrix_world for v in row):
                raise ValueError('invalid model orientation')
            if not obj.data.materials or any(m is None or not m.use_nodes for m in obj.data.materials):
                raise ValueError('missing model materials')
            for material in obj.data.materials:
                for node in material.node_tree.nodes:
                    if node.type == 'TEX_IMAGE':
                        if node.image not in images.values() or not node.outputs['Color'].is_linked:
                            raise ValueError('unbound model image node')
                        if (node.image != images.get(bundle['maps'].get('base_color'))
                                and '_emission_' not in Path(node.image.filepath).name):
                            node.image.colorspace_settings.name = 'Non-Color'
                        nodes.append(dict(material=material.name, node=node.name, image=node.image.filepath))
            objects.append(dict(name=obj.name, dimensions=dimensions,
                                rotation=list(obj.rotation_euler), vertices=len(obj.data.vertices)))
        for obj in imported:
            if obj.parent not in imported:
                obj.location += __import__('mathutils').Vector(location)
    elif category == 'material':
        if target is None or target.type != 'MESH':
            raise ValueError('PBR consumption requires exact mesh target')
        material = bpy.data.materials.new('P15_' + bundle['source_id'])
        material.use_nodes = True
        shader = material.node_tree.nodes.get('Principled BSDF')
        links = material.node_tree.links
        for role, name in bundle['maps'].items():
            node = material.node_tree.nodes.new('ShaderNodeTexImage')
            node.image = images[name]
            if role != 'base_color':
                node.image.colorspace_settings.name = 'Non-Color'
            output = node.outputs['Color']
            if role == 'normal':
                normal = material.node_tree.nodes.new('ShaderNodeNormalMap')
                links.new(output, normal.inputs['Color'])
                output = normal.outputs['Normal']
            socket = {'base_color': 'Base Color', 'roughness': 'Roughness',
                      'normal': 'Normal', 'metallic': 'Metallic'}[role]
            links.new(output, shader.inputs[socket])
            nodes.append(dict(material=material.name, node=node.name, role=role, image=node.image.filepath))
        target.data.materials.clear()
        target.data.materials.append(material)
        objects.append(dict(name=target.name, material=material.name))
    else:
        world = bpy.data.worlds.new('P15_' + bundle['source_id'])
        world.use_nodes = True
        node = world.node_tree.nodes.new('ShaderNodeTexEnvironment')
        node.image = images[bundle['path']]
        world.node_tree.links.new(node.outputs['Color'], world.node_tree.nodes['Background'].inputs['Color'])
        scene.world = world
        nodes.append(dict(world=world.name, node=node.name, image=node.image.filepath))
    bundle_at(root, bundle)
    return dict(ok=True, objects=objects, nodes=nodes, images=evidence,
                scale_units='metres', orientation='finite imported transforms; no semantic upright certification')


def visual_bindings(report):
    """Stable exact IDs and binding pins; subprocess datablock names are not pins."""
    return {e['id']: dict(asset_id=e['selection']['assets'][0]['id'],
                binding={k: v for k, v in e['visual'].items() if k != 'observed'})
            for e in report.get('needs', []) if 'visual' in e}


def apply_resources(document, base_dir, scene, *, expected=None):
    """Same selection adapter as planning; exact IDs revalidated at use time."""
    from production_engine.resources import resolve
    _, report, _ = resolve(document, base_dir)
    if expected is not None and visual_bindings(report) != visual_bindings(expected):
        raise ValueError('Planned visual bindings changed before consumption')
    unavailable = [r['id'] for r in report['needs'] if r['required'] and not r['ready']]
    if unavailable:
        raise ValueError('Required resources unavailable for consumption: ' + ', '.join(unavailable))
    consumed = []
    for entry in report['needs']:
        binding = entry.get('visual')
        if binding is None:
            continue
        target = None
        if 'target' in binding:
            visible = {obj.name: obj for obj in scene.objects}
            for obj in scene.objects:
                if obj.instance_collection:
                    visible.update({child.name: child for child in obj.instance_collection.all_objects})
            target = visible.get(binding['target'])
            if target is None:
                raise ValueError('visual material target is not in production scene')
        observed = bind(binding['root'], binding['bundle'], scene,
                        target=target, location=binding.get('location', (0, 0, 0)))
        if observed.get('ok') is not True:
            raise ValueError('visual binding did not succeed')
        entry['observed'] = observed
        consumed.append(entry['selection']['assets'][0]['id'])
    report['consumed_ids'] = sorted(set(consumed))
    report['consumed_visual_ids'] = sorted(set(consumed))
    return report


def validate_saved_resources(run):
    """Fail before opening a saved .blend if any consumed bundle changed.

    Saved reports are consistency receipts, never approval. Fresh operator pins,
    bytes and our own decoder/importer must still validate the exact old binding.
    Observed Blender datablock names are not stable across subprocesses.
    """
    from production_engine.resources import resolve
    run = Path(run)
    request = read_json(run / 'request.json')
    saved = read_json(run / 'composition.json').get('resources', {})
    document = request.get('resources')
    requested = document and any('binding' in e for e in document.get('needs', []))
    if not requested and not saved.get('consumed_visual_ids'):
        return
    if not document:
        raise ValueError('Saved visual bindings differ from current resources')
    _, fresh, _ = resolve(document, run)

    current, previous = visual_bindings(fresh), visual_bindings(saved)
    identities = sorted({e['asset_id'] for e in previous.values()})
    if (current != previous or saved.get('consumed_visual_ids') != identities or
            not set(identities) <= set(saved.get('consumed_ids', [])) or
            any(e['required'] and not e['ready'] for e in fresh['needs'])):
        raise ValueError('Saved visual bindings differ from current resources')


if __name__ == '__main__':
    import bpy
    from scripts.free_audio_library import atomic_json
    request, output = sys.argv[sys.argv.index('--') + 1:]
    value = read_json(request)
    scene = bpy.context.scene
    target = None
    if value['bundle']['category'] == 'material':
        bpy.ops.mesh.primitive_plane_add()
        target = bpy.context.object
    observed = bind(value['root'], value['bundle'], scene, target=target)
    atomic_json(Path(output), observed)
