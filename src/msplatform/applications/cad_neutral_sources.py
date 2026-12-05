"""Admit sealed neutral STEP bodies as immutable CAD-only Store assets."""
from __future__ import annotations

from contextlib import contextmanager
import math
from pathlib import Path, PurePosixPath, PureWindowsPath
import shutil
import re
from zipfile import ZipFile

from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.io.file_identity import canonical_json_sha256
from msplatform.io.manifest_records import (
    file_record, guarded_input_records, record_path, require_completed_terminal_publication,
    validate_file_record,
)
from msplatform.io.strict_json import load_json_object, require_exact_keys

_KIND = 'neutral_cad_step'
_DESCRIPTOR = 'neutral_step_members.json'


def _relative(value, suffix: tuple[str, ...]) -> PurePosixPath:
    if not isinstance(value, str) or not value:
        raise ValueError('Explicit relative neutral source name required')
    path = PurePosixPath(value)
    if (path.is_absolute() or PureWindowsPath(value).drive or ':' in value or '\\' in value
            or path.as_posix() != value or any(part in {'.','..'} for part in path.parts)
            or path.suffix.lower() not in suffix):
        raise ValueError('Invalid relative neutral source name')
    return path


def _source_member(root: Path, manifest, name: str, *, output_only: bool):
    target = root.joinpath(*PurePosixPath(name).parts)
    if target.is_symlink() or not target.resolve(strict=True).is_relative_to(root):
        raise ValueError('Neutral source does not belong to its sealed run')
    available = list(manifest['outputs'])
    if not output_only:
        available += list(manifest['inputs'].values())
    found = [row for row in available if isinstance(row, dict)
             and record_path(row, base_dir=root) == target]
    if len(found) != 1:
        raise ValueError('Neutral source is not uniquely recorded in its run manifest')
    record = validate_file_record(found[0], 'neutral run member')
    return dict(record, path=str(target))


def _entries(members):
    result = {}
    for identity, row in members.items():
        if not isinstance(identity, str) or re.fullmatch(r'[a-z][a-z0-9_]{0,95}', identity) is None:
            raise ValueError('Neutral STEP member requires a stable ASCII identity')
        require_exact_keys(row, {'archive_member','world_bounds_mm'}, 'neutral STEP member')
        member = _relative(row['archive_member'], ('.step','.stp')).as_posix()
        bounds = row['world_bounds_mm']
        if (not isinstance(bounds, (list, tuple)) or len(bounds) != 6
                or not all(type(v) in (int,float) and math.isfinite(v) for v in bounds)
                or any(a >= b for a,b in zip(bounds[:3],bounds[3:],strict=True))):
            raise ValueError('Neutral STEP solid requires finite world bounds')
        result[identity] = dict(archive_member=member, world_bounds_mm=list(bounds))
    paths = [row['archive_member'] for row in result.values()]
    if not paths or len(paths) != len(set(paths)):
        raise ValueError('Neutral STEP selection must be complete and contain unique archive members')
    return result


def _verify_physical_body(path: Path, bounds) -> None:
    import cadquery as cq
    from msplatform.adapters.cadquery.geometry import _cad_precision_profile
    shape = cq.importers.importStep(str(path)).val()
    solids = shape.Solids()
    if (not shape.isValid() or len(solids) != 1 or not math.isfinite(solids[0].Volume())
            or solids[0].Volume() <= 0 or len(shape.Faces()) != len(solids[0].Faces())):
        raise ValueError('Neutral STEP source requires exactly one valid solid and no independent faces')
    box = shape.BoundingBox()
    tolerance = _cad_precision_profile()['length_error_bound_mm']
    if any(abs(getattr(box, key)-value) > tolerance for key, value in zip(
            ('xmin','ymin','zmin','xmax','ymax','zmax'), bounds, strict=True)):
        raise ValueError('Neutral STEP source bounds differ from its declared world placement')


