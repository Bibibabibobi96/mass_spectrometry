"""Losslessly fold repeated subtrees of the tracked OA field test witness."""
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import subprocess

root = Path(subprocess.check_output(["git", "rev-parse", "--show-toplevel"], text=True).strip())
fixture = root / "tests/fixtures/single_reflection_historical/legacy_field_geometry.json"
loader = root / "tests/assembly/single_reflection/test_support/legacy_fields.py"
marker = "$shared_field_fixture"


def require(path, digest):
    text = path.read_text(encoding="utf-8")
    if hashlib.sha256(text.encode()).hexdigest() != digest:
        raise SystemExit(f"unexpected preimage: {path}")
    return text


def canonical(obj):
    return json.dumps(obj, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def formatted(obj):
    return json.dumps(obj, indent=2, ensure_ascii=True, allow_nan=False) + "\n"


def line_count(obj):
    return formatted(obj).count("\n")


original = require(fixture, "8ce7fa200371ca15a523534ceed7f7a4528365fbd8b7cad9cef0d8a13c614642")
source = require(loader, "f8b99affdac805b0617364a6e67be18c3f1c7c026851f6c2c07b1091e3d7806e")
record = json.loads(original)
payload = record["payload"]
assert record["schema_version"] == 1
assert record["payload_sha256"] == hashlib.sha256(canonical(payload)).hexdigest()

paths_by_hash, definitions = defaultdict(list), {}


def walk(obj, path):
    if not isinstance(obj, (dict, list)):
        return
    if isinstance(obj, dict):
        assert marker not in obj
    raw = canonical(obj)
    if len(raw) >= 100:
        digest = hashlib.sha256(raw).hexdigest()
        paths_by_hash[digest].append(path)
        # Exact insertion order is also required, not just canonical bytes.
        if digest in definitions:
            assert formatted(definitions[digest]) == formatted(obj)
        definitions[digest] = obj
    for key, child in (obj.items() if isinstance(obj, dict) else enumerate(obj)):
        walk(child, (*path, key))


walk(payload, ())
substitutions, pool = {}, {}
for digest, matches in sorted(paths_by_hash.items(),
                              key=lambda row: line_count(definitions[row[0]]) * (len(row[1]) - 1), reverse=True):
    matches = [
        path for path in matches
        if not any(path[:len(used)] == used or used[:len(path)] == path for used in substitutions)
    ]
    if len(matches) < 2 or line_count(definitions[digest]) < 12:
        continue
    pool[digest] = definitions[digest]
    substitutions.update((path, {marker: digest}) for path in matches)


def fold(obj, path=()):
    if path in substitutions:
        return substitutions[path]
    if isinstance(obj, dict):
        return {key: fold(child, (*path, key)) for key, child in obj.items()}
    if isinstance(obj, list):
        return [fold(child, (*path, i)) for i, child in enumerate(obj)]
    return obj


decoder = '''def _canonical(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def _expand_witness(record):
    """Expand only this fixture's local frozen value table; never read other inputs."""
    pool = record['shared_field_fixture']
    if not isinstance(pool, dict) or not pool:
        raise ValueError('invalid field geometry witness table')
    for digest, value in pool.items():
        if hashlib.sha256(_canonical(value)).hexdigest() != digest:
            raise ValueError('shared field geometry witness identity differs')
    used = set()

    def expand(value, *, references=True):
        if isinstance(value, dict):
            if '$shared_field_fixture' in value:
                key = value['$shared_field_fixture']
                if (not references or set(value) != {'$shared_field_fixture'}
                        or not isinstance(key, str) or key not in pool):
                    raise ValueError('invalid field geometry witness reference')
                used.add(key)
                return expand(pool[key], references=False)
            return {key: expand(item, references=references) for key, item in value.items()}
        if isinstance(value, list):
            return [expand(item, references=references) for item in value]
        return value

    result = expand(record['payload'])
    if used != pool.keys():
        raise ValueError('unused field geometry witness table entry')
    return result


'''
source = source.replace("def _payload():", decoder + "def _payload():", 1)
source = source.replace("record['schema_version'] != 1", "record['schema_version'] != 3", 1)
source = source.replace(
    """    payload = record['payload']
    raw = json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
    if record['payload_sha256'] != PAYLOAD_SHA256 or hashlib.sha256(raw).hexdigest() != PAYLOAD_SHA256:""",
    """    payload = _expand_witness(record)
    if record['payload_sha256'] != PAYLOAD_SHA256 or hashlib.sha256(_canonical(payload)).hexdigest() != PAYLOAD_SHA256:""",
    1,
)
namespace = {}
exec(source, namespace)
candidate = dict(record, schema_version=3, payload=fold(payload), shared_field_fixture=pool)
restored = namespace["_expand_witness"](candidate)
assert canonical(restored) == canonical(payload)
assert formatted(restored) == formatted(payload)
assert len(pool) == 65 and len(substitutions) == 219
assert line_count(record) - line_count(candidate) == 9129
fixture.write_bytes(formatted(candidate).encode())
loader.write_bytes(source.encode())
