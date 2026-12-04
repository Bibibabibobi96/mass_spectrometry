"""Read exact historical transport witnesses; no geometry producer or fallback."""
import copy
import hashlib
import json
from pathlib import Path


PAYLOAD_SHA256 = 'ca8861f2f1ab29264b676bad1325357025810e98d08e96de3b5e038280dbc132'


def load_transport_case(name):
    """Decode one recorded case; callers receive independent mutable test inputs."""
    path = Path(__file__).resolve().parents[4] / 'tests/fixtures/single_reflection_historical/legacy_transport.json'
    record = json.loads(path.read_text(encoding='utf-8'))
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