def _publish_neutral_step_sources(store, *, source_manifest, archive: str, binding_files,
                                  frame_id: str, members, budget_bytes: int) -> str:
    """One-time historical ingestion, never the public STEP exporter.

    Import only explicit existing terminal manifest outputs. The asset
    records world placement without applying a new transform. A consumer
    must still match its engineering geometry, frame, and selected IDs.
    """
    selected = _entries(members)
    archive = _relative(archive, ('.zip',)).as_posix()
    bindings = [_relative(path, ('.json',)).as_posix() for path in binding_files]
    if not bindings or len(bindings) != len(set(bindings)) or not isinstance(frame_id, str) or not frame_id.strip():
        raise ValueError('Neutral STEP publication requires explicit geometry bindings and frame')
    if type(budget_bytes) is not int or budget_bytes <= 0:
        raise ValueError('Neutral STEP publication requires a positive byte budget')
    manifest_record = validate_file_record(dict(source_manifest), 'neutral source manifest')
    manifest_path = record_path(manifest_record)
    if manifest_path.name != 'run_manifest.json' or manifest_path.is_symlink():
        raise ValueError('Neutral STEP import requires a historical run_manifest')
    root = manifest_path.parent.resolve(strict=True)
    if not manifest_path.is_absolute() or manifest_path.parent != root:
        raise ValueError('Neutral STEP source run must have an explicit canonical location')
    with guarded_input_records([manifest_record]):
        require_completed_terminal_publication(manifest_path)
        manifest = load_json_object(manifest_path)
        if (manifest.get('role') != 'simulation_run_manifest' or type(manifest.get('schema_version')) is not int
                or manifest['schema_version'] not in (1, 2) or manifest.get('status') != 'success'
                or manifest.get('run_id') != root.name):
            raise ValueError('Neutral STEP requires a sealed successful run')
        archive_record = _source_member(root, manifest, archive, output_only=True)
        binding_records = {relative: _source_member(root, manifest, relative, output_only=False) for relative in bindings}
        with guarded_input_records([archive_record, *binding_records.values()]) as verify, store.reserve(budget_bytes):
            if not any(load_json_object(Path(record['path'])).get('frame_id') == frame_id
                       for record in binding_records.values()):
                raise ValueError('Neutral STEP frame is not declared by its sealed geometry evidence')
            work = store.new_work()
            published = False
            try:
                data = {}
                with ZipFile(archive_record['path']) as zipped:
                    entries = zipped.infolist()
                    names = {item.filename for item in entries}
                    if len(names) != len(entries):
                        raise ValueError('Neutral archive contains duplicate members')
                    total = 0
                    folder = work/'bodies'
                    folder.mkdir()
                    for identity, row in selected.items():
                        name = row['archive_member']
                        if name not in names:
                            raise ValueError('Requested neutral STEP member is missing')
                        info = zipped.getinfo(name)
                        if info.is_dir() or info.flag_bits & 1 or info.file_size <= 0 or total + info.file_size > budget_bytes:
                            raise ValueError('Neutral STEP member is unavailable or over its budget')
                        target = folder/(identity+'.step')
                        with zipped.open(info) as stream, target.open('xb') as output:
                            remaining = info.file_size
                            while remaining:
                                payload = stream.read(min(remaining, 1024*1024))
                                if not payload:
                                    raise ValueError('Neutral STEP archive member ended early')
                                output.write(payload)
                                remaining -= len(payload)
                            if stream.read(1):
                                raise ValueError('Neutral STEP archive member exceeds its declared size')
                        total += info.file_size
                        _verify_physical_body(target, row['world_bounds_mm'])
                        data[identity] = dict(row, content=dict(file_record(target,'solver_native_binary'),
                                                               path=target.relative_to(work).as_posix()))
                (work/'bindings').mkdir()
                frozen_bindings = {}
                for index,(name,source) in enumerate(binding_records.items()):
                    total += source['bytes']
                    if total > budget_bytes:
                        raise ValueError('Neutral STEP source closure exceeds its budget')
                    target = work/'bindings'/f'{index:04d}.json'
                    with Path(source['path']).open('rb') as incoming, target.open('xb') as outgoing:
                        shutil.copyfileobj(incoming, outgoing, length=1024*1024)
                    copy = file_record(target, 'required_evidence')
                    if any(copy[key] != source[key] for key in ('bytes','sha256')):
                        raise ValueError('Frozen neutral geometry evidence differs from its source')
                    frozen_bindings[name] = dict(source=source, frozen=dict(copy,path=target.relative_to(work).as_posix()))
                descriptor = dict(schema_version=1, role=_KIND, frame_id=frame_id,
                    placement='as_recorded_world_mm', source_manifest=manifest_record, archive=archive_record,
                    bindings=frozen_bindings, members=data)
                write_json_atomic(work/_DESCRIPTOR, descriptor)
                if total + (work/_DESCRIPTOR).stat().st_size > budget_bytes:
                    raise ValueError('Neutral STEP publication exceeds its reserved size')
                verify()
                key = _KIND + ':' + canonical_json_sha256(descriptor)
                # Sequential replay can reuse the identical authenticated
                # payload. Store still owns publication; no independent index.
                with store.claim_key(key) as prior:
                    if prior is not None:
                        identity, existing = prior
                        if (existing.is_relative_to(store.root/'assets'/_KIND)
                                and load_json_object(existing/_DESCRIPTOR) == descriptor):
                            return identity
                    result = store.put_asset(_KIND, key, work, retention='preserve')
                    published = True
                    return result
            finally:
                if not published and work.is_dir():
                    store.discard_work(work)


