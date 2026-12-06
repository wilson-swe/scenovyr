"""Opt-in environment budgets. None at scene entrypoints retains legacy output."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Quality:
    name: str
    detail: int
    bevel_segments: int
    material_detail: bool
    light_count: int
    samples: int
    resolution: tuple


_PRESETS = {
    'preview': Quality('preview', 1, 1, False, 3, 16, (360, 640)),
    'balanced': Quality('balanced', 2, 2, True, 4, 32, (360, 640)),
    'cinematic': Quality('cinematic', 3, 3, True, 5, 64, (540, 960)),
}


def quality_settings(name):
    """Return immutable preview/balanced/cinematic budget; reject unknown inputs."""
    if not isinstance(name, str) or name not in _PRESETS:
        raise ValueError('Unknown quality; choose preview, balanced, cinematic')
    return _PRESETS[name]


def configure_render(scene, quality):
    """Apply only resolution and verified Eevee sample budget, never render."""
    settings = quality_settings(quality)
    scene.render.resolution_x, scene.render.resolution_y = settings.resolution
    scene.render.resolution_percentage = 100
    scene.eevee.taa_render_samples = settings.samples
    return dict(quality=settings.name, resolution=list(settings.resolution), samples=settings.samples)
