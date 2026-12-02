"""Read-only frozen plan5 regression payload; no historical author/compiler."""
import hashlib
import json
from pathlib import Path

from msplatform.backends.simion.compiler import CompiledSimionGeometry


def load_legacy_geometry():
    """Return verified recorded inputs and compiled geometry, without generating it."""
    path = Path(__file__).resolve().parents[1] / 'fixtures/legacy_plan5_geometry.json'
    fixture = json.loads(path.read_text(encoding='utf-8'))
    if fixture['schema_version'] != 1 or fixture['role'] != 'frozen_legacy_plan5_geometry':
        raise ValueError('unsupported frozen plan5 fixture')
    payload = fixture['payload']
    raw = json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
    if hashlib.sha256(raw).hexdigest() != fixture['payload_sha256']:
        raise ValueError('frozen plan5 fixture payload identity differs')
    document = payload['compiled']
    document['downstream_specs'] = tuple(document['downstream_specs'])
    return payload['assembly'], payload['numerics'], CompiledSimionGeometry(**document)