@contextmanager
def _claim_neutral_step_sources(store, asset_id: str):
    """Authenticate this specific ready Store asset, never an arbitrary path."""
    if not isinstance(asset_id, str) or re.fullmatch(r'[a-f0-9]{32}', asset_id) is None:
        raise ValueError('Neutral STEP requires a Store asset identity')
    with store.claim_with_records(asset_id) as (path, inventory):
        if not path.is_relative_to(store.root/'assets'/_KIND):
            raise ValueError('Store asset is not a neutral CAD STEP source')
        physical = re.compile(r'bodies/[a-z][a-z0-9_]{0,95}[.]step')
        binding = re.compile(r'bindings/[0-9]{4}[.]json')
        members = sorted(name for name in inventory if physical.fullmatch(name))
        documents = {name for name in inventory if binding.fullmatch(name)}
        if not members or not documents or set(inventory) != {_DESCRIPTOR,*members,*documents}:
            raise ValueError('Neutral STEP asset inventory differs')
        guarded = [dict(row, path=str(path/name), exists=True, retention_role='required_evidence')
                   for name,row in inventory.items()]
        with guarded_input_records(guarded):
            descriptor = load_json_object(path/_DESCRIPTOR)
            require_exact_keys(descriptor, {'schema_version','role','frame_id','placement','source_manifest',
                                            'archive','bindings','members'}, 'neutral STEP asset')
            if (descriptor['role'] != _KIND or type(descriptor['schema_version']) is not int
                    or descriptor['schema_version'] != 1 or descriptor['placement'] != 'as_recorded_world_mm'):
                raise ValueError('Neutral STEP asset contract differs')
            _entries({name: {key: value for key, value in row.items() if key != 'content'}
                      for name, row in descriptor['members'].items()})
            declared_documents = set()
            for row in descriptor['bindings'].values():
                relative = row['frozen']['path']
                if (relative not in documents or relative in declared_documents
                        or any(str(row['frozen'][key]).lower() != str(inventory[relative][key]).lower()
                               or str(row['source'][key]).lower() != str(inventory[relative][key]).lower()
                               for key in ('bytes','sha256'))):
                    raise ValueError('Neutral STEP geometry binding differs from sealed bytes')
                declared_documents.add(relative)
            if declared_documents != documents:
                raise ValueError('Neutral STEP claimed geometry binding set differs')
            result = {}
            for name, row in descriptor['members'].items():
                relative = 'bodies/'+name+'.step'
                record = row['content']
                if (relative not in inventory or record['path'] != relative or
                        any(str(record[key]).lower() != str(inventory[relative][key]).lower()
                            for key in ('bytes','sha256'))):
                    raise ValueError('Neutral STEP asset member differs from sealed bytes')
                result[name] = path/relative
            if sorted(item.relative_to(path).as_posix() for item in result.values()) != members:
                raise ValueError('Neutral STEP claimed member set differs')
            yield descriptor, result
