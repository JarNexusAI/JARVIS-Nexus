"""Static source checks: no application imports or runtime side effects."""
import ast, json, pathlib, hashlib
root=pathlib.Path(__file__).resolve().parents[1]
manifest=json.loads((root/'SOURCE_MANIFEST.json').read_text('utf-8'))
for name, expected in manifest['files'].items():
    raw=(root/name).read_bytes()
    assert hashlib.sha256(raw).hexdigest()==expected, name
    if name.endswith('.py'): ast.parse(raw.decode('utf-8-sig'), filename=name)
    elif name.endswith('.json'): json.loads(raw.decode('utf-8-sig'))
print(f"PASS {len(manifest['files'])} exact file hashes, Python/JSON syntax")
