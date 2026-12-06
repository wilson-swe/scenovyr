"""Bounded hard-surface decoration and cached procedural PBR, in world metres.

Decorates fresh output from the existing generators; never generates a second
station, changes entity origins, or decorates a character. No bpy import at load.
"""
import math
from copy import deepcopy

from .quality import quality_settings


_RECIPES = {
    'painted_metal': (.55, .48, .0004, .045, 0),
    'brushed_metal': (.85, .32, .00015, .008, 0),
    'concrete': (0, .88, .0015, .12, 0),
    'glass': (0, .22, 0, .05, .35),
    'rubber': (0, .86, .00025, .015, 0),
    'plastic': (0, .48, .00015, .025, 0),
    'aged_surface': (.3, .8, .0009, .065, 0),
    'screens': (.1, .28, 0, .025, 0),
}
_CATEGORY = {'metal': 'painted_metal', 'stone': 'concrete', 'rust': 'aged_surface',
             'glass': 'glass', 'dark': 'plastic', 'yellow': 'painted_metal',
             'wood': 'aged_surface', 'white': 'plastic', 'signal': 'screens',
             'red': 'plastic'}


def material_recipe(category):
    """Independent bounded recipe, lengths in metres; no asset dependencies."""
    metallic, roughness, bump, feature, transmission = _RECIPES[category]
    return dict(metallic=metallic, roughness=roughness, bump_metres=bump,
                feature_metres=feature, transmission=transmission)


def _decorate(parts, settings):
    for part in parts:
        name = part['name']
        category = _CATEGORY.get(part['material'], 'plastic')
        if any(token in name for token in ('rail', 'pipe', 'handle', 'stem')):
            category = 'brushed_metal'
        if 'cable' in name:
            category = 'rubber'
        if 'screen_glass' in name:
            category = 'screens'
        part['pbr'] = category
        if 'text' not in part and not part.get('animation'):
            part['bevel'] = min(.018, min(part['size']) * .18)
            part['bevel_segments'] = settings.bevel_segments
    return parts


def enhance_parts(parts, kind, quality, part_factory):
    """Decorate, then append local details via the existing part constructor.

    The first generated part remains the continuity reference. Console additions
    stay behind the keyboard/front approach. Platform additions are flush or below
    the walking plane, and station services stay at the back wall/column feet.
    """
    settings = quality_settings(quality)
    result = deepcopy(parts)
    add = part_factory
    if kind == 'console':
        result.extend([
            add('housing_seam_left', (-.63, -.185, 1.65), (.018, .018, .73), 'metal'),
            add('housing_seam_right', (.63, -.185, 1.65), (.018, .018, .73), 'metal'),
            add('housing_top_lip', (0, -.19, 2.04), (1.3, .045, .025), 'metal'),
            add('cable_trunk', (.70, .43, .64), (.045, .045, 1.05), 'dark', shape_hint='cylinder'),
            add('cable_floor_return', (.70, .25, .08), (.045, .4, .045), 'dark'),
        ])
        for index in range(2 + settings.detail * 2):
            result.append(add('vent_%02d' % index, (.835, .08, .24+index*.065),
                              (.012, .32, .018), 'dark'))
        for index in range(2 + settings.detail):
            result.append(add('button_%02d' % index, (.51+index*.065, -.34, 1.17),
                              (.043, .05, .025), 'yellow' if index == 0 else 'white'))
    if kind in ('station', 'abandoned_station'):
        for y in (-4, 0, 4, 7):
            result.extend([
                add('practical_housing_%s' % y, (0, y, 3.94), (1.8, .22, .12), 'metal'),
                add('practical_diffuser_%s' % y, (0, y, 3.87), (1.65, .18, .025),
                    'white', emission=.8),
            ])
            for x in (-3.6, 3.3):
                result.append(add('column_foot_%s_%s' % (x, y), (x, y, .045),
                                  (.44, .46, .09), 'metal'))
        for index in range(3 * settings.detail):
            x = -5.4 + index * 10.8 / (3 * settings.detail)
            result.append(add('panel_seam_%02d' % index, (x, 7.835, 2.1),
                              (.016, .016, 4.0), 'dark'))
        for index in range(4 * settings.detail):
            y = -5.8 + index * 13.6 / (4 * settings.detail)
            result.append(add('platform_joint_%02d' % index, (-.15, y, .001),
                              (7.2, .018, .002), 'dark'))
            # Flush, low-contrast concrete inserts break up identical slabs.
            if index % 2 == 0:
                result.append(add('platform_patch_%02d' % index, (-2.4, y+.25, .001),
                                  (.7, .36, .002), 'stone', color=(.29, .31, .28, 1)))
        for z in (2.8, 3.05):
            pipe = add('service_pipe_%s' % z, (0, 7.55, z), (.09, .09, 10.8),
                       'metal', shape_hint='cylinder')
            pipe['rotation'][1] = math.pi/2
            result.append(pipe)
            for x in (-4, -2, 0, 2, 4):
                result.append(add('pipe_support_%s_%s' % (x, z), (x, 7.64, z),
                                  (.14, .22, .16), 'metal'))
    return _decorate(result, settings)


