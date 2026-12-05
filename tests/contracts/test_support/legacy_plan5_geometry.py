"""Read-only frozen plan5 regression payload; no historical author/compiler."""
import hashlib
import json
from pathlib import Path

from msplatform.adapters.simion.model_types import CompiledSimionGeometry


def load_legacy_geometry_payload():
    """Return canonical frozen JSON values before constructing any model objects."""
    path = Path(__file__).resolve().parents[1] / 'fixtures/legacy_plan5_geometry.json'
    fixture = json.loads(path.read_text(encoding='utf-8'))
    if fixture['schema_version'] != 1 or fixture['role'] != 'frozen_legacy_plan5_geometry':
        raise ValueError('unsupported frozen plan5 fixture')
    payload = fixture['payload']
    raw = json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
    if hashlib.sha256(raw).hexdigest() != fixture['payload_sha256']:
        raise ValueError('frozen plan5 fixture payload identity differs')
    return payload


def load_legacy_geometry():
    """Return verified recorded inputs and compiled geometry, without generating it."""
    payload = load_legacy_geometry_payload()
    document = payload['compiled']
    document['downstream_specs'] = tuple(document['downstream_specs'])
    return payload['assembly'], payload['numerics'], CompiledSimionGeometry(**document)


def load_legacy_oatof_resolved():
    """Decode the exact recorded former composite design for historical comparisons."""
    path = Path(__file__).resolve().parents[1] / 'fixtures/legacy_oatof_resolved.json'
    fixture = json.loads(path.read_text(encoding='utf-8'))
    if fixture['schema_version'] != 1 or fixture['role'] != 'frozen_legacy_oatof_resolved':
        raise ValueError('unsupported frozen OA/TOF resolved fixture')
    resolved = fixture['resolved']
    raw = json.dumps(resolved, ensure_ascii=True, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
    if hashlib.sha256(raw).hexdigest() != fixture['resolved_sha256']:
        raise ValueError('frozen OA/TOF resolved identity differs')
    return resolved
