"""Private argv transport for the managed PA worker; Store operations only."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
from typing import Any, Sequence
from msplatform.adapters.simion import pa_identity as _identity
from msplatform.adapters.simion import pa_family_records as _records

from msplatform.applications import pa_family_store as _store


def _cli_identity(path: Path) -> dict[str, Any]:
    """Read one caller-owned cache identity without adding device semantics."""
    try:
        value = json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, json.JSONDecodeError) as exc:
        raise _identity.PAFamilyCacheError(f'PA cache identity JSON is unreadable: {path}') from exc
    return _identity._canonical_identity(value)

def _cli_filenames(value: str) -> tuple[str, ...]:
    """Parse an explicit direct-file inventory for the command-line adapter."""
    return _records._family_names(value.split(','))

def _store_publication_document(result: _records.StoreCachePublication) -> dict[str, Any]:
    return {'disposition': result.disposition.value, 'cache_key': result.cache_key, 'store_key': result.store_key, 'generation_sha256': result.generation_sha256, 'generation_directory': str(result.generation_directory), 'asset_id': result.asset_id, 'files': result.manifest['files']}

def _runtime_source(arguments: Sequence[str]) -> int:
    """Validate and hold the exact PA source selected by the native runtime."""
    import json,stat,sys
    from contextlib import ExitStack
    from pathlib import Path
    from msplatform.io.file_identity import file_sha256_unbuffered
    from msplatform.io.manifest_records import verify_record
    from msplatform.applications.pa_family_store import select_store_pa_producer_transaction
    from msplatform.adapters.simion.pa_family_records import validate_store_pa_family_cache
    from msplatform.adapters.simion.pa_family_records import read_pa_transaction_metadata
    from msplatform.storage import ArtifactStore
    from msplatform.adapters.simion.standalone_pa_response_set import validate_standalone_pa_response_set
    argv = ['', *arguments]
    p=Path(argv[1]).resolve(); receipt=argv[2]; raw_name=argv[3]
    ids=tuple(int(value) for value in argv[4].split(','))
    root=Path(argv[11])
    if not (root.is_absolute() and (root / '.msplatform-store').is_file()):
        raise ValueError('runtime requires an explicit existing Store')
    private_descriptor=Path(argv[13]) if len(argv)>13 and argv[13] else None
    store=None if private_descriptor else ArtifactStore(root)
    ownership=ExitStack()
    transaction_record=None
    if argv[7]=='Transaction':
        session=json.loads(Path(argv[10]).read_text(encoding='utf-8-sig'))
        if not (session['role'] == 'store_native_stage_capacity' and session['status'] == 'active'):
            raise ValueError('Store transaction run protection is inactive')
        if not (Path(session['artifact_root']).resolve() == root.resolve()):
            raise ValueError('Store transaction session belongs to another Store')
        producer=Path(argv[9]).resolve(strict=True); run=producer.parent
        config=json.loads(producer.read_text(encoding='utf-8-sig'))
        if not (producer.name == 'run_config.json' and run.is_relative_to(root.resolve())):
            raise ValueError('Store transaction producer is outside its stage owner')
        if not (config['run_id'] == run.name and session['owner'] == 'store-native:' + config['run_id']):
            raise ValueError('Store transaction producer run identity differs')
        if private_descriptor:
            candidate=json.loads(p.read_text(encoding='utf-8-sig'))
            asset,directory=_store.resolve_private_pa_builder(private_descriptor,root,candidate['identity'],tuple(candidate['filenames']))
            if not (directory / 'transaction.json' == p and asset == candidate['owner']):
                raise ValueError('private builder descriptor differs')
            key=candidate['cache_key']
            m=read_pa_transaction_metadata(p,cache_key=key,identity=candidate['identity'],filenames=candidate['filenames'])
        else:
            with store._db() as db:
                if not (db.execute('SELECT id FROM reservations WHERE id=?', (session['lease_id'],)).fetchone()):
                    raise ValueError('Store transaction reservation is inactive')
            key,m=select_store_pa_producer_transaction(store,p)
        if not (key == argv[5] and m['owner'] == argv[8]):
            raise ValueError('transaction producer differs')
        if not (m['status'] in {'building', 'prepared'} and m['files'] and (m['inventory_sha256'] == argv[6])):
            raise ValueError('transaction inventory differs')
        transaction_record={'path':str(p),'inventory_sha256':m['inventory_sha256'],
            'owner':m['owner'],'producer':{'run_config_path':str(producer)}}
        generation=p.parent/'generation'
        if m.get('generation_sha256') and generation.is_dir():
            candidate=validate_store_pa_family_cache(generation,identity=m['identity'],
                expected_filenames=m['filenames'],verify_payload=False)
            if not (candidate['generation_sha256'] == m['generation_sha256'] and candidate['files'] == m['files']):
                raise ValueError('private generation identity differs')
            p=generation
        else:
            p=p.parent/'payload'
        for record in m['files']:
            member=p/record['name']
            if not (not member.is_symlink() and member.is_file() and (member.stat().st_size == record['bytes'])):
                raise ValueError('transaction member metadata differs')
            if not (not member.stat().st_mode & stat.S_IWRITE):
                raise ValueError('transaction member is not sealed read-only')
    else:
        candidate=json.loads((p/'cache_manifest.json').read_text(encoding='utf-8-sig'))
        if not (candidate.get('schema_version') == 3):
            raise ValueError('historical flat PA generations cannot supply a current runtime')
        if not (p.is_relative_to(store.root)):
            raise ValueError('published response belongs to another Store')
        relative=p.parent.relative_to(store.root).as_posix()
        with store._db() as db:
            row=db.execute("SELECT id,records FROM assets WHERE path=? AND state='ready'",(relative,)).fetchone()
        if not (row is not None):
            raise ValueError('published response has no ready Store owner')
        asset=ownership.enter_context(store.claim(row[0]))
        if not ((asset / 'generation').resolve() == p):
            raise ValueError('published response is not the selected Store generation')
        stored=json.loads(row[1])
        bound=stored['generation/cache_manifest.json']
        verify_record('Store PA generation manifest',dict(bound,path=str(p/'cache_manifest.json')))
        m=validate_store_pa_family_cache(p,identity=candidate['identity'],expected_filenames=candidate['filenames'],verify_payload=False)
        if not (m['cache_key'] == argv[5] and m['generation_sha256'] == argv[6]):
            raise ValueError('sealed generation identity differs')
    receipt_record=next((item for item in m['files'] if item['name']==receipt),None)
    if not (receipt_record is not None):
        raise ValueError('standalone response receipt is absent from the sealed generation')
    receipt_path=p/receipt
    if not (receipt_path.stat().st_size == receipt_record['bytes'] and file_sha256_unbuffered(receipt_path) == receipt_record['sha256']):
        raise ValueError('standalone response receipt bytes differ from the sealed inventory')
    records=validate_standalone_pa_response_set(p,m,receipt,expected_response_ids=ids,inventory_is_verified=True)
    raw=next((item for item in m['files'] if item['name']==raw_name),None)
    if not (raw is not None):
        raise ValueError('raw member is absent from the sealed generation')
    print(json.dumps({'source_directory':str(p),'source_transaction':transaction_record,
        'cache_key':m['cache_key'],'generation_sha256':m['generation_sha256'],
        'raw':raw,'responses':[vars(item) for item in records]}),flush=True)
    if argv[12]=='hold':
        sys.stdin.readline()
    ownership.close()
    return 0


def main(arguments: Sequence[str] | None = None) -> int:
    from msplatform.storage import ArtifactStore
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--action', choices=('runtime-source', 'store-probe', 'store-publish', 'store-materialize', 'store-advance', 'store-resolve-generation', 'store-transaction-info', 'store-recover', 'store-collect', 'run-coarse-raw', 'run-corridor-qualification', 'run-response-bank'), required=True)
    parser.add_argument('--store-root', type=Path, required=True)
    parser.add_argument('--runtime-source-arguments', nargs=13)
    parser.add_argument('--workspace-root', type=Path)
    parser.add_argument('--artifact-root', type=Path)
    parser.add_argument('--python-exe', type=Path)
    parser.add_argument('--powershell-exe', type=Path)
    parser.add_argument('--host-state-path', type=Path)
    parser.add_argument('--policy-path', type=Path)
    parser.add_argument('--execution-root', type=Path)
    parser.add_argument('--entry-script', type=Path)
    parser.add_argument('--accelerator-contract', type=Path)
    parser.add_argument('--accelerator-profile-id')
    parser.add_argument('--run-id')
    parser.add_argument('--simion-exe', type=Path)
    parser.add_argument('--contract', type=Path)
    parser.add_argument('--action-request', type=Path)
    parser.add_argument('--cache-key')
    parser.add_argument('--generation-sha256')
    parser.add_argument('--identity', type=Path)
    parser.add_argument('--filenames')
    parser.add_argument('--source-directory', type=Path)
    parser.add_argument('--destination-directory', type=Path)
    parser.add_argument('--verification-evidence', type=Path)
    parser.add_argument('--response-receipt', type=Path)
    parser.add_argument('--member-recovery', type=Path)
    parser.add_argument('--retained-inventory-recovery', type=Path)
    parser.add_argument('--publication-metadata-correction', type=Path)
    parser.add_argument('--pin-reason')
    parser.add_argument('--private-builder-descriptor', type=Path)
    parser.add_argument('--target-bytes', type=int, default=0)
    args = parser.parse_args(arguments)
    if args.action == 'runtime-source':
        if args.runtime_source_arguments is None:
            parser.error('runtime-source requires its exact source arguments')
        if Path(args.runtime_source_arguments[10]).resolve() != args.store_root.resolve():
            parser.error('runtime-source Store root differs')
        return _runtime_source(args.runtime_source_arguments)
    if args.runtime_source_arguments is not None:
        parser.error('runtime-source arguments require runtime-source action')
    if args.private_builder_descriptor and args.action != 'store-advance':
        parser.error('private builder descriptor only applies to store-advance')
    if args.action in {'run-corridor-qualification', 'run-response-bank'} and args.entry_script is not None:
        parser.error('managed corridor actions use their installed application entry only')
    store = None if args.private_builder_descriptor else ArtifactStore(args.store_root)
    if args.action == 'run-coarse-raw':
        from msplatform.applications import native_pa_stages as _stages
        required = {'workspace_root': args.workspace_root, 'artifact_root': args.artifact_root, 'python_exe': args.python_exe, 'powershell_exe': args.powershell_exe, 'host_state_path': args.host_state_path, 'policy_path': args.policy_path, 'execution_root': args.execution_root, 'entry_script': args.entry_script, 'accelerator_contract': args.accelerator_contract, 'accelerator_profile_id': args.accelerator_profile_id, 'run_id': args.run_id, 'simion_exe': args.simion_exe, 'contract': args.contract}
        missing = [name for name, value in required.items() if value is None]
        if missing:
            parser.error('run-coarse-raw requires ' + ', '.join(missing))
        document = _stages.run_store_coarse_raw(store=store, workspace=args.workspace_root, python_executable=args.python_exe, powershell_executable=args.powershell_exe, host_state_path=args.host_state_path, policy_path=args.policy_path, execution_root=args.execution_root, script=args.entry_script, accelerator_contract=args.accelerator_contract, accelerator_profile_id=args.accelerator_profile_id, run_id=args.run_id, simion=args.simion_exe, store_root=args.store_root, artifact_root=args.artifact_root, contract=args.contract)
    elif args.action in {'run-corridor-qualification', 'run-response-bank'}:
        from msplatform.applications import native_pa_stages as _stages
        required = [args.workspace_root, args.python_exe, args.powershell_exe, args.host_state_path, args.policy_path, args.execution_root, args.action_request]
        if any((value is None for value in required)):
            parser.error('managed corridor action requires its complete execution context and request')
        document = _stages.run_store_corridor_action(store=store, kind='native_corridor_pa_family_qualification' if args.action == 'run-corridor-qualification' else 'native_corridor_detached_response_bank', request_path=args.action_request, workspace=args.workspace_root, python_executable=args.python_exe, powershell_executable=args.powershell_exe, host_state_path=args.host_state_path, policy_path=args.policy_path, execution_root=args.execution_root)
    elif args.action == 'store-transaction-info':
        if args.cache_key is None:
            parser.error('transaction info requires cache key')
        path, transaction = _store.read_store_pa_family_transaction_by_key(store, args.cache_key)
        document = {'transaction_path': str(path), 'transaction_directory': str(path.parent), 'transaction': transaction}
    elif args.action == 'store-resolve-generation':
        if args.cache_key is None or args.generation_sha256 is None:
            parser.error('generation resolution requires cache key and generation SHA-256')
        asset_id, directory, manifest = _store.resolve_store_pa_family_generation(store, args.cache_key, args.generation_sha256)
        document = {'asset_id': asset_id, 'generation_directory': str(directory), 'manifest_path': str(directory / _records.MANIFEST_NAME), 'files': manifest['files']}
    elif args.action == 'store-recover':
        document = {'recovered': store.recover_publications()}
    elif args.action == 'store-collect':
        document = store.collect(args.target_bytes)
    else:
        if args.identity is None or args.filenames is None:
            parser.error('Store cache operation requires identity and filenames')
        identity = _cli_identity(args.identity)
        filenames = _cli_filenames(args.filenames)
        if args.action == 'store-probe':
            result = _store.probe_store_pa_family_cache(store, identity, filenames)
            generation_sha256 = None
            if result.disposition is _records.CacheDisposition.HIT:
                generation_sha256 = _records.validate_store_pa_family_cache(result.generation_directory, identity=identity, expected_filenames=filenames)['generation_sha256']
            document = {'disposition': result.disposition.value, 'cache_key': result.cache_key, 'store_key': _records.pa_family_store_key(identity, filenames), 'generation_sha256': generation_sha256, 'generation_directory': str(result.generation_directory) if result.generation_directory else None, 'detail': result.detail}
        elif args.action == 'store-advance':
            evidence = json.loads(args.verification_evidence.read_text(encoding='utf-8-sig')) if args.verification_evidence else None
            receipt = json.loads(args.response_receipt.read_text(encoding='utf-8-sig')) if args.response_receipt else None
            recovery = json.loads(args.member_recovery.read_text(encoding='utf-8-sig')) if args.member_recovery else None
            retained = json.loads(args.retained_inventory_recovery.read_text(encoding='utf-8-sig')) if args.retained_inventory_recovery else None
            correction = json.loads(args.publication_metadata_correction.read_text(encoding='utf-8-sig')) if args.publication_metadata_correction else None
            if args.private_builder_descriptor:
                if correction is not None:
                    parser.error('private builder cannot correct a published generation')
                asset_id, directory = _store.resolve_private_pa_builder(args.private_builder_descriptor, args.store_root, identity, filenames)
                result = _store.advance_private_pa_family(directory, asset_id, identity, filenames,
                    verification_evidence=evidence, response_receipt=receipt, member_recovery=recovery,
                    retained_inventory_recovery=retained, published_pin_reason=args.pin_reason)
            else:
                result = _store.advance_store_pa_family_transaction(store, identity, filenames, verification_evidence=evidence, response_receipt=receipt, member_recovery=recovery, retained_inventory_recovery=retained, publication_metadata_correction=correction, published_pin_reason=args.pin_reason)
            document = {'cache_key': result.cache_key, 'status': result.status, 'action_required': result.action_required, 'owner': json.loads((result.transaction_directory / _records.TRANSACTION_NAME).read_text(encoding='utf-8-sig'))['owner'], 'transaction_directory': str(result.transaction_directory), 'build_directory': str(result.build_directory), 'scratch_directory': str(result.scratch_directory), 'inventory_sha256': result.inventory_sha256, 'generation_sha256': result.generation_sha256, 'generation_directory': str(result.generation_directory) if result.generation_directory else None, 'missing_files': list(result.missing_files), 'publication_metadata_correction_receipt': str(result.publication_metadata_correction_receipt) if result.publication_metadata_correction_receipt else None}
        elif args.action == 'store-publish':
            if args.source_directory is None or args.verification_evidence is None:
                parser.error('Store publication requires source and native reopen evidence')
            result = _store.publish_store_pa_family_cache(store, identity, args.source_directory, filenames, args.verification_evidence, pin_reason=args.pin_reason)
            document = _store_publication_document(result)
        else:
            if args.destination_directory is None:
                parser.error('Store materialization requires a destination')
            result = _store.materialize_store_pa_family_cache(store, identity, filenames, args.destination_directory)
            document = {'disposition': 'materialized', 'cache_key': _identity.canonical_pa_family_cache_key(identity), 'generation_directory': str(result.source_generation_directory), 'destination_directory': str(result.destination_directory), 'files': list(result.files)}
    print(json.dumps(document, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
