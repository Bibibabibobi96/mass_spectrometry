"""Read exact private-adapter geometry witnesses for pure field calculations."""
import copy
import hashlib
import json
from pathlib import Path


PAYLOAD_SHA256 = 'c84c261a450af88495e5cc28341bb9399f3ddd11ba87fde437eb5c90087b3016'


def load_field_case(name):
    """Decode named recorded inputs, without compiling or modifying geometry."""
    path = Path(__file__).resolve().parents[1] / 'fixtures/legacy_field_geometry.json'
    record = json.loads(path.read_text(encoding='utf-8'))
    if record['schema_version'] != 1 or record['role'] != 'historical_single_reflection_field_geometry_witness':
        raise ValueError('unsupported field geometry witness')
    payload = record['payload']
    raw = json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
    if record['payload_sha256'] != PAYLOAD_SHA256 or hashlib.sha256(raw).hexdigest() != PAYLOAD_SHA256:
        raise ValueError('field geometry witness identity differs')
    if name not in payload['cases']:
        raise ValueError('unknown field geometry witness: ' + str(name))
    case, objects = payload['cases'][name], payload['objects']
    result = dict(oatof=copy.deepcopy(objects[case['oatof']]),
        providers={key: copy.deepcopy(objects[ref]) for key, ref in case['providers'].items()},
        geometry={key: copy.deepcopy(objects[ref]) for key, ref in case['geometry'].items()},
        numerical_domains=copy.deepcopy(objects[case['numerical_domains']]))
    # The original private adapter emitted parent before its dependent fine domain.
    # JSON object-key sorting is not a license to reverse that recorded sequence.
    order = case['domain_order']
    if len(order) != len(set(order)) or set(order) != set(result['geometry']['numerical_domains']):
        raise ValueError('recorded field domain order differs')
    result['geometry']['numerical_domains'] = {key: result['geometry']['numerical_domains'][key] for key in order}
    result['numerical_domains'] = {key: result['numerical_domains'][key] for key in order}
    return result
