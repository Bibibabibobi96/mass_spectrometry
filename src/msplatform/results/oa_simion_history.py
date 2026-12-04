"""Read the original OA SIMION stable/delivery manifests without running native code.

Callers select the original stable file by its bytes/SHA record and provide the
original Formal root explicitly. This historical reader never stages a runtime,
selects package defaults, mutates assets or grants current model qualification.
"""
from __future__ import annotations

import csv
import fnmatch
import json
from pathlib import Path, PureWindowsPath
from typing import Any, Mapping

from msplatform.io.manifest_records import record_path, validate_file_record, verify_record


_EXPECTED_ROLES = dict(iob='simion_iob',con='simion_con',program='simion_program',
                       fly2='simion_fly2',ion='shared_particle_table')


def _exact(value, keys, label):
    if not isinstance(value, dict) or set(value) != set(keys):
        raise ValueError(label + ' fields differ from the stable-entry contract')


def _file(root: Path, record: dict, label: str, *, path_key='path') -> Path:
    _exact(record, (path_key,'bytes','sha256'), label)
    relative = PureWindowsPath(record[path_key])
    if relative.drive or relative.root or '..' in relative.parts:
        raise ValueError(label + ' has an unsafe relative path')
    path = (root / Path(*relative.parts)).resolve()
    if not path.is_relative_to(root):
        raise ValueError(label + ' resolves outside its manifest root')
    verify_record(label, dict(path=str(path),bytes=int(record['bytes']),sha256=record['sha256']))
    return path


