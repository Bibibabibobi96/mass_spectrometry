"""Read exact private-adapter geometry witnesses for pure field calculations."""
import copy
import hashlib
import json
from pathlib import Path


PAYLOAD_SHA256 = '9f80d562d38c6e91aba6171e416d862ab528ebf077eda118fe59550273d74d37'


def _canonical(value):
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


def _payload():
    """Verify the complete immutable witness before decoding any named input."""
    path = Path(__file__).resolve().parents[4] / 'tests/fixtures/single_reflection_historical/legacy_field_geometry.json'
    record = json.loads(path.read_text(encoding='utf-8'))
    if record['schema_version'] != 3 or record['role'] != 'historical_single_reflection_field_geometry_witness':
        raise ValueError('unsupported field geometry witness')
    payload = _expand_witness(record)
    if record['payload_sha256'] != PAYLOAD_SHA256 or hashlib.sha256(_canonical(payload)).hexdigest() != PAYLOAD_SHA256:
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
