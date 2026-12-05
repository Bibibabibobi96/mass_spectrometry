"""Read exact historical transport witnesses; no geometry producer or fallback."""
import copy
import hashlib
import json
from pathlib import Path


RECORD_SHA256 = '0fb1ca54cb955cf9758633a7619ebf052b8a2e3ea7fd38c8baf891e402ff5304'
PAYLOAD_SHA256 = 'ca8861f2f1ab29264b676bad1325357025810e98d08e96de3b5e038280dbc132'



def _expand_subtrees(node, frozen_payload):
    """Expand fixture-local references to complete, non-reference subtrees."""
    if isinstance(node, dict):
        if node.keys() == {'$subtree'}:
            target = frozen_payload
            for part in node['$subtree'].split('/'):
                target = target[int(part) if isinstance(target, list) else part]
            return copy.deepcopy(target)
        return {key: _expand_subtrees(value, frozen_payload) for key, value in node.items()}
    if isinstance(node, list):
        return [_expand_subtrees(value, frozen_payload) for value in node]
    return node


def _decode_frozen_record(record):
    payload = record['payload']
    record = dict(record, payload=_expand_subtrees(payload, payload))
    exact_bytes = (json.dumps(record, indent=2, sort_keys=True, allow_nan=False) + '\n').encode()
    if hashlib.sha256(exact_bytes).hexdigest() != RECORD_SHA256:
        raise ValueError('historical transport witness record identity differs')
    return record


def load_transport_case(name):
    """Decode one recorded case; callers receive independent mutable test inputs."""
    path = Path(__file__).resolve().parents[4] / 'tests/fixtures/single_reflection_historical/legacy_transport.json'
    record = _decode_frozen_record(json.loads(path.read_text(encoding='utf-8')))
    if record['schema_version'] != 1 or record['role'] != 'historical_single_reflection_transport_witness':
        raise ValueError('unsupported historical transport witness')
    payload = record['payload']
    raw = json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
    if record['payload_sha256'] != PAYLOAD_SHA256 or hashlib.sha256(raw).hexdigest() != PAYLOAD_SHA256:
        raise ValueError('historical transport witness identity differs')
    if name not in payload['cases']:
        raise ValueError('unknown historical transport case: ' + str(name))
    case = copy.deepcopy(payload['cases'][name])
    case['oatof'] = copy.deepcopy(payload['oatof'])
    case['geometry'] = dict(copy.deepcopy(payload['common_geometry']), **case['geometry'])
    if 'provider_names' in case:
        case['providers'] = {key: copy.deepcopy(payload['providers'][key]) for key in case.pop('provider_names')}
    return case


def rename_recipe_instances(recipe):
    names = {"multipole": "guide_a", "oatof": "tof_b"}
    for instance in recipe["instances"]:
        instance["instance_id"] = names[instance["instance_id"]]
    recipe["instances"].reverse()
    for endpoint in ("upstream", "downstream"):
        row = recipe["connections"][0][endpoint]
        row["instance_id"] = names[row["instance_id"]]
    return names
