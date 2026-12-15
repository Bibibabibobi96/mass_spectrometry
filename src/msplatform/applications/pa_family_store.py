"""One ArtifactStore owner for current SIMION PA family publication and recovery."""
from __future__ import annotations
import hashlib
from contextlib import ExitStack, contextmanager
import copy
import json
import os
from pathlib import Path
import shutil
import stat
import tempfile
from typing import Any, Mapping, Sequence
from msplatform.io.file_identity import canonical_json_sha256, file_sha256
from msplatform.io.immutable_inventory import (
    flush_writable_source,
    remove_tree_writable,
    inventory_named_files, copy_verified_file,
    snapshot_immutable_file, stable_inventory_direct_files,
    validate_direct_inventory,
)
from msplatform.adapters.simion.standalone_pa_response_set import (
    ResponseExport, write_standalone_pa_response_set,
)
from msplatform.adapters.simion import pa_identity as _identity
from msplatform.adapters.simion import pa_family_records as _records


def resolve_private_pa_builder(path: Path, store_root: Path, identity: dict, filenames: tuple[str, ...]) -> tuple[str, Path]:
    """Select only the exact parent-declared private path for this stage."""
    path = path.resolve(strict=True)
    store_root = store_root.resolve(strict=True)
    run = path.parent.parent
    try:
        parts = run.relative_to(store_root).parts
    except ValueError as exc:
        raise _identity.PAFamilyCacheError('private PA stage belongs to a different Store') from exc
    if (path.parent.name != 'inputs' or len(parts) != 6 or parts[:2] != ('assets', 'native_stage')
            or parts[4] != 'runs'):
        raise _identity.PAFamilyCacheError('private PA descriptor is outside its stage inputs')
    config_path = run / 'run_config.json'
    config = json.loads(config_path.read_text(encoding='utf-8-sig'))
    document = json.loads(path.read_text(encoding='utf-8-sig'))
    if (config.get('run_id') != run.name or str(path) not in config.get('inputs', {}).values()
            or set(document) != {'schema_version', 'role', 'run_id', 'builders'}
            or document['schema_version'] != 1 or document['role'] != 'private_pa_builders'
            or document['run_id'] != run.name or not isinstance(document['builders'], list)):
        raise _identity.PAFamilyCacheError('private PA descriptor identity differs')
    key = _identity.canonical_pa_family_cache_key(identity)
    matches = [item for item in document['builders'] if isinstance(item, dict) and item.get('cache_key') == key]
    if len(matches) != 1 or set(matches[0]) != {'cache_key', 'asset_id', 'directory', 'filenames'}:
        raise _identity.PAFamilyCacheError('private PA descriptor does not select exactly one builder')
    item = matches[0]
    directory = Path(item['directory']).resolve(strict=True)
    try:
        relative = directory.relative_to(store_root).parts
    except ValueError as exc:
        raise _identity.PAFamilyCacheError('private PA builder belongs to a different Store') from exc
    if (len(relative) != 4 or relative[:2] != ('assets', 'simion_pa_family')
            or not isinstance(item['asset_id'], str) or not item['asset_id']
            or item['filenames'] != list(filenames)):
        raise _identity.PAFamilyCacheError('private PA builder selection differs')
    # A private worker must not open the Store. The parent's exact descriptor
    # and this transaction's original producer binding jointly establish identity.
    transaction = _load_store_transaction(directory / _records.TRANSACTION_NAME,
        cache_key=key, identity=identity, filenames=filenames)
    producer = transaction.get('producer') or {}
    if (transaction['owner'] != item['asset_id']
            or producer.get('run_config_path') != str(config_path)
            or producer.get('run_config_sha256') != file_sha256(config_path)):
        raise _identity.PAFamilyCacheError('private PA builder owner or producer differs')
    return item['asset_id'], directory


def _set_file_read_only(path: Path) -> None:
    """Seal one published cache payload against solver-side family writes."""
    path.chmod(path.stat().st_mode & ~(stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH))

def _set_file_writable(path: Path) -> None:
    """Make one private materialization writable without changing its bytes."""
    path.chmod(path.stat().st_mode | stat.S_IWUSR)

def _seal_generation_files(directory: Path, manifest: Mapping[str, Any]) -> None:
    for record in manifest['files']:
        _set_file_read_only(directory / record['name'])
    _set_file_read_only(directory / _records.MANIFEST_NAME)

