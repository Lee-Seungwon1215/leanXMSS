"""Check the repository's measured inputs and the three portable Lighthouse patches."""
import hashlib
import json
from pathlib import Path

base = Path(__file__).resolve().parent
inventory = json.loads((base / 'sources.json').read_text())
files = {}
for name, info in inventory.items():
    if name.startswith('leanVM_'):
        for rel, expected in info['sha256'].items():
            files[base.parent / name / rel] = expected
    else:
        files[base / 'patches' / ('lighthouse-' + name[2:] + '.patch')] = info['patch_sha256']
for path, expected in files.items():
    if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise SystemExit(f'Source differs from the recorded experiment: {path}')
print(f'Verified {len(files)} source files and patches.')
