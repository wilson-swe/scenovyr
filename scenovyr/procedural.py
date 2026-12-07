"""Run the Scenovyr Signal Bench demo CLI."""
import sys

from production_engine.procedural import main as engine_main
from ._cli import blender_options


def main(argv=None):
    return engine_main(argv, prog='python -m scenovyr.procedural', blender_options=blender_options())


if __name__ == '__main__':
    sys.exit(main())