def read_historical_simion_delivery(stable_record: Mapping[str, Any], *,
                                    formal_root: Path, entry_id: str | None = None) -> dict:
    """Verify the same recorded GUI roles, complete native inventory and SHA manifest."""
    stable_record = validate_file_record(stable_record, 'historical stable entry')
    stable_path = record_path(stable_record)
    if not stable_path.is_absolute() or not isinstance(formal_root, Path) or not formal_root.is_absolute():
        raise ValueError('historical stable record and Formal root must be explicit absolute paths')
    verify_record('historical stable entry', stable_record)
    formal_root = formal_root.resolve(strict=True)
    stable = json.loads(stable_path.read_text(encoding='utf-8-sig'))
    _exact(stable, ('schema_version','frozen_on','role','artifact_workspace_relative','entries'), 'SIMION stable entry')
    if (stable['schema_version'] != 2 or stable['artifact_workspace_relative'] != 'formal'
            or not isinstance(stable['entries'], list) or len(stable['entries']) != 1):
        raise ValueError('SIMION stable-entry identity differs')
    entry = stable['entries'][0]
    _exact(entry, ('id','manifests','required_assets','gui_requirements'), 'SIMION stable-entry record')
    if entry_id is not None and entry['id'] != entry_id:
        raise ValueError('stable-entry manifest does not contain the selected entry')
    _exact(entry['manifests'], ('formal_asset_manifest','simion_delivery_manifest'), 'SIMION stable-entry manifest bindings')
    gui = entry['gui_requirements']
    _exact(gui, ('expected_instances','trajectory_quality','program_enabled','data_recording_enabled'), 'SIMION stable-entry GUI requirements')
    if (int(gui['expected_instances']) != 4 or int(gui['trajectory_quality']) != 8
            or gui['program_enabled'] is not True or gui['data_recording_enabled'] is not True):
        raise ValueError('SIMION stable-entry GUI requirements differ')
    if entry['required_assets'] != _EXPECTED_ROLES:
        raise ValueError('SIMION required asset roles differ')
    formal_path = _file(formal_root, entry['manifests']['formal_asset_manifest'],
                        'Formal asset manifest binding', path_key='relative_path')
    formal = json.loads(formal_path.read_text(encoding='utf-8-sig'))
    if (formal.get('schema_version') != 1 or formal.get('role') != 'formal_asset_manifest'
            or formal.get('project') != 'single_reflection_oa_tof_mass_analyzer'):
        raise ValueError('Formal asset manifest identity differs')
    delivery_record = entry['manifests']['simion_delivery_manifest']
    delivery_path = _file(formal_root, delivery_record, 'SIMION delivery manifest binding', path_key='relative_path')
    bound_delivery = formal['assets'].get('simion_delivery_manifest')
    if (not isinstance(bound_delivery, dict) or bound_delivery.get('path') != delivery_record['relative_path']
            or int(bound_delivery.get('bytes', -1)) != int(delivery_record['bytes'])
            or str(bound_delivery.get('sha256', '')).upper() != delivery_record['sha256'].upper()):
        raise ValueError('SIMION delivery manifest binding differs from the Formal asset manifest')
    delivery = json.loads(delivery_path.read_text(encoding='utf-8-sig'))
    if (delivery.get('schema_version') != 1 or delivery.get('role') != 'oa_tof_simion_formal_delivery_manifest'
            or delivery.get('project') != formal['project'] or delivery.get('release_id') != formal['release_id']
            or delivery.get('status') != 'success'):
        raise ValueError('SIMION delivery manifest identity differs')
    simion_root = delivery_path.parent
    by_path = {}
    for key, record in delivery['assets'].items():
        _exact(record, ('path','bytes','sha256'), 'SIMION delivery asset ' + key)
        if record['path'].casefold() in by_path:
            raise ValueError('SIMION delivery manifest repeats a path')
        by_path[record['path'].casefold()] = record
    sha_record = formal['assets'].get('simion_sha256_manifest')
    if sha_record is None:
        raise ValueError('Formal asset manifest lacks the SIMION SHA-256 manifest role')
    sha_path = _file(formal_root, sha_record, 'SIMION SHA-256 manifest')
    with sha_path.open(encoding='utf-8-sig',newline='') as stream:
        listed = list(csv.DictReader(stream))
    if len(listed) != len(by_path):
        raise ValueError('SIMION manifest file counts differ')
    listed_paths = set()
    records = {}
    for row in listed:
        _exact(row, ('file','bytes','sha256'), 'SIMION SHA-256 row')
        if row['file'].casefold() in listed_paths:
            raise ValueError('SIMION SHA-256 manifest repeats a path')
        listed_paths.add(row['file'].casefold())
        path = _file(simion_root, row, 'SIMION SHA-256 asset ' + row['file'], path_key='file')
        bound = by_path.get(row['file'].casefold())
        if (bound is None or int(bound['bytes']) != int(row['bytes'])
                or bound['sha256'].upper() != row['sha256'].upper()):
            raise ValueError('SIMION delivery/SHA manifest identity differs')
        records[row['file']] = dict(path=str(path),bytes=int(row['bytes']),sha256=row['sha256'])
    actual = [path for path in simion_root.iterdir() if path.is_file()
              and path.name.casefold() not in (delivery_path.name.casefold(),sha_path.name.casefold())
              and not fnmatch.fnmatch(path.name.lower(),'trj*.tmp')]
    if len(actual) != len(listed):
        raise ValueError('SIMION delivery file count differs')
    required_paths = {}
    for key, role in _EXPECTED_ROLES.items():
        record = formal['assets'].get(role)
        if record is None:
            raise ValueError('Formal asset manifest lacks required role: ' + role)
        path = _file(formal_root, record, 'Formal SIMION ' + key + ' asset')
        relative = path.relative_to(simion_root).as_posix()
        bound = by_path.get(relative.casefold())
        if (bound is None or int(bound['bytes']) != int(record['bytes'])
                or bound['sha256'].upper() != record['sha256'].upper()):
            raise ValueError('Formal/delivery manifest identity differs for SIMION ' + key)
        required_paths[key] = path
    return dict(entry_id=entry['id'],stable=stable,formal_manifest=formal,delivery_manifest=delivery,
                formal_root=formal_root,simion_root=simion_root,required_paths=required_paths,records=records)
