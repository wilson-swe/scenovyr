"""Run the Scenovyr production CLI."""
import os
import sys

from production_engine.__main__ import main as engine_main
from ._cli import blender_options


def main(argv=None):
    contact_options = dict(
        default=os.environ.get('SCENOVYR_COMMONS_CONTACT') or os.environ.get('BLENDERAI_COMMONS_CONTACT'),
        help='Operator contact; defaults to SCENOVYR_COMMONS_CONTACT, then BLENDERAI_COMMONS_CONTACT; required for network access',
    )
    return engine_main(argv, prog='python -m scenovyr', demo_module='scenovyr.procedural',
                       blender_options=blender_options(), contact_options=contact_options)


if __name__ == '__main__':
    sys.exit(main())