def _write_json(path: Path, document: Mapping[str, Any]) -> None:
    path.write_text(json.dumps(document, sort_keys=True, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')

def _copy_payload(source: Path, destination: Path, filenames: Sequence[str]) -> list[dict[str, Any]]:
    names = _records._family_names(filenames)
    if not source.is_dir():
        raise _identity.PAFamilyCacheError(f'source PA family directory is missing: {source}')
    missing = [name for name in names if not (source / name).is_file()]
    if missing:
        raise _identity.PAFamilyCacheError('source PA family is incomplete: ' + ', '.join(missing))
    destination.mkdir(parents=True, exist_ok=False)
    for name in names:
        copy_verified_file(source / name, destination / name)
        shutil.copystat(source / name, destination / name)
    return stable_inventory_direct_files(destination, passes=2)

def _inventory_transaction_payload(payload: Path, filenames: Sequence[str]) -> list[dict[str, Any]]:
    try:
        names = _records._family_names(filenames)
        for name in names:
            flush_writable_source(payload / name)
        return inventory_named_files(payload, names, unbuffered_large_files=True)
    except (OSError, ValueError) as exc:
        raise _identity.PAFamilyCacheError(f'PA transaction payload inventory is not stable: {payload}') from exc

def _write_transaction(path: Path, document: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f'.{path.name}.tmp')
    try:
        _write_json(temporary, document)
        flush_writable_source(temporary)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)

def _advance_member_recovery(document: dict[str, Any], transaction_path: Path, payload: Path, request: Mapping[str, Any] | None) -> None:
    """Journal invalidation before deleting only explicitly bound incomplete members."""
    journal = document.get('member_recovery')
    if request is None and (journal is None or journal['complete']):
        return
    if document['status'] != 'building' or document['verification'] is not None or document['generation_sha256'] is not None:
        raise _identity.PAFamilyCacheError('PA member recovery requires building without verification or publication')
    if journal is not None and request == journal['request'] and journal['complete']:
        return
    if 'retained_inventory_recovery' in document:
        raise _identity.PAFamilyCacheError('PA member recovery cannot replace completed retained inventory evidence')
    if journal is not None and (not journal['complete']):
        if request is not None and request != journal['request']:
            raise _identity.PAFamilyCacheError('PA member recovery differs from pending request')
        request = journal['request']
        removed = _records._validate_member_recovery_request(request, document, journal['files'])
    else:
        removed = _records._validate_member_recovery_request(request, document, document['files'])
        _records._validate_prepared_payload_metadata(payload, document['files'])
        receipt_path = payload / request['receipt']['name']
        if file_sha256(receipt_path).upper() != request['receipt']['sha256'].upper():
            raise _identity.PAFamilyCacheError('PA member recovery receipt bytes differ')
        try:
            receipt = json.loads(receipt_path.read_text(encoding='utf-8-sig'))
            for member in request['members']:
                referenced = receipt
                for part in member['receipt_record_path']:
                    referenced = referenced[part]
                if validate_direct_inventory([referenced]) != validate_direct_inventory([member['expected']]):
                    raise _identity.PAFamilyCacheError('PA member recovery receipt reference differs')
        except (OSError, KeyError, IndexError, TypeError, ValueError) as exc:
            raise _identity.PAFamilyCacheError('PA member recovery receipt reference is invalid') from exc
        journal = {'request': dict(request), 'files': document['files'], 'complete': False}
        document.update(member_recovery=journal, files=[], inventory_sha256=None, last_error=None)
        _write_transaction(transaction_path, document)
    if not payload.is_dir() or payload.is_symlink():
        raise _identity.PAFamilyCacheError('PA member recovery payload is missing or indirect')
    for record in removed:
        path = payload / record['name']
        if path.is_symlink() or (path.exists() and (not path.is_file() or path.stat().st_size != record['bytes'])):
            raise _identity.PAFamilyCacheError('PA member recovery target metadata differs')
    for record in removed:
        path = payload / record['name']
        if path.exists():
            _set_file_writable(path)
            path.unlink()
    journal['complete'] = True
    _write_transaction(transaction_path, document)

def _advance_retained_inventory_recovery(document: dict[str, Any], transaction_path: Path, payload: Path, request: Mapping[str, Any] | None) -> None:
    """Correct only proven transient inventory reads, without touching payload bytes."""
    if request is None:
        return
    if document['status'] != 'building' or document['verification'] is not None or document['generation_sha256'] is not None:
        raise _identity.PAFamilyCacheError('PA retained inventory recovery requires building without verification or publication')
    journal = document.get('retained_inventory_recovery')
    if journal is not None:
        if request != journal['request']:
            raise _identity.PAFamilyCacheError('PA retained inventory recovery differs from completed request')
        return
    replacements = _records._validate_retained_inventory_request(request, document, document['files'])
    _records._validate_prepared_payload_metadata(payload, document['files'])
    scratch = transaction_path.parent / 'recovery-scratch'
    scratch.mkdir(exist_ok=True)
    try:
        for name, expected in replacements.items():
            with tempfile.TemporaryDirectory(prefix='retained-inventory-', dir=scratch) as temporary:
                observed = snapshot_immutable_file(payload / name, Path(temporary) / name, expected)
                if observed != expected:
                    raise _identity.PAFamilyCacheError('PA retained inventory snapshot differs from original identity')
    except (OSError, ValueError) as exc:
        raise _identity.PAFamilyCacheError('PA retained inventory recovery snapshot verification failed') from exc
    finally:
        if scratch.is_dir() and (not any(scratch.iterdir())):
            scratch.rmdir()
    prior_files = document['files']
    records = [replacements.get(item['name'], item) for item in prior_files]
    document.update(files=records, inventory_sha256=canonical_json_sha256(records), last_error=None, retained_inventory_recovery={'request': dict(request), 'prior_files': prior_files, 'verified_records': list(replacements.values())})
    _write_transaction(transaction_path, document)

def _inventory_with_response_receipt(payload: Path, build_scratch: Path, names: Sequence[str], spec: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Seal data once and derive the small receipt from that same byte inventory."""
    if not Path(spec['exporter_path']).is_file():
        raise _identity.PAFamilyCacheError('PA response receipt exporter is missing')
    data_names = [name for name in names if name != spec['receipt_name']]
    records = _inventory_transaction_payload(payload, data_names)
    source_root = build_scratch if spec.get('source_location', 'payload') == 'build_scratch' else payload
    sources = _inventory_transaction_payload(source_root, [item['source_name'] for item in spec['exports']]) if source_root == build_scratch else []
    for record in sources:
        _set_file_read_only(source_root / record['name'])
    for record in records:
        _set_file_read_only(payload / record['name'])
    destination = payload / spec['receipt_name']
    if destination.exists():
        _set_file_writable(destination)
        destination.unlink()
    write_standalone_pa_response_set(payload, spec['exporter_path'], [ResponseExport(**item) for item in spec['exports']], destination, source_directory=source_root, _owner_inventory=[*records, *sources])
    flush_writable_source(destination)
    return validate_direct_inventory([*records, *inventory_named_files(payload, [destination.name])])

def _store_asset_generation(directory: Path) -> Path:
    nested = directory / 'generation'
    return nested if nested.is_dir() else directory

def probe_store_pa_family_cache(store, identity: Mapping[str, Any], filenames: Sequence[str]) -> _records.CacheProbe:
    """Probe only ready Store assets; only an absent key is a cache miss."""
    key = _identity.canonical_pa_family_cache_key(identity)
    with store.claim_key(_records.pa_family_store_key(identity, filenames), strict=True) as selected:
        if selected is None:
            return _records.CacheProbe(_records.CacheDisposition.MISS, key, detail='no intact Store asset')
        _asset_id, asset_directory = selected
        directory = _store_asset_generation(asset_directory)
        try:
            _records.validate_store_pa_family_cache(directory, identity=identity, expected_filenames=filenames)
        except (OSError, ValueError, _identity.PAFamilyCacheError) as exc:
            return _records.CacheProbe(_records.CacheDisposition.CORRUPT, key, directory, str(exc))
        return _records.CacheProbe(_records.CacheDisposition.HIT, key, directory)

def require_no_pending_pa_family_builder(store, identity, filenames):
    """Refuse an exact unfinished scientific slot before expensive endpoint preparation."""
    with store._db() as db:
        pending = db.execute("SELECT 1 FROM assets WHERE key=? AND state='publishing' LIMIT 1",
                             (_records.pa_family_store_key(identity, filenames),)).fetchone()
    if pending is not None:
        raise _identity.PAFamilyCacheError('Exact PA family builder is unfinished; stopped recovery is separate')

def publish_store_pa_family_cache(store, identity: Mapping[str, Any], source_directory: str | Path, filenames: Sequence[str], verification_evidence: str | Path, *, pin_reason: str | None=None) -> _records.StoreCachePublication:
    """Publish one complete verified family through the Store's atomic asset owner."""
    source = Path(source_directory)
    evidence_path = Path(verification_evidence)
    try:
        evidence = json.loads(evidence_path.read_text(encoding='utf-8-sig'))
        output = Path(evidence['verification_output_path']).resolve(strict=True)
    except (OSError, KeyError, TypeError, json.JSONDecodeError) as exc:
        raise _identity.PAFamilyCacheError('Store PA cache native reopen evidence is unreadable') from exc
    existing = probe_store_pa_family_cache(store, identity, filenames)
    if existing.disposition is _records.CacheDisposition.HIT:
        manifest = _records.validate_store_pa_family_cache(existing.generation_directory, identity=identity, expected_filenames=filenames)
        with store.claim_key(manifest['store_key'], strict=True) as selected:
            if selected is None or _store_asset_generation(selected[1]) != existing.generation_directory:
                raise _identity.PAFamilyCacheError('Store PA cache changed during publication reuse')
            asset_id = selected[0]
        return _records.StoreCachePublication(_records.CacheDisposition.HIT, existing.cache_key, manifest['store_key'], manifest['generation_sha256'], existing.generation_directory, asset_id, manifest)
    if existing.disposition is _records.CacheDisposition.CORRUPT:
        raise _identity.PAFamilyCacheError(f'refusing to replace corrupt Store PA asset: {existing.detail}')
    work = store.new_work()
    publication_started = False
    try:
        payload = work / 'payload'
        records = _copy_payload(source, payload, filenames)
        for item in payload.iterdir():
            os.replace(item, work / item.name)
        payload.rmdir()
        evidence_record = copy_verified_file(evidence_path, work / _records.STORE_VERIFICATION_NAME)
        log_record = copy_verified_file(output, work / _records.STORE_VERIFICATION_LOG_NAME)
        manifest = _records._store_document(identity, filenames, records, evidence, evidence_record, log_record)
        _write_json(work / _records.MANIFEST_NAME, manifest)
        publication_started = True
        with store.put_asset_claimed('simion_pa_family', manifest['store_key'], work, retention='cache') as (asset_id, directory):
            _records.validate_store_pa_family_cache(directory, identity=identity, expected_filenames=filenames)
            if pin_reason is not None:
                if not isinstance(pin_reason, str) or not pin_reason.strip():
                    raise _identity.PAFamilyCacheError('Store PA cache pin reason must be nonempty')
                store.pin(asset_id)
        return _records.StoreCachePublication(_records.CacheDisposition.PUBLISHED, manifest['cache_key'], manifest['store_key'], manifest['generation_sha256'], directory, asset_id, manifest)
    except BaseException:
        if work.exists() and (not publication_started):
            store.discard_work(work)
        raise

def materialize_store_pa_family_cache(store, identity: Mapping[str, Any], filenames: Sequence[str], destination: str | Path) -> _records.MaterializedFamily:
    """Copy the selected exact members while a Store claim prevents collection."""
    with store.claim_key(_records.pa_family_store_key(identity, filenames), strict=True) as selected:
        if selected is None:
            raise _identity.PAFamilyCacheError('Store PA family is missing or modified')
        _asset_id, asset_directory = selected
        source = _store_asset_generation(asset_directory)
        _records.validate_store_pa_family_cache(source, identity=identity, expected_filenames=filenames)
        target = Path(destination)
        if target.exists():
            raise _identity.PAFamilyCacheError('Store PA materialization destination already exists')
        records = _copy_payload(source, target, filenames)
        return _records.MaterializedFamily(target, tuple(records), source)

def validate_ready_pa_publication(store, held: ExitStack, before: Mapping[str, Any],
                                  after: Mapping[str, Any], component: Mapping[str, Any]) -> None:
    """Claim and verify one receipt's exact ready Store generation and named members."""
    from msplatform.io.manifest_records import verify_record
    from msplatform.adapters.simion.standalone_pa_response_set import validate_standalone_pa_response_set

    asset = after.get('asset')
    if not isinstance(asset, dict) or not isinstance(asset.get('generation_directory'), str):
        raise _identity.PAFamilyCacheError('PA publication lacks its generation directory')
    generation = Path(asset['generation_directory']).resolve(strict=True)
    try:
        parts = generation.relative_to(store.root).parts
    except ValueError as exc:
        raise _identity.PAFamilyCacheError('PA generation belongs to a different Store') from exc
    if len(parts) != 5 or parts[:2] != ('assets', 'simion_pa_family') or parts[4] != 'generation':
        raise _identity.PAFamilyCacheError('PA generation has no exact Store asset path')
    asset_id = store.asset_id_at_path(Path(*parts[:4]))
    if asset_id is None:
        raise _identity.PAFamilyCacheError('PA generation has no registered Store owner')
    directory, sealed = held.enter_context(store.claim_with_records(asset_id))
    if (directory != store.root.joinpath(*parts[:4])
            or (directory / 'generation').resolve() != generation):
        raise _identity.PAFamilyCacheError('PA generation claim differs')
    record = sealed.get('generation/' + _records.MANIFEST_NAME)
    if not isinstance(record, dict):
        raise _identity.PAFamilyCacheError('PA generation manifest is not sealed')
    verify_record('Store PA generation manifest', dict(record, path=str(generation / _records.MANIFEST_NAME)))
    manifest = _records.validate_store_pa_family_cache(generation, identity=component['identity'],
        expected_filenames=component['expected_files'], verify_payload=False)
    if (manifest['cache_key'] != component['cache_key'] or asset.get('cache_key') != manifest['cache_key']
            or asset.get('generation_sha256') != manifest['generation_sha256']
            or before.get('asset', {}).get('generation_sha256') != manifest['generation_sha256']):
        raise _identity.PAFamilyCacheError('PA publication generation identity differs')
    stem, ids = component.get('stem'), component.get('response_ids')
    if (not isinstance(stem, str) or not stem or not isinstance(ids, list) or not ids
            or before.get('role') != component.get('role') or after.get('role') != component.get('role')
            or asset.get('response_ids') != ids):
        raise _identity.PAFamilyCacheError('PA publication component role or response ids differ')
    responses = validate_standalone_pa_response_set(generation, manifest, stem + '.standalone_responses.json',
        expected_response_ids=ids, verify_payload=False)
    expected_responses = [dict(response_id=item.response_id, name=item.name, bytes=item.bytes, sha256=item.sha256)
                          for item in responses]
    supplied = asset.get('source_responses')
    if not isinstance(supplied, list) or len(supplied) != len(expected_responses):
        raise _identity.PAFamilyCacheError('PA publication standalone response set differs')
    for actual, expected in zip(supplied, expected_responses, strict=True):
        if (not isinstance(actual, dict) or set(actual) != set(expected)
                or any(actual[field] != expected[field] for field in ('response_id', 'name', 'bytes'))
                or str(actual['sha256']).upper() != expected['sha256'].upper()):
            raise _identity.PAFamilyCacheError('PA publication standalone response identity differs')
    raw = asset.get('source_raw')
    if not isinstance(raw, dict) or raw.get('name') != stem + '.pa#':
        raise _identity.PAFamilyCacheError('PA publication raw member role differs')
    for member in [asset.get('source_raw'), *asset.get('source_responses', [])]:
        if not isinstance(member, dict) or not isinstance(member.get('name'), str):
            raise _identity.PAFamilyCacheError('PA publication source member is incomplete')
        known = sealed.get('generation/' + member['name'])
        if (not isinstance(known, dict) or known.get('bytes') != member.get('bytes')
                or str(known.get('sha256', '')).upper() != str(member.get('sha256', '')).upper()):
            raise _identity.PAFamilyCacheError('PA publication member differs from Store records')
        from msplatform.io.file_identity import guarded_file_identity
        held.enter_context(guarded_file_identity(generation / member['name'],
            expected_bytes=member['bytes'], expected_sha256=member['sha256']))

@contextmanager
def _store_builder_slot(store, identity: Mapping[str, Any], filenames: Sequence[str]):
    from msplatform.execution.file_lock import process_file_lock
    store_key = _records.pa_family_store_key(identity, filenames)
    key_lock = store.root / 'control' / ('pa-family-builder-' + hashlib.sha256(store_key.encode()).hexdigest() + '.lock')
    with process_file_lock(key_lock, timeout_seconds=30):
        with store._db() as db:
            rows = db.execute("SELECT id,path,work FROM assets WHERE key=? AND state='publishing'", (store_key,)).fetchall()
        if len(rows) > 1:
            raise _identity.PAFamilyCacheError('multiple Store PA builders claim one scientific slot')
        if rows:
            asset_id, relative, work = rows[0]
            if not work.startswith('inplace:'):
                raise _identity.PAFamilyCacheError('Store PA builder is not an in-place asset')
            token = work[len('inplace:'):]
            with store._control_lock(token):
                yield (asset_id, store.root / relative)
            return
        with store.inplace_asset('simion_pa_family', store_key, retention='cache') as (asset_id, directory, _claim, _seal):
            (directory / 'payload').mkdir()
            (directory / 'build-scratch').mkdir()
            document = {'schema_version': 1, 'role': _records.TRANSACTION_ROLE, 'store_key': store_key, 'cache_key': _identity.canonical_pa_family_cache_key(identity), 'identity': _identity._canonical_identity(identity), 'filenames': list(_records._family_names(filenames)), 'status': 'building', 'owner': asset_id, 'files': [], 'inventory_sha256': None, 'verification': None, 'generation_sha256': None, 'published_pin_reason': None, 'retirement': None, 'last_error': None}
            _write_transaction(directory / _records.TRANSACTION_NAME, document)
            yield (asset_id, directory)

def _store_transaction_progress(asset_id: str, directory: Path, document: Mapping[str, Any], action: str, missing=()) -> _records.TransactionAdvance:
    generation = document.get('generation_sha256')
    correction = document.get('publication_metadata_correction', {})
    receipt = Path(correction['receipt']) if correction.get('store_schema') == 1 and correction.get('complete') else None
    return _records.TransactionAdvance(cache_key=str(document['cache_key']), status=str(document['status']), action_required=action, transaction_directory=directory, build_directory=directory / 'payload', scratch_directory=directory / 'build-scratch', inventory_sha256=document.get('inventory_sha256'), generation_sha256=generation, generation_directory=directory / 'generation' if generation is not None else None, missing_files=tuple(missing), publication_metadata_correction_receipt=receipt)

def _preserve_unsealed_builder(directory: Path, manifest: Mapping[str, Any], transaction: Mapping[str, Any],
                               previous: Mapping[str, Any]) -> Path:
    """Move only unreferenced unfinished directories, without copying their bytes."""
    if transaction.get('status') != 'building' or transaction.get('files'):
        raise _identity.PAFamilyCacheError('only unsealed PA builder files may be preserved for rebuild')
    roots = [directory / 'payload', directory / 'build-scratch']
    def paths(value):
        if isinstance(value, dict):
            for item in value.values():
                yield from paths(item)
        elif isinstance(value, list):
            for item in value:
                yield from paths(item)
        elif isinstance(value, str) and Path(value).is_absolute():
            yield Path(value).resolve()
    for path in (*paths(manifest), *paths(transaction)):
        if any(path.is_relative_to(root.resolve()) for root in roots):
            raise _identity.PAFamilyCacheError('stopped manifest binds an unsealed PA member; refusing to move it')
    run_id = manifest.get('run_id')
    if not isinstance(run_id, str) or not run_id or Path(run_id).name != run_id or run_id in {'.', '..'}:
        raise _identity.PAFamilyCacheError('stopped PA run identity differs')
    base = directory / 'prior-unsealed'
    target = base / run_id
    if base.exists() and (base.is_symlink() or base.resolve() != base):
        raise _identity.PAFamilyCacheError('PA prior directory is not a direct owned path')
    target.mkdir(parents=True, exist_ok=True)
    if target.is_symlink() or target.resolve() != target:
        raise _identity.PAFamilyCacheError('PA prior run directory is not a direct owned path')
    entries = []
    for source in roots:
        destination = target / source.name
        if source.exists() and destination.exists():
            raise _identity.PAFamilyCacheError('PA prior preservation already has a conflicting directory')
        if source.exists():
            root_info = source.lstat()
            if source.is_symlink() or getattr(root_info, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0):
                raise _identity.PAFamilyCacheError('PA unfinished directory cannot be a link')
            for item in source.rglob('*'):
                info = item.lstat()
                if item.is_symlink() or getattr(info, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0):
                    raise _identity.PAFamilyCacheError('PA unfinished files cannot contain links')
                if item.is_file():
                    if info.st_nlink != 1:
                        raise _identity.PAFamilyCacheError('PA unfinished files cannot be hard-linked')
                    entries.append(dict(path=(Path(source.name) / item.relative_to(source)).as_posix(),
                                        bytes=info.st_size, device=info.st_dev, inode=info.st_ino))
            os.replace(source, destination)
        source.mkdir(exist_ok=True)
    for entry in entries:
        info = (target / entry['path']).stat()
        if (info.st_size, info.st_dev, info.st_ino) != (entry['bytes'], entry['device'], entry['inode']):
            raise _identity.PAFamilyCacheError('PA unfinished file identity changed during preservation')
    journal = target / 'preservation.json'
    if journal.exists():
        raise _identity.PAFamilyCacheError('PA prior preservation journal already exists')
    _write_json(journal, dict(schema_version=1, role='pa_unsealed_preservation', source_run_id=run_id,
                              source_manifest=previous['manifest'], source_snapshot=previous['snapshot'], files=entries))
    return journal

@contextmanager
def _guard_unsealed_source_records(directory: Path, manifest: Mapping[str, Any], manifest_path: Path):
    """Hold bound JSON evidence and reject any original reference into moved paths."""
    from msplatform.io.file_identity import guarded_file_identity

    roots = ((directory / 'payload').resolve(), (directory / 'build-scratch').resolve())
    def paths(value):
        if isinstance(value, dict):
            for item in value.values():
                yield from paths(item)
        elif isinstance(value, list):
            for item in value:
                yield from paths(item)
        elif isinstance(value, str) and Path(value).is_absolute():
            yield Path(value).resolve()
    records = [*manifest.get('inputs', {}).values(), *manifest.get('outputs', [])]
    if isinstance(manifest.get('run_config'), dict):
        records.append(manifest['run_config'])
    seen = set()
    with ExitStack() as held:
        for record in records:
            if not isinstance(record, dict) or not isinstance(record.get('path'), str):
                continue
            path = Path(record['path'])
            path = path.resolve() if path.is_absolute() else (manifest_path.parent / path).resolve()
            if path.suffix.lower() != '.json' or path in seen:
                continue
            seen.add(path)
            held.enter_context(guarded_file_identity(path, expected_bytes=record['bytes'],
                                                     expected_sha256=record['sha256']))
            value = json.loads(path.read_text(encoding='utf-8-sig'))
            if any(path.is_relative_to(root) for path in paths(value) for root in roots):
                raise _identity.PAFamilyCacheError('stopped receipt binds an unsealed PA member; refusing to move it')
        yield

@contextmanager
def hold_store_pa_family_builder(store, identity: Mapping[str, Any], filenames: Sequence[str], *,
                                 producer_run_config: Path, stage_asset_id: str, stage_claim_id: str,
                                 previous=None):
    """Hold one parent-owned private builder before launching its native operation.

    Existing builders require the caller's stopped-source authentication while
    the per-key lock is held. This context does not authorize or launch workers.
    """
    from msplatform.execution.file_lock import process_file_lock

    names = _records._family_names(filenames)
    store_key = _records.pa_family_store_key(identity, names)
    config = Path(producer_run_config).resolve(strict=True)
    with store._db() as db:
        stage = db.execute("""SELECT a.path FROM assets a JOIN claims c ON c.asset_id=a.id
            WHERE a.id=? AND c.id=? AND a.state='publishing' AND a.work=?""",
            (stage_asset_id, stage_claim_id, 'inplace:' + stage_claim_id)).fetchone()
    if (stage is None or not stage[0].startswith('assets/native_stage/')
            or stage_claim_id not in store._active_control_ids
            or not config.is_relative_to(store.root / stage[0] / 'runs')
            or config.name != 'run_config.json'):
        raise _identity.PAFamilyCacheError('PA builder requires this Store stage writer')
    relative_config = config.relative_to(store.root / stage[0] / 'runs')
    if (len(relative_config.parts) != 2
            or json.loads(config.read_text(encoding='utf-8-sig')).get('run_id') != relative_config.parts[0]):
        raise _identity.PAFamilyCacheError('PA builder run configuration identity differs')
    producer = {'run_config_path': str(config), 'run_config_sha256': file_sha256(config)}
    lock = store.root / 'control' / ('pa-family-builder-' + hashlib.sha256(store_key.encode()).hexdigest() + '.lock')
    with ExitStack() as held:
        with process_file_lock(lock, timeout_seconds=0):
            with store._db() as db:
                rows = db.execute("SELECT id,state FROM assets WHERE key=? AND state IN ('publishing','ready')",
                                  (store_key,)).fetchall()
            if any(state == 'ready' for _, state in rows):
                raise _identity.PAFamilyCacheError('ready PA family must use normal Store reuse')
            if len(rows) > 1:
                raise _identity.PAFamilyCacheError('multiple Store PA builders claim one scientific slot')
            if rows:
                asset_id = rows[0][0]
                if not isinstance(previous, dict) or set(previous) != {'manifest', 'snapshot', 'transaction_path'}:
                    raise _identity.PAFamilyCacheError('unfinished PA builder requires stopped producer proof')
                from msplatform.execution.pa_producer_handoffs import guard_pa_stopped_source
                with guard_pa_stopped_source(store, previous['manifest'], previous['snapshot'],
                        transaction_path=Path(previous['transaction_path']),
                        expected_cache_key=_identity.canonical_pa_family_cache_key(identity),
                        select_transaction=lambda path: select_store_pa_producer_transaction(store, path)) as (manifest, source):
                    if source['owner'] != asset_id or source['identity'] != _identity._canonical_identity(identity):
                        raise _identity.PAFamilyCacheError('stopped PA source identity differs from selected builder')
                    claim, directory, seal = held.enter_context(store.adopt_inplace_asset(asset_id, expected_key=store_key))
                    with _guard_unsealed_source_records(directory, manifest, Path(previous['manifest']['path'])):
                        _preserve_unsealed_builder(directory, manifest, source, previous)
            else:
                asset_id, directory, claim, seal = held.enter_context(
                    store.inplace_asset('simion_pa_family', store_key, retention='cache'))
                (directory / 'payload').mkdir()
                (directory / 'build-scratch').mkdir()
                document = {'schema_version': 1, 'role': _records.TRANSACTION_ROLE, 'store_key': store_key,
                    'cache_key': _identity.canonical_pa_family_cache_key(identity),
                    'identity': _identity._canonical_identity(identity), 'filenames': list(names),
                    'status': 'building', 'owner': asset_id, 'producer': producer, 'files': [],
                    'inventory_sha256': None, 'verification': None, 'generation_sha256': None,
                    'published_pin_reason': None, 'retirement': None, 'last_error': None}
                _write_transaction(directory / _records.TRANSACTION_NAME, document)
        yield asset_id, directory, claim, seal

def bind_new_pa_builder_config(store, *, asset_id: str, claim_id: str, directory: Path,
                               producer_run_config: Path, identity: Mapping[str, Any],
                               filenames: Sequence[str]) -> None:
    """Bind the final run config while the new builder is held and no worker has started."""
    if claim_id not in store._active_control_ids:
        raise _identity.PAFamilyCacheError('PA builder claim is not held')
    with store._db() as db:
        row = db.execute("""SELECT a.path FROM assets a JOIN claims c ON c.asset_id=a.id
            WHERE a.id=? AND c.id=? AND a.state='publishing' AND a.work=?""",
            (asset_id, claim_id, 'inplace:' + claim_id)).fetchone()
        active = db.execute("""SELECT 1 FROM native_binding_controls c JOIN native_bindings b
            ON b.id=c.binding_id WHERE c.control_id=? AND b.state='active'""", (claim_id,)).fetchone()
    directory = Path(directory).resolve(strict=True)
    if row is None or directory != store.root / row[0] or active:
        raise _identity.PAFamilyCacheError('PA builder is not quiescent under its exact claim')
    names = _records._family_names(filenames)
    path = directory / _records.TRANSACTION_NAME
    document = _load_store_transaction(path, cache_key=_identity.canonical_pa_family_cache_key(identity),
                                       identity=identity, filenames=names)
    config = Path(producer_run_config).resolve(strict=True)
    if document.get('producer', {}).get('run_config_path') != str(config) or document['status'] != 'building':
        raise _identity.PAFamilyCacheError('PA builder producer differs; stopped handoff is required')
    document['producer']['run_config_sha256'] = file_sha256(config)
    _write_transaction(path, document)

def bind_handoff_pa_builder_config(store, *, asset_id: str, claim_id: str, directory: Path,
                                   producer_run_config: Path, identity: Mapping[str, Any],
                                   filenames: Sequence[str], previous: Mapping[str, Any],
                                   frozen_records: Sequence[Mapping[str, Any]], stage_asset_id: str,
                                   stage_claim_id: str) -> None:
    """Rebind an authenticated unfinished builder after freezing its old evidence."""
    from msplatform.execution.pa_producer_handoffs import guard_pa_stopped_source
    from msplatform.io.manifest_records import verify_record

    if claim_id not in store._active_control_ids:
        raise _identity.PAFamilyCacheError('PA builder claim is not held')
    config = Path(producer_run_config).resolve(strict=True)
    with store._db() as db:
        stage = db.execute("""SELECT a.path FROM assets a JOIN claims c ON c.asset_id=a.id
            WHERE a.id=? AND c.id=? AND a.state='publishing' AND a.work=?""",
            (stage_asset_id, stage_claim_id, 'inplace:' + stage_claim_id)).fetchone()
    if (stage is None or not stage[0].startswith('assets/native_stage/')
            or stage_claim_id not in store._active_control_ids
            or not config.is_relative_to(store.root / stage[0] / 'runs')):
        raise _identity.PAFamilyCacheError('PA handoff requires this Store stage writer')
    relative = config.relative_to(store.root / stage[0] / 'runs')
    if (len(relative.parts) != 2 or relative.name != 'run_config.json'
            or json.loads(config.read_text(encoding='utf-8-sig')).get('run_id') != relative.parts[0]):
        raise _identity.PAFamilyCacheError('PA handoff successor run identity differs')
    inputs = json.loads(config.read_text(encoding='utf-8-sig')).get('inputs', {})
    for name in ('manifest', 'snapshot'):
        original = previous[name]
        matches = [row for row in frozen_records
                   if Path(row.get('source_path', '')).resolve() == Path(original['path']).resolve()]
        if (len(matches) != 1 or matches[0]['path'] not in inputs.values()
                or any(matches[0][field] != original[field] for field in ('bytes', 'sha256'))):
            raise _identity.PAFamilyCacheError('PA stopped source is not frozen in the successor run')
        verify_record('frozen stopped PA ' + name, dict(matches[0]))
    with store._db() as db:
        row = db.execute("""SELECT a.path FROM assets a JOIN claims c ON c.asset_id=a.id
            WHERE a.id=? AND c.id=? AND a.state='publishing' AND a.work=?""",
            (asset_id, claim_id, 'inplace:' + claim_id)).fetchone()
        active = db.execute("""SELECT 1 FROM native_binding_controls c JOIN native_bindings b
            ON b.id=c.binding_id WHERE c.control_id=? AND b.state='active'""", (claim_id,)).fetchone()
    directory = Path(directory).resolve(strict=True)
    if row is None or directory != store.root / row[0] or active:
        raise _identity.PAFamilyCacheError('PA builder is not quiescent under its exact claim')
    key = _identity.canonical_pa_family_cache_key(identity)
    with guard_pa_stopped_source(store, previous['manifest'], previous['snapshot'],
            transaction_path=Path(previous['transaction_path']), expected_cache_key=key,
            select_transaction=lambda path: select_store_pa_producer_transaction(store, path)) as (_, document):
        if document['owner'] != asset_id or document['status'] != 'building' or document['files']:
            raise _identity.PAFamilyCacheError('only the exact unsealed stopped builder may be resumed')
        updated = copy.deepcopy(document)
    updated['producer'] = {'run_config_path': str(config), 'run_config_sha256': file_sha256(config)}
    _write_transaction(directory / _records.TRANSACTION_NAME, updated)

def correct_store_pa_family_publication(store, identity: Mapping[str, Any], filenames: Sequence[str], request: Mapping[str, Any]) -> _records.TransactionAdvance:
    """Publish a new immutable generation for one retained metadata correction."""
    names = _records._family_names(filenames)
    normalized = _records._correction_request(request)
    transaction_path, original = read_store_pa_family_transaction_by_key(store, normalized['cache_key'])
    journal = original.get('publication_metadata_correction')
    if journal is not None:
        if journal.get('store_schema') == 1 and journal['request'] == normalized:
            return _store_transaction_progress(original['owner'], transaction_path.parent, original, 'complete')
        raise _identity.PAFamilyCacheError('Store PA publication correction differs from completed request')
    asset = transaction_path.parent
    old_generation = asset / 'generation'
    old_manifest = _records.validate_store_pa_family_cache(old_generation, identity=identity, expected_filenames=names)
    if original['owner'] != normalized['owner'] or original['generation_sha256'] != normalized['generation_sha256'] or original['inventory_sha256'] != normalized['inventory_sha256']:
        raise _identity.PAFamilyCacheError('Store PA correction authority differs')
    prior = original.get('member_recovery')
    if not isinstance(prior, Mapping) or prior.get('complete') is not True:
        raise _identity.PAFamilyCacheError('Store PA correction requires original member recovery')
    sealed = next((row for row in original['files'] if row['name'] == normalized['member_name']), None)
    retained = next((row for row in prior['files'] if row['name'] == normalized['member_name']), None)
    if sealed is None or retained is None or sealed['sha256'] != normalized['sealed_sha256'] or (retained['sha256'] != normalized['retained_sha256']) or (sealed == retained) or (sealed['bytes'] != retained['bytes']):
        raise _identity.PAFamilyCacheError('Store PA correction member proof differs')
    corrected = [retained if row['name'] == retained['name'] else row for row in original['files']]
    store_key = _records.pa_family_store_key(identity, names)
    with store.inplace_asset('simion_pa_family', store_key, retention='cache') as (asset_id, directory, _claim, seal):
        generation = directory / 'generation'
        generation.mkdir()
        for record in corrected:
            observed = snapshot_immutable_file(old_generation / record['name'], generation / record['name'], record)
            if observed != record:
                raise _identity.PAFamilyCacheError('Store PA retained payload differs from correction proof')
        for name in (_records.STORE_VERIFICATION_NAME, _records.STORE_VERIFICATION_LOG_NAME):
            copy_verified_file(old_generation / name, generation / name)
        evidence_record = _records.pa_family_inventory(generation, [_records.STORE_VERIFICATION_NAME])[0]
        log_record = _records.pa_family_inventory(generation, [_records.STORE_VERIFICATION_LOG_NAME])[0]
        correction = {'prior_asset_id': original['owner'], 'prior_inventory_sha256': normalized['inventory_sha256'], 'member_name': normalized['member_name'], 'sealed_sha256': normalized['sealed_sha256'], 'retained_sha256': normalized['retained_sha256']}
        manifest = _records._store_document(identity, names, corrected, old_manifest['verification'], evidence_record, log_record, correction)
        _write_json(generation / _records.MANIFEST_NAME, manifest)
        _seal_generation_files(generation, manifest)
        receipt = directory / 'publication_metadata_correction.json'
        _write_json(receipt, {'schema_version': 1, 'role': 'simion_pa_publication_metadata_correction', 'status': 'pass', **correction, 'generation_sha256': manifest['generation_sha256']})
        updated = dict(original)
        member_journal = copy.deepcopy(dict(prior))
        member_journal['request'] = dict(member_journal['request'], owner=asset_id)
        updated.update(owner=asset_id, files=corrected, inventory_sha256=canonical_json_sha256(corrected), generation_sha256=manifest['generation_sha256'], member_recovery=member_journal, publication_metadata_correction={'store_schema': 1, 'request': normalized, 'prior_asset_id': original['owner'], 'receipt': str(receipt), 'complete': True})
        _write_transaction(directory / _records.TRANSACTION_NAME, updated)
        _records.validate_store_pa_family_cache(generation, identity=identity, expected_filenames=names)
        seal()
    if original.get('published_pin_reason') is not None:
        store.pin(asset_id)
    return _store_transaction_progress(asset_id, directory, updated, 'complete')

def _advance_private_pa_family(asset_id, directory, identity, names, *, receipt, verification_evidence,
                               member_recovery, retained_inventory_recovery, published_pin_reason,
                               defer_publication=False):
    """Advance the existing private transaction without publishing a Store asset."""
    transaction_path = directory / _records.TRANSACTION_NAME
    document = _load_store_transaction(transaction_path, cache_key=_identity.canonical_pa_family_cache_key(identity), identity=identity, filenames=names)
    if document['owner'] != asset_id:
        raise _identity.PAFamilyCacheError('Store PA builder owner differs')
    if published_pin_reason is not None:
        if document['published_pin_reason'] not in {None, published_pin_reason}:
            raise _identity.PAFamilyCacheError('Store PA builder pin reason differs')
        document['published_pin_reason'] = published_pin_reason
        _write_transaction(transaction_path, document)
    payload = directory / 'payload'
    scratch = directory / 'build-scratch'
    if document['status'] == 'building':
        if receipt is not None:
            registered = document.get('response_receipt')
            if registered is not None:
                if registered != receipt:
                    raise _identity.PAFamilyCacheError('PA response receipt recipe differs from Store builder')
            elif document['files']:
                raise _identity.PAFamilyCacheError('PA response receipt recipe cannot be added after inventory')
            else:
                document['response_receipt'] = receipt
                _write_transaction(transaction_path, document)
        _advance_member_recovery(document, transaction_path, payload, member_recovery)
        _advance_retained_inventory_recovery(document, transaction_path, payload, retained_inventory_recovery)
        receipt = document.get('response_receipt')
        if not document['files']:
            payload.mkdir(exist_ok=True)
            scratch.mkdir(exist_ok=True)
            missing = _records._missing_transaction_members(payload, scratch, names, receipt)
            if missing:
                return _store_transaction_progress(asset_id, directory, document, 'build', missing)
            records = _inventory_transaction_payload(payload, names) if receipt is None else _inventory_with_response_receipt(payload, scratch, names, receipt)
            for record in records:
                _set_file_read_only(payload / record['name'])
            document.update(files=records, inventory_sha256=canonical_json_sha256(records), last_error=None)
            _write_transaction(transaction_path, document)
        if verification_evidence is None:
            return _store_transaction_progress(asset_id, directory, document, 'verify')
        _records._validate_retained_member_inventory(document)
        document['verification'] = _records._validate_verification_evidence(verification_evidence, cache_key=document['cache_key'], inventory_sha256=document['inventory_sha256'])
        document['status'] = 'prepared'
        _write_transaction(transaction_path, document)
    if document['status'] == 'prepared':
        _records._validate_retained_member_inventory(document)
        evidence = _records._validate_verification_evidence(document['verification'], cache_key=document['cache_key'], inventory_sha256=document['inventory_sha256'])
        if verification_evidence is not None and evidence != _records._validate_verification_evidence(verification_evidence, cache_key=document['cache_key'], inventory_sha256=document['inventory_sha256']):
            raise _identity.PAFamilyCacheError('Store PA verification evidence differs')
        generation = directory / 'generation'
        if not generation.exists():
            source_evidence = directory / 'native-reopen-source.json'
            _write_json(source_evidence, evidence)

            def copy_evidence(source: Path, destination: Path) -> dict[str, Any]:
                if destination.exists():
                    if source.stat().st_size != destination.stat().st_size or file_sha256(source) != file_sha256(destination):
                        raise _identity.PAFamilyCacheError('Store PA persisted verification evidence differs')
                    return dict(_records.pa_family_inventory(destination.parent, [destination.name])[0], name=destination.name)
                return dict(copy_verified_file(source, destination), name=destination.name)
            evidence_record = copy_evidence(source_evidence, payload / _records.STORE_VERIFICATION_NAME)
            source_evidence.unlink()
            log_record = copy_evidence(Path(evidence['verification_output_path']), payload / _records.STORE_VERIFICATION_LOG_NAME)
            manifest = _records._store_document(identity, names, document['files'], evidence, evidence_record, log_record)
            manifest_path = payload / _records.MANIFEST_NAME
            if manifest_path.exists():
                if json.loads(manifest_path.read_text(encoding='utf-8-sig')) != manifest:
                    raise _identity.PAFamilyCacheError('Store PA persisted generation manifest differs')
            else:
                _write_json(manifest_path, manifest)
            for name in (_records.STORE_VERIFICATION_NAME, _records.STORE_VERIFICATION_LOG_NAME):
                _set_file_read_only(payload / name)
            _seal_generation_files(payload, manifest)
            document['generation_sha256'] = manifest['generation_sha256']
            _write_transaction(transaction_path, document)
            os.replace(payload, generation)
        manifest = _records.validate_store_pa_family_cache(generation, identity=identity, expected_filenames=names)
        if manifest['files'] != document['files']:
            raise _identity.PAFamilyCacheError('Store PA generation differs from prepared inventory')
        if defer_publication:
            return _store_transaction_progress(asset_id, directory, document, 'private_ready')
        document['status'] = 'published'
        _write_transaction(transaction_path, document)
        if scratch.exists():
            remove_tree_writable(scratch)
    if document['status'] != 'published':
        raise _identity.PAFamilyCacheError('Store PA builder state differs')

    return _store_transaction_progress(asset_id, directory, document, 'complete')

def advance_private_pa_family(directory: Path, asset_id: str, identity: Mapping[str, Any],
                              filenames: Sequence[str], *, verification_evidence=None,
                              response_receipt=None, member_recovery=None,
                              retained_inventory_recovery=None, published_pin_reason=None):
    """Advance only parent-selected private files; never publish or open a Store."""
    directory = Path(directory).resolve(strict=True)
    if directory.parent.parent.name != 'simion_pa_family':
        raise _identity.PAFamilyCacheError('private PA builder path identity differs')
    names = _records._family_names(filenames)
    receipt = None if response_receipt is None else _records._normalize_response_receipt(response_receipt, names)
    if receipt is not None and receipt['schema_version'] != 2:
        raise _identity.PAFamilyCacheError('new PA response receipt recipes require schema_version 2')
    if published_pin_reason is not None and (not isinstance(published_pin_reason, str) or not published_pin_reason.strip()):
        raise _identity.PAFamilyCacheError('Store PA pin reason must be nonempty')
    transaction = _load_store_transaction(directory / _records.TRANSACTION_NAME,
        cache_key=_identity.canonical_pa_family_cache_key(identity), identity=identity, filenames=names)
    if transaction['owner'] != asset_id or transaction['status'] not in {'building', 'prepared'}:
        raise _identity.PAFamilyCacheError('private PA builder is not unfinished')
    return _advance_private_pa_family(asset_id, directory, identity, names, receipt=receipt,
        verification_evidence=verification_evidence, member_recovery=member_recovery,
        retained_inventory_recovery=retained_inventory_recovery, published_pin_reason=published_pin_reason,
        defer_publication=True)

def _validate_held_pa_operation(store, claim_id: str, session, operation_id: str, *, require_success: bool):
    """Require the actual session operation and its exact completed host binding."""
    from msplatform.storage.native_control_evidence import validate_native_completion
    from msplatform.execution.native_artifact_controls import current_native_artifact_scope
    from msplatform.contracts.native_process_receipt import validate_writer_completion

    if claim_id not in store._active_control_ids:
        raise _identity.PAFamilyCacheError('PA builder claim is not held by this Store owner')
    scope = current_native_artifact_scope()
    if scope is None or scope['store'] is not store:
        raise _identity.PAFamilyCacheError('PA producer requires its current protected Store run')
    operations = [item for item in session.operations if item['operation_id'] == operation_id]
    if len(operations) != 1 or (require_success and operations[0]['observation'].get('returncode') != 0):
        raise _identity.PAFamilyCacheError('PA producer operation did not stop with the required status')
    releases = [item for item in session.resource_releases if item['release_id'] == operations[0]['resource_release_id']]
    if len(releases) != 1:
        raise _identity.PAFamilyCacheError('PA producer has no unique host release')
    validate_writer_completion(writers_stopped=session.writers_stopped, expected_operation_ids=(operation_id,),
        operations=operations, resource_releases=releases)
    with store._db() as db:
        rows = db.execute('''SELECT b.operation_id,b.worker_pid,b.worker_started,b.host_token,b.host_state_path,
            b.host_file_id,b.completion,b.state FROM native_bindings b JOIN native_binding_controls c
            ON c.binding_id=b.id WHERE c.control_id=? AND b.operation_id=? AND b.run_id=?''',
            (claim_id, operation_id, scope['run_id'])).fetchall()
    if len(rows) != 1 or rows[0][7] != 'complete' or not rows[0][6]:
        raise _identity.PAFamilyCacheError('PA producer native binding has not completed')
    row = rows[0]
    proof = json.loads(row[6])
    validate_native_completion(dict(operation_id=row[0], worker_pid=row[1], worker_started=row[2],
        host_token=row[3], host_state_path=row[4], host_file_id=json.loads(row[5])), proof)
    observed = proof['operations'][0]
    release = proof['resource_releases'][0]
    if (observed['observation'] != operations[0]['observation']
            or release['completion_receipt']['host_release'] != releases[0]['completion_receipt']['host_release']):
        raise _identity.PAFamilyCacheError('PA producer binding differs from the session receipt')


def snapshot_stopped_pa_builder(store, *, asset_id: str, claim_id: str, directory: Path,
                                identity: Mapping[str, Any], filenames: Sequence[str], session,
                                operation_id: str) -> Path:
    """Record literal unfinished transaction bytes after its bound writer stopped."""
    from msplatform.io.manifest_records import freeze_file

    _validate_held_pa_operation(store, claim_id, session, operation_id, require_success=False)
    names = _records._family_names(filenames)
    key = _identity.canonical_pa_family_cache_key(identity)
    path = Path(directory) / _records.TRANSACTION_NAME
    document = _load_store_transaction(path, cache_key=key, identity=identity, filenames=names)
    if (document['owner'] != asset_id or document['status'] not in {'building', 'prepared'}
            or document.get('producer') != {'run_config_path': str(session.run_config.resolve()),
                                           'run_config_sha256': file_sha256(session.run_config)}):
        raise _identity.PAFamilyCacheError('stopped PA builder source identity differs')
    snapshot = session.declare_file(session.result_dir / ('pa_transaction_' + key + '.json'), 'required_evidence')
    freeze_file(path, snapshot, retention_role='required_evidence')
    return session.canonical_path(snapshot)


def publish_held_pa_family(store, *, asset_id: str, claim_id: str, directory: Path, seal,
                           identity: Mapping[str, Any], filenames: Sequence[str], session,
                           operation_id: str, build_completion: Path, context_sha256: str):
    """Publish a private family only after its exact bound writer has stopped."""
    from msplatform.execution.completion import append_native_stage_completion
    from msplatform.contracts.native_process_receipt import validate_writer_completion

    directory = Path(directory).resolve(strict=True)
    if claim_id not in store._active_control_ids:
        raise _identity.PAFamilyCacheError('PA builder claim is not held by this Store owner')
    with store._db() as db:
        owner = db.execute("""SELECT a.path FROM assets a JOIN claims c ON c.asset_id=a.id
            WHERE a.id=? AND c.id=? AND a.state='publishing' AND a.work=?""",
            (asset_id, claim_id, 'inplace:' + claim_id)).fetchone()
    if owner is None or directory != store.root / owner[0]:
        raise _identity.PAFamilyCacheError('PA builder claim, asset and path differ')
    _validate_held_pa_operation(store, claim_id, session, operation_id, require_success=True)
    build_completion = Path(build_completion).resolve(strict=True)
    if not build_completion.is_relative_to(session.artifact_run_dir.resolve() / 'logs'):
        raise _identity.PAFamilyCacheError('PA build completion is outside its producer stage')
    writer = {'operations': [], 'resource_releases': []}
    append_native_stage_completion(writer, build_completion, role='oatof_component_build_completion',
                                   run_id=session.run_id, context_sha256=context_sha256)
    if not writer['operations']:
        raise _identity.PAFamilyCacheError('PA build completion has no native operations')
    validate_writer_completion(writers_stopped=True,
        expected_operation_ids=tuple(item['operation_id'] for item in writer['operations']),
        operations=writer['operations'], resource_releases=writer['resource_releases'],
        powershell_owner=True, require_process_identity=False)
    build = json.loads(build_completion.read_text(encoding='utf-8-sig'))
    key = _identity.canonical_pa_family_cache_key(identity)
    components = [item for item in build['components'] if item.get('cache_key') == key]
    ids = components[0].get('response_build_operation_ids') if len(components) == 1 else None
    observed_ids = [item['operation_id'] for item in build['operations']]
    if (not isinstance(ids, list) or not ids or len(ids) != len(set(ids))
            or len(observed_ids) != len(set(observed_ids)) or not set(ids) <= set(observed_ids)
            or components[0].get('response_ids') != identity['basis_namespace']['electrode_ids']
            or components[0].get('role') != identity['geometry']['role']):
        raise _identity.PAFamilyCacheError('PA build completion lacks the selected response family')
    names = _records._family_names(filenames)
    progress = _advance_private_pa_family(asset_id, Path(directory), identity, names, receipt=None,
        verification_evidence=None, member_recovery=None, retained_inventory_recovery=None,
        published_pin_reason=None)
    seal()
    status = store.asset_status(asset_id)
    if status['state'] != 'ready' or status['path'] != directory:
        raise _identity.PAFamilyCacheError('PA builder seal did not publish its exact asset')
    document = _load_store_transaction(Path(directory) / _records.TRANSACTION_NAME,
        cache_key=key, identity=identity, filenames=names)
    if document['published_pin_reason'] is not None:
        store.pin(asset_id)
    return progress

def pa_family_file_records(directory: Path, inventory, roles: Mapping[str, str]) -> dict[str, dict]:
    """Project selected frozen inventory entries to typed launch records without rehashing."""
    rows = {row['name']: row for row in validate_direct_inventory(inventory)}
    if (not isinstance(roles, Mapping) or not roles or set(roles) - rows.keys()
            or any(role not in ('required_evidence', 'solver_native_binary') for role in roles.values())):
        raise _identity.PAFamilyCacheError('PA family requires explicit roles for selected inventory members')
    root = Path(directory).absolute()
    if root.resolve(strict=True) != root:
        raise _identity.PAFamilyCacheError('PA family member root is not canonical')
    records = {}
    for name, row in rows.items():
        if name not in roles:
            continue
        path = root / name
        info = path.lstat()
        if (path.resolve(strict=True) != path or path.is_symlink() or not stat.S_ISREG(info.st_mode)
                or getattr(info, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0)
                or info.st_size != row['bytes'] or info.st_mode & stat.S_IWRITE):
            raise _identity.PAFamilyCacheError('PA family member is not sealed in place')
        records[name] = dict(path=str(path), exists=True, bytes=row['bytes'], sha256=row['sha256'],
                             retention_role=roles[name])
    return records


@contextmanager
def hold_private_pa_verification_payload(store, *, asset_id, claim_id, directory, identity, filenames,
                                         session, inventory_sha256, build_operation_id, roles):
    """Guard the stopped builder's exact inventory through its independent native reopen."""
    from msplatform.io.file_identity import guarded_file_identity

    names = _records._family_names(filenames)
    directory = Path(directory).absolute()
    cache_key = _identity.canonical_pa_family_cache_key(identity)
    transaction = _load_store_transaction(directory / _records.TRANSACTION_NAME,
        cache_key=cache_key, identity=identity, filenames=names)
    status = store.asset_status(asset_id)
    if (status is None or status['path'] != directory or status['state'] != 'publishing'
            or transaction['owner'] != asset_id or transaction['status'] != 'building'
            or transaction['producer'] != {'run_config_path': str(session.run_config.resolve()),
                                           'run_config_sha256': file_sha256(session.run_config)}
            or not transaction['files'] or transaction['inventory_sha256'] != inventory_sha256
            or set(roles) != set(names)):
        raise _identity.PAFamilyCacheError('PA verifier Store owner and frozen inventory differ')
    _validate_held_pa_operation(store, claim_id, session, build_operation_id, require_success=True)
    # _validate_held_pa_operation authenticates process and claim; also bind
    # that claim to this exact asset instead of accepting another stage asset.
    with store._db() as db:
        owner = db.execute('SELECT asset_id FROM claims WHERE id=?', (claim_id,)).fetchone()
    if owner != (asset_id,):
        raise _identity.PAFamilyCacheError('PA verifier claim selects another asset')
    payload = directory / 'payload'
    if {path.name for path in payload.iterdir()} != set(names):
        raise _identity.PAFamilyCacheError('PA verifier payload differs from its frozen inventory')
    records = pa_family_file_records(payload, transaction['files'], roles)
    with ExitStack() as held:
        for record in records.values():
            held.enter_context(guarded_file_identity(record['path'], expected_bytes=record['bytes'],
                                                     expected_sha256=record['sha256']))
        yield records


def _require_stopped_regional_build(store, claim_id, stage_claim, manifest):
    """Bind the original successful build to this family claim and stopped run."""
    from msplatform.execution.native_source_guard import select_stage_terminal_record
    from msplatform.storage.native_control_evidence import validate_native_completion

    path = Path(manifest['run_config']['path']).resolve(strict=True).parent
    completion_record = select_stage_terminal_record(manifest['outputs'], path, 'execution_completion.json')
    completion = json.loads(Path(completion_record['path']).read_text(encoding='utf-8-sig'))
    writer = completion['writer_completion']
    builds = [item for item in writer['operations'] if item['operation_id'] == 'build_regional_family']
    if len(builds) != 1 or builds[0]['observation'].get('returncode') != 0:
        raise _identity.PAFamilyCacheError('Stopped regional family lacks its successful build')
    with store._db() as db:
        rows = db.execute('''SELECT b.operation_id,b.worker_pid,b.worker_started,b.host_token,b.host_state_path,
            b.host_file_id,b.completion,b.state FROM native_bindings b JOIN native_binding_controls c
            ON c.binding_id=b.id JOIN native_binding_controls stage ON stage.binding_id=b.id
            WHERE c.control_id=? AND stage.control_id=? AND stage.kind='stage_writer'
            AND b.operation_id=?''', (claim_id, stage_claim, 'build_regional_family')).fetchall()
    if len(rows) != 1 or rows[0][7] != 'complete' or not rows[0][6]:
        raise _identity.PAFamilyCacheError('Stopped regional build has no completed family binding')
    row = rows[0]
    proof = json.loads(row[6])
    validate_native_completion(dict(operation_id=row[0], worker_pid=row[1], worker_started=row[2],
        host_token=row[3], host_state_path=row[4], host_file_id=json.loads(row[5])), proof)
    observed = proof['operations'][0]
    releases = [item for item in writer['resource_releases']
                if item['release_id'] == builds[0]['resource_release_id']]
    if (observed['observation'] != builds[0]['observation'] or len(releases) != 1
            or proof['resource_releases'][0]['completion_receipt']['host_release']
            != releases[0]['completion_receipt']['host_release']):
        raise _identity.PAFamilyCacheError('Stopped regional build binding differs from its stage receipt')


@contextmanager
def hold_stopped_regional_pa_verification(store, *, previous, identity, filenames,
                                         inventory_sha256, session, roles):
    """Reopen one stopped regional builder under its original Store claim.

    The caller runs exactly one verify_regional_family operation using the
    yielded frozen records. Successful exit publishes the existing family.
    Failure before publication retains the stopped builder and its producer.
    """
    from msplatform.adapters.simion.resources import native_resource_path
    from msplatform.execution.native_artifact_controls import current_native_artifact_scope, native_stage_writer_for_process
    from msplatform.execution.native_source_guard import guard_stopped_store_evidence, registered_store_stage
    from msplatform.execution.pa_producer_handoffs import guard_pa_stopped_source
    from msplatform.io.file_identity import guarded_file_identity

    if not isinstance(previous, dict) or set(previous) != {'manifest', 'snapshot', 'transaction_path'}:
        raise _identity.PAFamilyCacheError('Regional verification requires the exact stopped producer')
    names = _records._family_names(filenames)
    key = _identity.canonical_pa_family_cache_key(identity)
    store_key = _records.pa_family_store_key(identity, names)
    scope = current_native_artifact_scope()
    if (scope is None or scope['store'] is not store
            or tuple(session.expected_operation_ids) != ('verify_regional_family',)
            or not scope['claim_ids']):
        raise _identity.PAFamilyCacheError('Regional verification requires its own protected Store stage')
    writer = native_stage_writer_for_process(scope, run_id=session.run_id, run_directory=session.artifact_run_dir)
    if writer is None:
        raise _identity.PAFamilyCacheError('Regional verification requires its own protected Store stage')
    stage_claim = writer[1]
    stage_directory = Path(session._store_stage_directory).resolve(strict=True)
    with store._db() as db:
        stage = db.execute('''SELECT a.path FROM assets a JOIN claims c ON c.asset_id=a.id
            WHERE c.id=? AND a.state='publishing' AND a.work=?''',
            (stage_claim, 'inplace:' + stage_claim)).fetchone()
    if (stage_claim not in store._active_control_ids or stage is None
            or not stage[0].startswith('assets/native_stage/')
            or stage_directory != store.root / stage[0]):
        raise _identity.PAFamilyCacheError('Regional verification stage writer differs')

    with ExitStack() as held:
        held.enter_context(guard_stopped_store_evidence(store, previous['manifest']))
        with guard_pa_stopped_source(store, previous['manifest'], previous['snapshot'],
                transaction_path=Path(previous['transaction_path']), expected_cache_key=key,
                select_transaction=lambda path: select_store_pa_producer_transaction(store, path)) as (manifest, document):
            if (manifest['run_id'] == session.run_id or document['status'] != 'building'
                    or not document['files'] or document['inventory_sha256'] != inventory_sha256
                    or document['identity'] != _identity._canonical_identity(identity)
                    or document['filenames'] != list(names) or set(roles) != set(names)):
                raise _identity.PAFamilyCacheError('Stopped regional family identity or inventory differs')
            asset_id = document['owner']
            claim_id, directory, seal = held.enter_context(
                store.adopt_inplace_asset(asset_id, expected_key=store_key))
            if directory != Path(previous['transaction_path']).resolve(strict=True).parent:
                raise _identity.PAFamilyCacheError('Stopped regional family claim selects another asset')
            _, _, stopped = registered_store_stage(store, previous['manifest'])
            _require_stopped_regional_build(store, claim_id, stopped[2][len('inplace:'):], manifest)
            payload = directory / 'payload'
            if {path.name for path in payload.iterdir()} != set(names):
                raise _identity.PAFamilyCacheError('Stopped regional family payload differs from its inventory')
            records = pa_family_file_records(payload, document['files'], roles)
            with ExitStack() as files:
                for record in records.values():
                    files.enter_context(guarded_file_identity(record['path'], expected_bytes=record['bytes'],
                                                              expected_sha256=record['sha256']))
                session.add_inputs((('regional_predecessor_manifest', previous['manifest']),
                                    ('regional_predecessor_snapshot', previous['snapshot'])))
                yield dict(asset_id=asset_id, directory=directory, claim_id=claim_id, records=records)
                _validate_held_pa_operation(store, claim_id, session, 'verify_regional_family', require_success=True)
                log = session.canonical_path(session.log_dir / 'operation_0001.stdout.log').resolve(strict=True)
                verifier = native_resource_path('verify_regional_fast_adjust_family.lua').resolve(strict=True)
                marker = 'SIMION_REGIONAL_FAST_ADJUST_REOPEN=PASS ' + inventory_sha256
                if (not log.is_relative_to(session.artifact_run_dir.resolve() / 'logs')
                        or log.read_text(encoding='utf-8-sig').splitlines().count(marker) != 1):
                    raise _identity.PAFamilyCacheError('PA family has no exact independent native reopen')
                evidence = dict(schema_version=1, role=_records.VERIFICATION_EVIDENCE_ROLE, status='pass',
                    cache_key=key, inventory_sha256=inventory_sha256, solver_release='SIMION 2020',
                    verifier_path=str(verifier), verifier_sha256=file_sha256(verifier),
                    verification_output_path=str(log), verification_output_sha256=file_sha256(log))
                session.close_immutable_inputs(paths=[payload / name for name in names])
        current = _load_store_transaction(directory / _records.TRANSACTION_NAME,
            cache_key=key, identity=identity, filenames=names)
        if current != document:
            raise _identity.PAFamilyCacheError('Stopped regional family changed during verification')
        progress = _advance_private_pa_family(asset_id, directory, identity, names, receipt=None,
            verification_evidence=evidence, member_recovery=None, retained_inventory_recovery=None,
            published_pin_reason=None)
        if progress.action_required != 'complete' or not progress.generation_sha256:
            raise _identity.PAFamilyCacheError('Regional family transaction did not finish independent verification')
        seal()
        status = store.asset_status(asset_id)
        if status['path'] != directory or status['state'] != 'ready':
            raise _identity.PAFamilyCacheError('Regional family seal did not publish its exact asset')


def seal_held_regional_pa_family(store, *, asset_id, claim_id, directory, seal,
                                identity, filenames, session, inventory_sha256, verifier):
    """Seal only the native regional builder and exact independent cold read that it owns."""
    from msplatform.adapters.simion.resources import native_resource_path

    names = _records._family_names(filenames)
    key = _identity.canonical_pa_family_cache_key(identity)
    document = _load_store_transaction(Path(directory) / _records.TRANSACTION_NAME,
        cache_key=key, identity=identity, filenames=names)
    with store._db() as db:
        owner = db.execute("""SELECT a.path FROM assets a JOIN claims c ON c.asset_id=a.id
            WHERE a.id=? AND c.id=? AND a.state='publishing' AND a.work=?""",
            (asset_id, claim_id, 'inplace:' + claim_id)).fetchone()
    if (owner is None or directory != store.root / owner[0] or document['owner'] != asset_id
            or document['producer'] != {'run_config_path': str(session.run_config.resolve()),
                                        'run_config_sha256': file_sha256(session.run_config)}
            or document['inventory_sha256'] != inventory_sha256):
        raise _identity.PAFamilyCacheError('PA family seal differs from its stopped builder and inventory')
    for operation in ('build_regional_family', 'verify_regional_family'):
        _validate_held_pa_operation(store, claim_id, session, operation, require_success=True)
    log = session.canonical_path(session.log_dir / 'operation_0002.stdout.log').resolve(strict=True)
    code = Path(verifier).resolve(strict=True)
    marker = 'SIMION_REGIONAL_FAST_ADJUST_REOPEN=PASS ' + inventory_sha256
    if (not log.is_relative_to(session.artifact_run_dir.resolve() / 'logs')
            or code != native_resource_path('verify_regional_fast_adjust_family.lua').resolve()
            or log.read_text(encoding='utf-8-sig').splitlines().count(marker) != 1):
        raise _identity.PAFamilyCacheError('PA family has no exact independent native reopen')
    evidence = dict(schema_version=1, role=_records.VERIFICATION_EVIDENCE_ROLE, status='pass',
        cache_key=key, inventory_sha256=inventory_sha256, solver_release='SIMION 2020',
        verifier_path=str(code), verifier_sha256=file_sha256(code),
        verification_output_path=str(log), verification_output_sha256=file_sha256(log))
    # Windows denies directory rename while even one payload handle is open.
    # The Store claim remains held; advance verifies the complete frozen bytes again.
    session.close_immutable_inputs(paths=[Path(directory) / 'payload' / name for name in names])
    progress = _advance_private_pa_family(asset_id, directory, identity, names, receipt=None,
        verification_evidence=evidence, member_recovery=None, retained_inventory_recovery=None,
        published_pin_reason=None)
    if progress.action_required != 'complete' or not progress.generation_sha256:
        raise _identity.PAFamilyCacheError('PA family transaction did not finish independent verification')
    seal()
    status = store.asset_status(asset_id)
    if status['path'] != directory or status['state'] != 'ready':
        raise _identity.PAFamilyCacheError('PA family seal did not publish its exact asset')
    return progress


def advance_store_pa_family_transaction(store, identity: Mapping[str, Any], filenames: Sequence[str], *, verification_evidence: Mapping[str, Any] | None=None, response_receipt: Mapping[str, Any] | None=None, member_recovery: Mapping[str, Any] | None=None, retained_inventory_recovery: Mapping[str, Any] | None=None, publication_metadata_correction: Mapping[str, Any] | None=None, published_pin_reason: str | None=None) -> _records.TransactionAdvance:
    """Advance a resumable PA build while Store remains the sole lifecycle owner."""
    names = _records._family_names(filenames)
    receipt = None if response_receipt is None else _records._normalize_response_receipt(response_receipt, names)
    if receipt is not None and receipt['schema_version'] != 2:
        raise _identity.PAFamilyCacheError('new PA response receipt recipes require schema_version 2')
    if published_pin_reason is not None and (not isinstance(published_pin_reason, str) or not published_pin_reason.strip()):
        raise _identity.PAFamilyCacheError('Store PA pin reason must be nonempty')
    if publication_metadata_correction is not None:
        return correct_store_pa_family_publication(store, identity, names, publication_metadata_correction)
    existing = probe_store_pa_family_cache(store, identity, names)
    if existing.disposition is _records.CacheDisposition.HIT:
        asset = existing.generation_directory.parent if existing.generation_directory.name == 'generation' else existing.generation_directory
        document = _load_store_transaction(asset / _records.TRANSACTION_NAME, cache_key=existing.cache_key, identity=identity, filenames=names)
        return _store_transaction_progress(document['owner'], asset, document, 'complete')
    if existing.disposition is _records.CacheDisposition.CORRUPT:
        raise _identity.PAFamilyCacheError(f'Store PA cache is corrupt: {existing.detail}')
    with _store_builder_slot(store, identity, names) as (asset_id, directory):
        progress = _advance_private_pa_family(asset_id, directory, identity, names, receipt=receipt,
            verification_evidence=verification_evidence, member_recovery=member_recovery,
            retained_inventory_recovery=retained_inventory_recovery, published_pin_reason=published_pin_reason)
        if progress.action_required != 'complete':
            return progress
    store._recover_inplace_asset(asset_id, verify=lambda _path: ('ready', None))
    document = _load_store_transaction(directory / _records.TRANSACTION_NAME, cache_key=progress.cache_key, identity=identity, filenames=names)
    if document['published_pin_reason'] is not None:
        store.pin(asset_id)
    return _store_transaction_progress(asset_id, directory, document, 'complete')

def read_store_pa_family_transaction_by_key(store, cache_key: str) -> tuple[Path, dict[str, Any]]:
    """Read the unique atomic Store builder journal for explicit continuation."""
    with store._db() as db:
        rows = db.execute("SELECT id,path FROM assets WHERE path LIKE 'assets/simion_pa_family/%' AND state IN ('publishing','ready') ORDER BY created DESC,id DESC").fetchall()
    matches = []
    for _asset_id, relative in rows:
        path = store.root / relative / _records.TRANSACTION_NAME
        try:
            document = json.loads(path.read_text(encoding='utf-8-sig'))
        except (OSError, json.JSONDecodeError):
            continue
        if document.get('cache_key') == cache_key:
            document = _load_store_transaction(path, cache_key=cache_key, identity=document['identity'], filenames=document['filenames'])
            matches.append((path, document))
    if not matches:
        raise _identity.PAFamilyCacheError('explicit Store PA transaction is missing')
    if len(matches) > 1 and matches[0][1].get('publication_metadata_correction', {}).get('complete') is not True:
        raise _identity.PAFamilyCacheError('explicit Store PA transaction is ambiguous')
    return matches[0]

@contextmanager
def hold_store_pa_family_generation(store, cache_key: str, generation_sha256: str, *,
                                    verify_payload: bool = True):
    """Keep the selected ready generation claimed until the consumer stops using it."""
    with store._db() as db:
        rows = db.execute("SELECT id FROM assets WHERE state='ready' AND path LIKE 'assets/simion_pa_family/%'").fetchall()
    for (asset_id,) in rows:
        with store.claim_with_records(asset_id) as (asset, sealed):
            directory = _store_asset_generation(asset)
            manifest_path = directory / _records.MANIFEST_NAME
            try:
                raw = manifest_path.read_bytes()
                manifest = json.loads(raw.decode('utf-8-sig'))
            except (OSError, UnicodeError, json.JSONDecodeError):
                continue
            if not isinstance(manifest, dict) or (manifest.get('cache_key'), manifest.get('generation_sha256')) != (
                    cache_key, generation_sha256):
                continue
            def matches_catalog(name, size, digest):
                key = (directory / name).relative_to(asset).as_posix()
                record = sealed.get(key)
                return (isinstance(record, dict) and record.get('bytes') == size
                        and str(record.get('sha256', '')).upper() == digest.upper())

            if not matches_catalog(_records.MANIFEST_NAME, len(raw), hashlib.sha256(raw).hexdigest()):
                raise _identity.PAFamilyCacheError('Store PA generation manifest differs from its sealed catalog')
            verified = _records.validate_store_pa_family_cache(
                directory, identity=manifest['identity'], expected_filenames=manifest['filenames'],
                verify_payload=verify_payload,
            )
            if verified != manifest or any(
                    not matches_catalog(row['name'], row['bytes'], row['sha256']) for row in verified['files']):
                raise _identity.PAFamilyCacheError('Store PA generation members differ from their sealed catalog')
            yield asset_id, directory, verified
            return
    raise _identity.PAFamilyCacheError('Store PA generation is missing or modified')


def resolve_store_pa_family_generation(store, cache_key: str, generation_sha256: str) -> tuple[str, Path, dict[str, Any]]:
    """Return identity and location metadata for an explicitly selected ready generation."""
    with hold_store_pa_family_generation(store, cache_key, generation_sha256) as selected:
        return selected


def _load_store_transaction(path, *, cache_key, identity, filenames):
    if cache_key != _identity.canonical_pa_family_cache_key(identity):
        raise _identity.PAFamilyCacheError("Store PA transaction identity key differs")
    document = _records.read_pa_transaction_metadata(path, cache_key=cache_key, identity=identity, filenames=filenames)
    if document.get("store_key") != _records.pa_family_store_key(identity, filenames):
        raise _identity.PAFamilyCacheError("current PA transaction requires its exact Store member namespace")
    return document


def select_store_pa_producer_transaction(store, transaction_path):
    """Select an exact current builder from the explicitly supplied operation Store."""
    path = Path(transaction_path).resolve(strict=True)
    if not path.is_relative_to(store.root):
        raise _identity.PAFamilyCacheError("PA producer transaction belongs to a different Store")
    document = json.loads(path.read_text(encoding="utf-8-sig"))
    if "store_key" not in document:
        raise _identity.PAFamilyCacheError("flat PA transactions are archived evidence, not current runtime inputs")
    key = document.get("cache_key")
    selected, verified = read_store_pa_family_transaction_by_key(store, key)
    if selected.resolve() != path or verified != document:
        raise _identity.PAFamilyCacheError("PA handoff is not the exact current Store builder journal")
    return key, verified

def hold_private_pa_builders(session, store, plan, *, handoff=None, frozen_records=()):
    from msplatform.execution.native_artifact_controls import current_native_artifact_scope
    from msplatform.execution.owner import current_managed_native_store
    from msplatform.io.manifest_records import file_record
    from msplatform.execution.recorded_file_removal import write_json_atomic
    scope = current_native_artifact_scope()
    owner = current_managed_native_store()
    if scope is None or owner is None or scope['store'] is not store or owner['store'] is not store:
        raise ValueError('private PA builders require the current protected Store stage')
    stage_claim = scope['claim_ids'][-1]
    stage_asset = store.asset_id_at_path(session._store_stage_directory.relative_to(store.root))
    if stage_asset is None:
        raise ValueError('private PA builders require a registered Store stage')
    held, entries = [], []
    previous_by_key = {}
    for source in (handoff or {}).get('sources', []):
        key, _ = select_store_pa_producer_transaction(store, Path(source['transaction_path']))
        previous_by_key[key] = source['previous']
    keys = [component['cache_key'] for component in plan['components'] if component['cacheable']]
    if len(keys) != len(set(keys)):
        raise ValueError('component PA builder keys must be unique within the stage')
    for component in plan['components']:
        if not component['cacheable']:
            continue
        identity, names = component['identity'], tuple(component['expected_files'])
        probe = probe_store_pa_family_cache(store, identity, names)
        if probe.disposition is _records.CacheDisposition.HIT:
            continue
        if probe.disposition is not _records.CacheDisposition.MISS:
            raise ValueError('component PA cache is invalid: ' + str(probe.detail))
        asset, directory, claim, seal = owner['lifetime'].enter_context(hold_store_pa_family_builder(
            store, identity, names, producer_run_config=session.run_config,
            stage_asset_id=stage_asset, stage_claim_id=stage_claim,
            previous=previous_by_key.get(component['cache_key'])))
        previous = previous_by_key.get(component['cache_key'])
        if previous is not None:
            prior_run = json.loads(Path(previous['manifest']['path']).read_text(encoding='utf-8-sig'))['run_id']
            journal = directory / 'prior-unsealed' / prior_run / 'preservation.json'
            owner['account'].register_existing(directory, exclude=(journal,))
        held.append(dict(component=component, asset_id=asset, directory=directory, claim_id=claim, seal=seal))
        entries.append(dict(cache_key=component['cache_key'], asset_id=asset,
                            directory=str(directory), filenames=list(names)))
    descriptor = session.input_dir / 'private_pa_builders.json'
    session.declare_file(descriptor, 'required_evidence')
    write_json_atomic(descriptor, dict(schema_version=1, role='private_pa_builders',
                                       run_id=session.run_id, builders=entries))
    session.add_input('private_pa_builders', file_record(descriptor, 'required_evidence'))
    for item in held:
        component = item['component']
        common = dict(asset_id=item['asset_id'], claim_id=item['claim_id'], directory=item['directory'],
            producer_run_config=session.run_config, identity=component['identity'], filenames=component['expected_files'])
        previous = previous_by_key.get(component['cache_key'])
        if previous is None:
            bind_new_pa_builder_config(store, **common)
        else:
            bind_handoff_pa_builder_config(store, **common, previous=previous, frozen_records=frozen_records,
                stage_asset_id=stage_asset, stage_claim_id=stage_claim)
    return scope, held, descriptor


def publish_private_pa_builders(session, store, held, pending_receipt, *, context_sha256,
                                operation_id='simion_build', build_completion=None, output_path=None):
    from msplatform.io.manifest_records import file_record
    from msplatform.execution.recorded_file_removal import write_json_atomic
    pending = json.loads(pending_receipt.read_text(encoding='utf-8-sig'))
    if (pending.get('role') != 'oatof_simion_private_runtime' or pending.get('run_id') != session.run_id
            or pending.get('status') != 'verified' or pending.get('context_sha256') != context_sha256):
        raise ValueError('private PA runtime receipt identity differs')
    pending_rows = [item for item in pending['components']
                    if item.get('source') == 'private_pending_standalone_responses']
    if len(pending_rows) != len(held):
        raise ValueError('private PA runtime does not name every parent-held builder')
    for item in held:
        component = item['component']
        rows = [row for row in pending_rows if row.get('role') == component['role']]
        if len(rows) != 1 or rows[0]['asset'].get('cache_key') != component['cache_key']:
            raise ValueError('private PA runtime family differs from its builder')
        source = rows[0]['asset'].get('source_transaction') or {}
        if source.get('owner') != item['asset_id']:
            raise ValueError('private PA runtime owner differs from its builder')
        progress = publish_held_pa_family(store, asset_id=item['asset_id'], claim_id=item['claim_id'],
            directory=item['directory'], seal=item['seal'], identity=component['identity'],
            filenames=component['expected_files'], session=session, operation_id=operation_id,
            build_completion=build_completion or session.log_dir / 'simion_build_completion.json', context_sha256=context_sha256)
        if rows[0]['asset'].get('generation_sha256') != progress.generation_sha256:
            raise ValueError('private PA runtime generation differs from its published asset')
        rows[0]['source'] = 'published_standalone_responses'
        rows[0]['asset']['generation_directory'] = str(progress.generation_directory)
    pending['source_build_receipt'] = file_record(pending_receipt, 'required_evidence')
    published = Path(output_path) if output_path is not None else session.result_dir / 'simion_runtime_published_receipt.json'
    session.declare_file(published, 'required_evidence')
    write_json_atomic(published, pending)
    return published


def compose_operating_pa_group(members: Sequence[Mapping[str, object]], *, pa_format_version: int,
                               source_records: Sequence[Mapping[str, object]]) -> dict[str, Any]:
    """Compose or claim an exact operating group under the caller's Store stage.

    Each member specifies output_name, base_pa, responses, and the target
    voltage vector. Source bytes are verified and OS-held during composition;
    existing Store claims live through the parent stage and its publication.
    """
    from msplatform.adapters.simion import standalone_pa_composition as composer
    from msplatform.io.file_identity import guarded_file_identity
    from msplatform.execution.owner import current_managed_native_store
    scope = current_managed_native_store()
    if scope is None:
        raise ValueError('operating PA composition requires the existing managed Store scope')
    if isinstance(members, (str, bytes)) or not isinstance(members, Sequence) or not members:
        raise ValueError('operating PA members are required')
    expected_fields = {'output_name', 'base_pa', 'responses', 'target_voltage_vector_v'}
    if any(not isinstance(row, Mapping) or set(row) != expected_fields for row in members):
        raise ValueError('operating PA member input fields differ')
    descriptions = [_identity.operating_pa_member_identity(str(row['output_name']), row['base_pa'],
                    row['responses'], row['target_voltage_vector_v']) for row in members]
    identity = _identity.linear_basis_operating_pa_group_identity(descriptions, pa_format_version=pa_format_version,
                                                         implementation_path=Path(composer.__file__))
    key = _identity.canonical_operating_pa_cache_key(identity)
    from msplatform.io.manifest_records import verify_record
    if isinstance(source_records, (str, bytes)) or not isinstance(source_records, Sequence):
        raise ValueError('manifest-bound source records are required')
    source_by_path = {}
    for row in source_records:
        if not isinstance(row, Mapping):
            raise ValueError('manifest-bound source record is invalid')
        verify_record('operating PA bound source', dict(row))
        path = Path(row['path']).resolve(strict=True)
        identity_pair = (row['bytes'], str(row['sha256']).upper())
        if path in source_by_path and source_by_path[path] != identity_pair:
            raise ValueError('operating PA source records conflict')
        source_by_path[path] = identity_pair
    expected_sources = {}
    for member, description in zip(members, descriptions, strict=True):
        expected_sources[Path(member['base_pa']).resolve()] = (description['base_pa']['bytes'], description['base_pa']['sha256'])
        for source, bound in zip(member['responses'], description['responses'], strict=True):
            expected_sources[Path(source['path']).resolve()] = (bound['content']['bytes'], bound['content']['sha256'])
    if source_by_path != expected_sources:
        raise ValueError('operating PA inputs do not match their manifest-bound source records')
    store, lifetime = scope['store'], scope['lifetime']
    with ExitStack() as source_guards:
        for member, description in zip(members, descriptions, strict=True):
            source_guards.enter_context(guarded_file_identity(Path(member['base_pa']),
                expected_bytes=description['base_pa']['bytes'], expected_sha256=description['base_pa']['sha256']))
            for source, bound in zip(member['responses'], description['responses'], strict=True):
                source_guards.enter_context(guarded_file_identity(Path(source['path']),
                    expected_bytes=bound['content']['bytes'], expected_sha256=bound['content']['sha256']))
        candidate = lifetime.enter_context(store.claim_or_produce('simion-operating-group-v2:' + key))
        if candidate is not None:
            asset_id, directory = candidate
            metadata = directory/'operating_identity.json'
            try:
                valid = json.loads(metadata.read_text(encoding='utf8')) == identity
                valid = valid and all((directory/name).is_file() for name in _identity._filenames(identity))
            except (OSError, ValueError):
                valid = False
            if not valid:
                raise ValueError('Sealed operating PA identity or members differ')
            token, protected = lifetime.enter_context(store.claim_token(asset_id))
            if protected != directory:
                raise ValueError('operating PA Store claim differs')
            scope['produced'].append(asset_id)
            return dict(cache_key=key, cache_disposition='hit', asset_id=asset_id,
                        claim_id=token, directory=str(directory), identity=identity)
        work = store.new_work()
        try:
            for member in members:
                responses = [(Path(row['path']), float(row['applied_voltage_delta_v']) /
                              float(row['basis_normalization_v'])) for row in member['responses']]
                composer.compose_standalone_pa(Path(member['base_pa']), work/str(member['output_name']), responses)
                scope['account'](work)
            (work/'operating_identity.json').write_text(json.dumps(identity, sort_keys=True, allow_nan=False)+'\n', encoding='utf8')
            scope['account'](work)
            asset_id, directory = lifetime.enter_context(store.put_asset_claimed(
                'simion_operating_group', 'simion-operating-group-v2:' + key, work))
            token, protected = lifetime.enter_context(store.claim_token(asset_id))
            if protected != directory:
                raise ValueError('operating PA Store claim differs')
            scope['produced'].append(asset_id)
            return dict(cache_key=key, cache_disposition='miss', asset_id=asset_id,
                        claim_id=token, directory=str(directory), identity=identity)
        except BaseException:
            if work.exists():
                store.discard_work(work)
            raise
