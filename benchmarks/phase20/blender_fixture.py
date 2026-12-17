"""Blender-only fixture: a lit rotating cube; no imported assets."""

from pathlib import Path
import sys

import bpy
from mathutils import Vector


def aim(obj, target):
    obj.rotation_euler = (Vector(target) - obj.location).to_track_quat('-Z', 'Y').to_euler()


def main():
    start, end, directory, fps, *rgb = sys.argv[sys.argv.index('--') + 1:]
    start, end = int(start), int(end)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.engine = 'CYCLES'
    scene.cycles.device = 'CPU'
    scene.cycles.samples = 8
    scene.cycles.use_adaptive_sampling = False
    scene.cycles.use_denoising = False
    scene.render.threads_mode = 'FIXED'
    scene.render.threads = 4
    scene.render.resolution_x = 256
    scene.render.resolution_y = 144
    scene.render.resolution_percentage = 100
    scene.render.fps = int(fps)
    scene.frame_start, scene.frame_end = start, end
    scene.render.image_settings.file_format = 'PNG'
    scene.render.image_settings.color_mode = 'RGB'
    scene.view_settings.view_transform = 'Standard'

    bpy.ops.mesh.primitive_plane_add(size=200)
    bpy.ops.mesh.primitive_cube_add(size=1.35, location=(0, 0, .68))
    cube = bpy.context.object
    material = bpy.data.materials.new('Procedural shot color')
    material.use_nodes = True
    shader = material.node_tree.nodes.get('Principled BSDF')
    shader.inputs['Base Color'].default_value = (*map(float, rgb), 1)
    shader.inputs['Roughness'].default_value = .6
    cube.data.materials.append(material)

    bpy.ops.object.camera_add(location=(4, -6, 3.7))
    scene.camera = bpy.context.object
    scene.camera.data.type = 'ORTHO'
    scene.camera.data.ortho_scale = 4.3
    aim(scene.camera, (0, 0, .6))
    bpy.ops.object.light_add(type='AREA', location=(1, -3, 5))
    light = bpy.context.object
    light.data.energy, light.data.shape, light.data.size = 550, 'DISK', 4
    aim(light, (0, 0, 0))

    for frame in range(start, end + 1):
        scene.frame_set(frame)
        scene.cycles.seed = frame - start
        cube.rotation_euler.z = .35 + .12 * (frame - start)
        scene.render.filepath = str(Path(directory) / f'{frame:06d}.png')
        bpy.ops.render.render(write_still=True)


if __name__ == '__main__':
    main()
