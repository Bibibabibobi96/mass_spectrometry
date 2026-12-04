"""Exact old software bytes and separate INERT test FileRecords framing.

No old physical author, CSG compiler, seed mutation or solver is executed here.
The original capture stays immutable; only new test metadata paths/records are authored.
"""
from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path
import zlib

CAPTURE_SHA256 = '0DFB9711A0E61494C2EE864AF4FD7D92800CE588E50D4C035B3E3DFB746BC4FF'
CAPTURE = Path(__file__).parents[1] / 'assembly/fixtures/ip_mr_seed_preparation_capture.json'


def load_capture(path=CAPTURE):
    raw = Path(path).read_bytes()
    if hashlib.sha256(raw).hexdigest().upper() != CAPTURE_SHA256:
        raise ValueError('IP–MR captured witness bytes differ')
    witness = json.loads(raw)
    payload = zlib.decompress(base64.b85decode(witness['payload']))
    if hashlib.sha256(payload).hexdigest().upper() != witness['payload_sha256']:
        raise ValueError('IP–MR captured payload differs')
    files = {name: text.encode('utf-8') for name, text in json.loads(payload).items()}
    if set(files) != set(witness['original_file_sha256']):
        raise ValueError('IP–MR captured file membership differs')
    for name, data in files.items():
        if hashlib.sha256(data).hexdigest().upper() != witness['original_file_sha256'][name]:
            raise ValueError('IP–MR captured file bytes differ: ' + name)
    return witness, files


def _test_paths(value, original, current):
    if isinstance(value, dict):
        return {key: _test_paths(item, original, current) for key, item in value.items()}
    if isinstance(value, list):
        return [_test_paths(item, original, current) for item in value]
    return value.replace(original, current) if isinstance(value, str) else value


def _json(path, value):
    path.write_text(json.dumps(value), encoding='utf-8')


def inert_source_documents(root):
    """Frame captured source facts for tests; this is not historical normalization."""
    from msplatform.io.manifest_records import file_record
    witness, files = load_capture()
    root = Path(root)
    for name, data in files.items():
        if name.startswith('output/'):
            continue
        value = (_test_paths(json.loads(data), witness['original_root'], str(root))
                 if name.endswith('.json') else None)
        if value is None:
            (root / name).write_bytes(data)
        else:
            _json(root / name, value)
    request = json.loads((root / 'request.json').read_text())
    references = request['field_assembly_reference']
    for name in ('geometry_authority', 'voltage_authority', 'numerical_plan'):
        references[name] = file_record(root / (name + '.json'))
    references['provider_voltage_projection']['source_native_drive'] = file_record(root / 'frozen_native_drive.lua')
    _json(root / 'request.json', request)
    return tuple(json.loads((root / (name + '.json')).read_text()) for name in ('source','trajectory','request'))


def materialize_inert_preparation_fixture(root, source, trajectory, request):
    """Copy physical witness bytes and publish only fresh INERT path/FileRecords data."""
    from msplatform.io.manifest_records import file_record
    root = Path(root)
    output = root / 'output'
    if output.exists():
        raise FileExistsError(output)
    witness, files = load_capture()
    expected_source = json.loads(files['source.json'])
    expected_request = json.loads(files['request.json'])
    if source != expected_source or any(request[key] != expected_request[key] for key in
            ('policies','target','requirements','composition_plan','current_measured_baseline')):
        raise ValueError('INERT captured fixture cannot authorize a current physical author')
    for name, value in (('source',source),('trajectory',trajectory),('request',request)):
        _json(root / (name + '.json'), value)
    for name, data in files.items():
        if not name.startswith('output/') or name in ('output/assembly_preparation.json','output/field_assembly_plan.json'):
            continue
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    report = _test_paths(json.loads(files['output/assembly_preparation.json']), witness['original_root'], str(root))
    plan = _test_paths(json.loads(files['output/field_assembly_plan.json']), witness['original_root'], str(root))
    report['input_identities'] = [{key: value for key, value in file_record(root/(name+'.json')).items()
                                  if key in {'path','bytes','sha256'}} for name in ('source','trajectory','request')]
    report['fixture_provenance'] = dict(role='inert_captured_preparation_contract_fixture',
        capture_sha256=CAPTURE_SHA256, original_source_sha256=witness['source_sha256'], solver_executed=False)
    _json(output / 'assembly_preparation.json', report)
    _json(output / 'field_assembly_plan.json', plan)
    return report
