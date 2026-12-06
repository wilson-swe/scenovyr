"""Place packaged vault collections without changing destination data or units."""
import json
from pathlib import Path

import bpy

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / 'assets/industrial-vault-v1/manifest.json'
LIBRARY = MANIFEST.with_name('library.blend')


def load_asset(asset_id, mode='append', location=(0, 0, 0), scene=None):
    """Return a new local collection-instance empty, positioned in meter coordinates.

    asset_id is an exact manifest Collection identifier (for example IV_Safe).
    Instances share the loaded collection within each mode, including its animation;
    instance transforms are independent, but animation timing is shared. No files
    are written, destination units changed, or pre-existing datablocks edited.
    """
    if mode not in ('append', 'link'):
        raise ValueError(f'Invalid mode: {mode}; expected append or link')
    manifest = json.loads(MANIFEST.read_text())
    if asset_id not in {entry['collection'] for entry in manifest['assets']}:
        raise ValueError(f'Unknown asset_id: {asset_id}')
    library = Path(LIBRARY).resolve()
    if not library.is_file():
        raise FileNotFoundError(f'Asset library not found: {library}')
    position = tuple(float(value) for value in location)
    if len(position) != 3:
        raise ValueError('location must contain three meter coordinates')
    scene = bpy.context.scene if scene is None else scene
    if not isinstance(scene, bpy.types.Scene) or scene.library:
        raise ValueError('scene must be a local Blender Scene')
    provenance = dict(vault_asset_id=asset_id, vault_mode=mode,
                      vault_library=str(library), vault_version=manifest['version'],
                      vault_source_sha256=manifest['source']['sha256'],
                      vault_library_sha256=manifest['library_sha256'],
                      vault_meters_per_unit=manifest['units']['meters_per_unit'])
    collection = None
    for candidate in bpy.data.collections:
        if mode == 'link':
            owned = (candidate.library and candidate.name == asset_id and
                     Path(bpy.path.abspath(candidate.library.filepath)).resolve() == library and
                     candidate.get('source_sha256') == provenance['vault_source_sha256'])
        else:
            owned = (candidate.library is None and
                     all(candidate.get(key) == value for key, value in provenance.items()))
        if owned:
            collection = candidate
            break
    if collection is None:
        with bpy.data.libraries.load(str(library), link=(mode == 'link')) as (available, loaded):
            if asset_id not in available.collections:
                raise ValueError(f'Asset collection missing from library: {asset_id}')
            loaded.collections = [asset_id]
        collection = loaded.collections[0]
        if mode == 'append':
            for key, value in provenance.items():
                collection[key] = value
    instance = bpy.data.objects.new(f'{asset_id}_{mode}_Instance', None)
    instance.instance_type = 'COLLECTION'
    instance.instance_collection = collection
    instance.location = position
    for key, value in provenance.items():
        instance[key] = value
    scene.collection.objects.link(instance)
    return instance
