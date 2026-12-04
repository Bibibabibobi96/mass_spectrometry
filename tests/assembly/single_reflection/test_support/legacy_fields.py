"""Read exact private-adapter geometry witnesses for pure field calculations."""
import copy
import hashlib
import json
from pathlib import Path


PAYLOAD_SHA256 = '9f80d562d38c6e91aba6171e416d862ab528ebf077eda118fe59550273d74d37'


def _payload():
    """Verify the complete immutable witness before decoding any named input."""
    path = Path(__file__).resolve().parents[4] / 'tests/fixtures/single_reflection_historical/legacy_field_geometry.json'
    record = json.loads(path.read_text(encoding='utf-8'))
    if record['schema_version'] != 1 or record['role'] != 'historical_single_reflection_field_geometry_witness':
        raise ValueError('unsupported field geometry witness')
    payload = record['payload']
    raw = json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
    if record['payload_sha256'] != PAYLOAD_SHA256 or hashlib.sha256(raw).hexdigest() != PAYLOAD_SHA256:
        raise ValueError('field geometry witness identity differs')
    return payload


def load_field_case(name):
    """Decode named recorded inputs, without compiling or modifying geometry."""
    payload = _payload()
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


def load_audit_plan(name):
    """Read exact historical inputs for actual audit/cache-identity calculations."""
    payload = _payload()
    if name not in payload['audit_plans']:
        raise ValueError('unknown audit-plan witness: ' + str(name))
    return {key: copy.deepcopy(payload['objects'][ref]) for key, ref in payload['audit_plans'][name].items()}
