"""Optional existing-generator subprocess, isolated from its original output root."""
from pathlib import Path
import sys

from cinematic_audio.__main__ import read_json, write_json
from .pipeline import execute, executable, run_path

# runpy loads the untouched script with __name__ != __main__. Its functions share
# this globals dictionary; rebinding ROOT redirects contained(), errors and bundles
# to the exclusive run. The original normalizer is imported read-only.
BRIDGE = '''import runpy, sys
from pathlib import Path
script, root = sys.argv[1:3]
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(script).parent))
namespace = runpy.run_path(script, run_name="production_narration_provider")
entry = namespace["main"]
entry.__globals__["ROOT"] = Path(root)
raise SystemExit(entry(["input.txt", "--config", "settings.json", "--output", "audio/narration"]))
'''


def generate(asset_root, text, settings, run, python=sys.executable):
    root = Path(asset_root).resolve()
    script = root / 'scripts/generate_narration.py'
    if not script.is_file() or not script.with_name('spanish_normalizer.py').is_file():
        raise ValueError('narration generator unavailable at asset_root/scripts/generate_narration.py')
    target = run_path(run, new=True)
    interpreter = executable(python)
    source = Path(text).resolve()
    settings_path = Path(settings).resolve()
    original = source.read_text(encoding='utf-8')
    if not original.strip() or len(original.encode('utf-8')) > 65536:
        raise ValueError('narration text must be nonempty and at most 65536 bytes')
    options = read_json(settings_path)
    if any(target.resolve() == p or target.resolve() in p.parents for p in (script, source, settings_path)):
        raise ValueError('run cannot contain inputs')
    target.mkdir()
    with (target / 'input.txt').open('x', encoding='utf-8') as stream:
        stream.write(original)
    write_json(target / 'settings.json', options)
    try:
        execute([interpreter, '-B', '-c', BRIDGE, script, target], target / 'narration.log')
        manifest = read_json(target / 'audio/narration/manifest.json')
        if manifest.get('status') != 'complete' or not (target / 'audio/narration/narration.wav').is_file():
            raise ValueError('generator did not return a complete narration bundle')
        return {'status': 'generated', 'narration': str(target / 'audio/narration/narration.wav'),
                'manifest': str(target / 'audio/narration/manifest.json'),
                'identity_guaranteed': False}
    except (OSError, ValueError) as error:
        write_json(target / 'narration-error.json', {'error': str(error), 'generator': str(script)})
        raise