class MaterialLibrary:
    """Build-scoped cache; animated materials must never share keyframe channels.

    factory is the existing scene material creator. Color/overrides are part of
    identity, so distinct walls, flush patches and steady screens stay distinct.
    """
    def __init__(self, bpy, quality, factory):
        self.bpy = bpy
        self.settings = quality_settings(quality)
        self.factory = factory
        self.cache = {}
        self.serial = 0

    def get(self, part, color):
        category = part.get('pbr', _CATEGORY.get(part['material'], 'plastic'))
        recipe = material_recipe(category)
        metallic = part.get('metallic', recipe['metallic'])
        emission = part.get('emission', 0)
        key = (category, tuple(color), metallic, emission)
        private = bool(part.get('animation'))
        if not private and key in self.cache:
            return self.cache[key]
        self.serial += 1
        material = self.factory(self.bpy, 'Realism_%s_%03d' % (category, self.serial), color)
        shader = material.node_tree.nodes.get('Principled BSDF')
        shader.inputs['Metallic'].default_value = metallic
        shader.inputs['Roughness'].default_value = recipe['roughness']
        shader.inputs['Transmission Weight'].default_value = recipe['transmission']
        shader.inputs['Emission Color'].default_value = color
        shader.inputs['Emission Strength'].default_value = emission
        if self.settings.material_detail and recipe['bump_metres']:
            self._surface(material.node_tree, shader, recipe)
        if not private:
            self.cache[key] = material
        return material

    def _surface(self, tree, shader, recipe):
        # Geometry.Position is world-space, unlike generated coordinates that
        # stretch across objects. Features therefore keep their metre scale.
        geometry = tree.nodes.new('ShaderNodeNewGeometry')
        noise = tree.nodes.new('ShaderNodeTexNoise')
        noise.inputs['Scale'].default_value = 1 / recipe['feature_metres']
        noise.inputs['Detail'].default_value = 2
        tree.links.new(geometry.outputs['Position'], noise.inputs['Vector'])
        roughness = tree.nodes.new('ShaderNodeMapRange')
        roughness.inputs['From Min'].default_value = 0
        roughness.inputs['From Max'].default_value = 1
        roughness.inputs['To Min'].default_value = max(.2, recipe['roughness']-.06)
        roughness.inputs['To Max'].default_value = min(.95, recipe['roughness']+.06)
        tree.links.new(noise.outputs['Fac'], roughness.inputs['Value'])
        tree.links.new(roughness.outputs['Result'], shader.inputs['Roughness'])
        bump = tree.nodes.new('ShaderNodeBump')
        bump.inputs['Strength'].default_value = .22
        bump.inputs['Distance'].default_value = recipe['bump_metres']
        tree.links.new(noise.outputs['Fac'], bump.inputs['Height'])
        tree.links.new(bump.outputs['Normal'], shader.inputs['Normal'])


def lighting_specs(quality):
    """Soft key/fill and wall-motivated practicals, never an exposure override."""
    settings = quality_settings(quality)
    specs = [
        dict(name='Practical_key', location=(0, 0, 3.84), target=(0, 1, 0), power=1200, size=2),
        dict(name='Console_fill', location=(1, -4, 4), target=(0, 1, 1), power=850, size=5),
        dict(name='Window_rim', location=(-4, 6, 3.8), target=(0, 1, 1), power=750, size=3),
        dict(name='Station_practical', location=(2.8, 6.8, 3.5), target=(0, 3, 1), power=180, size=.6),
        dict(name='Service_practical', location=(-3, 4, 3.5), target=(0, 2, 1), power=120, size=.5),
    ]
    return specs[:settings.light_count]
