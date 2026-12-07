"""Option defaults shared by the branded entry points only."""
import os


def blender_options():
    return dict(default=os.environ.get('SCENOVYR_BLENDER') or None,
                help='Blender executable; defaults to SCENOVYR_BLENDER, then BLENDERAI_BLENDER, then blender on PATH')
