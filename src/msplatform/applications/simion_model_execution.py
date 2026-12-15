"""Prepare owned SIMION models and explicitly reopen an unsolved model for viewing."""
from __future__ import annotations

from functools import partial
import inspect
import json
import os
from pathlib import Path
from typing import Any, Callable, Mapping

from msplatform.io.manifest_records import file_record, verify_record
from msplatform.execution.run_session import RunSession
from .simion import open_prepared_model
from msplatform.applications.field_admission import load_field_model
from msplatform.results.artifacts import OpenedArtifact, open_artifact
from msplatform.io.manifest_records import freeze_file
from msplatform.adapters.simion.prepared_model import require_prepared_model
from msplatform.adapters.simion.native_plans import plan_model_preparation
from msplatform.adapters.simion.model_execution import (
    validate_model_clock, _require_materializer, native_model_assets,
    model_preparation_sources, model_operation_arguments, require_model_operation_outputs,
    model_output_label, model_materialization_label, model_seed_placeholder_count,
)


def execute_simion_open_model(session: RunSession, *, model_reference: Any, prepare_view: Callable,
                              preparer_record: Mapping[str, Any], limits: Mapping[str, Any]) -> dict:
    """Prepare and verify a new owned view, then await the explicit GUI exit.

    The API binds the actual model preparation callback in this application.
    The same owner protects the source and records the native operations.
    """
    if session.expected_operation_ids != ('materialize_geometry', 'build_model', 'verify_model', 'view_model'):
        raise ValueError('SIMION viewer requires exactly its original four-operation graph')
    if not callable(prepare_view):
        raise ValueError('SIMION view requires the actual model preparation callback')
    verify_record('SIMION view preparer', dict(preparer_record))
    function = prepare_view.func if isinstance(prepare_view, partial) else prepare_view
    source = inspect.getsourcefile(inspect.unwrap(function))
    if source is None or Path(source).resolve() != Path(preparer_record['path']).resolve():
        raise ValueError('SIMION view preparation callback identity differs')
    session.add_input('simion_view_preparer', dict(preparer_record))
    view = prepare_view(session, model_reference=model_reference)
    if tuple(row['operation_id'] for row in session.operations) != ('materialize_geometry', 'build_model', 'verify_model'):
        raise ValueError('SIMION view preparation differs from the actual three-operation prefix')
    executable = session.context.tools.get('simion')
    if executable is None:
        raise ValueError('SIMION view requires its explicit configured executable')
    viewed = open_prepared_model(session, view=view, executable=executable, limits=limits)
    result = view['action_result']
    result['summary'] = dict(result['summary'], application='simion', gui_calls=1,
        gui_geometry_acceptance='not_inferred_from_process_exit', original_iob_bytes_preserved=False,
        view_container='rebuilt_from_same_raw_geometry_and_drive', lifecycle='application_exit')
    result['output_paths'] = [*result['output_paths'], viewed['receipt_path']]
    result['required_output_paths'] = [*result['required_output_paths'], viewed['receipt_path']]
    # Do not republish a PreparedModel with unchanged old metadata while hiding
    # its new GUI lifecycle. This action publishes viewing evidence only.
    result['manifest_extra_fields'] = {}
    session.add_input('simion_view_action_source', file_record(Path(__file__).resolve(), 'required_evidence'))
    return result


def _protected_source(session: RunSession, manifest: Mapping[str, Any], *, required_paths=()) -> None:
    """Hold a Store or exact historical source through the native stage lifetime."""
    from msplatform.execution.owner import current_managed_native_store
    store_scope = current_managed_native_store()
    if store_scope is None:
        raise ValueError('model source protection requires the managed native Store scope')
    from msplatform.io.file_identity import guarded_file_identity
    from msplatform.io.manifest_records import record_path, require_completed_terminal_publication, validate_file_record

    store = store_scope['store']
    manifest = validate_file_record(manifest, 'managed source manifest')
    verify_record('managed source manifest', dict(manifest))
    manifest_path = record_path(manifest).resolve(strict=True)
    require_completed_terminal_publication(manifest_path)
    if manifest_path.is_relative_to(store.root / 'assets' / 'native_stage'):
        parts = manifest_path.relative_to(store.root).parts
        if len(parts) < 6 or parts[:2] != ('assets', 'native_stage') or parts[4] != 'runs':
            raise ValueError('managed Store source identity differs')
        asset_id = store.asset_id_at_path(Path(*parts[:4]))
        if asset_id is None:
            raise ValueError('managed source has no registered Store asset')
        asset_root = store_scope['lifetime'].enter_context(store.claim_verified(asset_id))
        if asset_root != store.root.joinpath(*parts[:4]):
            raise ValueError('managed Store source owner differs')
    elif manifest_path.name != 'run_manifest.json':
        raise ValueError('historical model source requires a run manifest')
    store_scope['lifetime'].enter_context(guarded_file_identity(manifest_path,
        expected_bytes=manifest['bytes'], expected_sha256=manifest['sha256']))
    document = json.loads(manifest_path.read_text(encoding='utf-8-sig'))
    run_root = manifest_path.parent
    config_record = validate_file_record(document.get('run_config'), 'managed source run config')
    config_path = record_path(config_record, base_dir=run_root).resolve(strict=True)
    if config_path != run_root / 'run_config.json':
        raise ValueError('managed source run config path differs')
    verify_record('managed source run config', config_record, base_dir=run_root)
    store_scope['lifetime'].enter_context(guarded_file_identity(config_path,
        expected_bytes=config_record['bytes'], expected_sha256=config_record['sha256']))
    config = json.loads(config_path.read_text(encoding='utf-8-sig'))
    if (document.get('role') != 'simulation_run_manifest' or document.get('run_id') != run_root.name
            or config.get('run_id') != document.get('run_id') or config.get('project') != document.get('project')
            or config.get('mode') != document.get('mode')):
        raise ValueError('managed source owner identity differs')
    bound = [*document.get('inputs', {}).values(), *document.get('outputs', [])]
    records_by_path = {}
    for record in bound:
        if isinstance(record, Mapping):
            path = record_path(record, base_dir=run_root).resolve()
            records_by_path.setdefault(path, []).append(record)
    for required in map(Path, required_paths):
        selected = required.resolve(strict=True)
        records = records_by_path.get(selected, [])
        if len(records) != 1:
            raise ValueError('managed source member is not uniquely bound by its manifest')
        record = validate_file_record(records[0], 'managed source member')
        verify_record('managed source member', record, base_dir=run_root)
        store_scope['lifetime'].enter_context(guarded_file_identity(selected,
            expected_bytes=record['bytes'], expected_sha256=record['sha256']))


def _protect_model_geometry(session, geometry, *, required_paths=()):
    """Bind a Store geometry product through the native stage lifetime."""
    from msplatform.execution.owner import current_managed_native_store
    scope = current_managed_native_store()
    if scope is None:
        raise ValueError('model geometry requires the managed native Store scope')
    from msplatform.applications.simion_source_admission import guard_simion_native_source
    guarded = scope['lifetime'].enter_context(guard_simion_native_source(geometry.reference,
        expected_kind='geometry_artifact', expected_artifact_root=session.context.workspace / 'artifacts',
        artifact_store=scope['store']))
    bound = {Path(path).resolve() for path in guarded.data_locations.values()}
    if any(Path(path).resolve() not in bound for path in required_paths):
        raise ValueError('model geometry member is not bound by its protected product')


def execute_model(session: RunSession, *, model, geometry_reference: Mapping[str, Any],
                  clock_authority_reference: Mapping[str, Any],
                  seed_record: Mapping[str, Any], limits: Mapping[str, Any],
                  materialize_geometry: Callable | None, materializer_record: Mapping[str, Any] | None,
                  allow_asynchronous_io: bool | None = None, provider_source_records: Mapping[str, Mapping[str, Any]] | None = None) -> dict[str, Any]:
    """Save/reopen an unsolved model; transport and source closure stay explicit.

    materialize_geometry(copies, *, session, operation_id) returns actual copied
    file records after its one admitted ``materialize_geometry`` process exits.
    It must use the shared native-payload transport with source guards. This
    method neither supplies a fallback nor treats a no-op callback as success.
    """
    _require_materializer(materialize_geometry, materializer_record)
    from msplatform.execution.owner import current_managed_native_store
    if current_managed_native_store() is None:
        raise ValueError('model execution requires the managed native Store scope')
    if session.expected_operation_ids != ('materialize_geometry', 'build_model', 'verify_model'):
        raise ValueError('model plan differs from the admitted owner operations')
    document = require_prepared_model(model)
    validate_model_clock(document, clock_authority_reference)
    geometry = open_artifact(geometry_reference, expected_kind='geometry_artifact')
    metadata = geometry.metadata
    if (metadata.get('backend') != 'simion' or metadata.get('geometry_materialized') is not True
            or metadata.get('field_status') != 'not_solved' or metadata.get('source_status') != 'not_requested'):
        raise ValueError('prepared model requires the published unsolved source-independent SIMION geometry profile')
    manifest_record = geometry.reference['manifest']
    _protect_model_geometry(session, geometry)
    compiled_path = geometry.data_path('compiled_geometry')
    if json.loads(compiled_path.read_text(encoding='utf-8-sig')) != document['geometry']:
        raise ValueError('model scientific geometry differs from the published native geometry')
    assets = native_model_assets(document,native_assets=geometry.metadata.get('native_assets'),
        data_records=geometry.data_records,data_path=geometry.data_path)
    _protect_model_geometry(session, geometry, required_paths=[compiled_path,
        *(row['raw_record']['path'] for row in assets.values()),
        *(record['path'] for row in assets.values() for record in row['surface_records']),
        *(row['witness_record']['path'] for row in assets.values() if 'witness_record' in row),
        *(row['state_record']['path'] for row in assets.values() if 'state_record' in row)])
    return _execute_model_preparation(session, model=model, assets=assets, source_manifest_record=manifest_record,
        clock_authority_reference=clock_authority_reference, seed_record=seed_record, limits=limits,
        materialize_geometry=materialize_geometry, materializer_record=materializer_record,
        allow_asynchronous_io=allow_asynchronous_io, provider_source_records=provider_source_records)


def _execute_model_preparation(session: RunSession, *, model, assets: Mapping[str, dict],
        source_manifest_record: Mapping[str, Any], clock_authority_reference: Mapping[str, Any],
        seed_record: Mapping[str, Any], limits: Mapping[str, Any], materialize_geometry: Callable,
        materializer_record: Mapping[str, Any], allow_asynchronous_io: bool | None = None,
        provider_source_records: Mapping[str, Mapping[str, Any]] | None = None) -> dict[str, Any]:
    """One raw model materialization body for prepare-model and explicit GUI views.

    Callers own their distinct published source-kind and scientific validation.
    This body never finalizes the outer run or opens a GUI.
    """
    admitted = session.expected_operation_ids
    if admitted not in {('materialize_geometry', 'build_model', 'verify_model'),
                        ('materialize_geometry', 'build_model', 'verify_model', 'view_model')}:
        raise ValueError('model preparation requires exactly its three operations or the explicit four-operation view')
    document = require_prepared_model(model)
    clock_relative = validate_model_clock(document, clock_authority_reference)
    manifest_record = dict(source_manifest_record)
    source_members = {}
    for domain, row in assets.items():
        for label, record in [('raw_geometry', row['raw_record']),
                *(('fractional_surface', record) for record in row['surface_records']),
                *([('surface_witnesses', row['witness_record'])] if 'witness_record' in row else []),
                *([('surface_state', row['state_record'])] if 'state_record' in row else [])]:
            identity = (Path(record['path']).resolve(), record['bytes'], str(record['sha256']).upper())
            if identity in source_members:
                raise ValueError('published geometry member binding is ambiguous across domains')
            source_members[identity] = (domain, label)
    frozen = session.input_dir / 'native_sources'
    provider_paths={}
    if document['geometry']['frontend_geometry'].get('role')=='simion_neutral_multi_domain_collision_geometry':
        from msplatform.applications.simion_operations import multi_domain_source_paths
        from msplatform.adapters.simion.prepared_model import model_geometry
        provider_paths=multi_domain_source_paths(model_geometry(model))
        if not isinstance(provider_source_records,Mapping) or set(provider_source_records)!=set(provider_paths):raise ValueError('multi-domain model source closure differs')
        for name,path in provider_paths.items():
            record=provider_source_records[name];verify_record('model provider source',dict(record))
            if Path(record['path']).resolve()!=path.resolve():raise ValueError('model provider source path differs')
    elif provider_source_records:raise ValueError('unexpected model provider source records')
    from msplatform.adapters.simion.prepared_model import model_geometry
    from msplatform.applications.simion_operations import admit_published_neutral_layout
    plan = plan_model_preparation(model, geometry_assets=assets, run_directory=session.run_dir,
        seed_record=seed_record, native_path_resource=frozen/'native_run_path.lua',
        canonical_neutral_layout=admit_published_neutral_layout(model_geometry(model)))
    if tuple(row['operation_id'] for row in plan.operations) != admitted[:3]:
        raise ValueError('model plan differs from the admitted owner operations')

    def owned(path: str | Path, role: str) -> Path:
        value = Path(path)
        if not value.is_absolute() or not session.canonical_path(value).is_relative_to(session.artifact_run_dir):
            raise ValueError('model destination escapes the admitted run')
        session.declare_file(value, role)
        return value

    from msplatform.adapters.simion.lua_serialization import bind_native_wire_paths
    from msplatform.adapters.simion.surface_wire import write_private_surface_wire

    sources = model_preparation_sources(document)
    from msplatform.adapters.simion import model_execution as technical_model
    sources['simion_model_execution.py'] = Path(__file__).resolve(strict=True)
    sources['model_execution.py'] = Path(technical_model.__file__).resolve(strict=True)
    model_path = owned(session.input_dir/'compiled_model.json', 'required_evidence')
    provenance = owned(session.input_dir/'geometry_source_manifest.json', 'required_evidence')
    callback_source = owned(session.input_dir/'geometry_materializer_source.py', 'required_evidence')
    clock_root = session.input_dir/'clock'
    clock_contract = owned(clock_root/'clock_authority.json', 'required_evidence')
    clock_epoch = owned(clock_root/clock_relative, 'required_evidence')
    if session.canonical_path(clock_epoch) == session.canonical_path(clock_contract):
        raise ValueError('model clock contract and epoch destinations collide')
    all_destinations = [model_path, provenance, callback_source, clock_contract, clock_epoch,
        *(owned(path, 'required_evidence') for path in plan.materializations),
        *(owned(row['destination'], 'required_evidence' if index == 0 or str(row['destination']).endswith(('_surface.parquet', '_surface_state.json')) else 'solver_native_binary')
          for index, row in enumerate(plan.input_copies)),
        *(owned(path, 'required_evidence' if str(path).endswith(('.txt', '.fly2', '_surface.parquet', '_surface_state.json')) else 'solver_native_binary') for path in plan.declared_outputs),
        *(owned(frozen/name, 'required_evidence') for name in sources)]
    # Copied raw files are also declared outputs; this is deliberate, not an
    # authorization to overwrite an already existing destination.
    if any(path.exists() for path in all_destinations):
        raise FileExistsError('model action refuses existing inputs or outputs')
    for path in all_destinations:
        path.parent.mkdir(parents=True, exist_ok=True)

    def bind(name: str, path: Path, role: str = 'required_evidence') -> dict:
        record = file_record(session.canonical_path(path), role)
        session.add_input(name, record)
        return record

    provider_guards=[]
    for name,path in provider_paths.items():
        original=dict(provider_source_records[name]);target=owned(frozen/('provider_'+name.replace('.','_')+'.py'),'required_evidence')
        if target.exists():raise FileExistsError('model provider source destination exists')
        freeze_file(path,target);copied=bind('model_provider_source_'+name,target)
        if any(original[k]!=copied[k] for k in ('bytes','sha256')):raise ValueError('model provider source copy differs')
        provider_guards.extend((original,copied))
    model_path.write_text(json.dumps(document, ensure_ascii=False, indent=2, allow_nan=False)+'\n', encoding='utf-8', newline='\n')
    records = {'compiled_model': bind('compiled_model', model_path)}
    for label, key, destination in (('clock_authority', 'contract', clock_contract),
                                    ('instrument_epoch', 'authority', clock_epoch)):
        selected = clock_authority_reference[key]
        verify_record('selected model clock '+key, dict(selected))
        actual = freeze_file(Path(selected['path']), destination)
        if (actual['bytes'], str(actual['sha256']).upper()) != (selected['bytes'], str(selected['sha256']).upper()):
            raise ValueError('model clock source changed before freezing: '+key)
        records[label] = bind(label, destination)
    validate_model_clock(document, dict(contract=records['clock_authority'], authority=records['instrument_epoch'],
        data_root=str(clock_root)))
    freeze_file(Path(manifest_record['path']), provenance)
    records['source_manifest'] = bind('geometry_source_manifest', provenance)
    freeze_file(Path(materializer_record['path']), callback_source)
    bind('geometry_materializer_source', callback_source)
    for name, path in sources.items():
        freeze_file(path, frozen/name)
        records['resource_'+name] = bind('model_source_'+name, frozen/name)
        if name in {'simion_model_execution.py','model_execution.py'}:
            original = file_record(path,'required_evidence')
            copied = records['resource_'+name]
            if any(original[key] != copied[key] for key in ('bytes','sha256')):
                raise ValueError('model execution source copy differs')
            provider_guards.extend((original,copied))
    surface_wires = {
        row['destination']: write_private_surface_wire(session, row['source_record'],
            name=Path(row['destination']).with_suffix('.csv').name)
        for row in plan.input_copies if row['destination'].endswith('_surface.parquet')
    }
    provider_guards.extend(file_record(path, 'required_evidence') for path in surface_wires.values())
    for index, (path, content) in enumerate(plan.materializations.items(), 1):
        Path(path).write_text(bind_native_wire_paths(content, surface_wires, field="surface_witnesses"), encoding='utf-8', newline='\n')
        label = model_materialization_label(path)
        records[label] = bind('model_spec_'+str(index), Path(path))
    seed = plan.input_copies[0]
    verify_record('model structural seed', dict(seed['source_record']))
    freeze_file(Path(seed['source_record']['path']), Path(seed['destination']))
    records['structural_seed'] = bind('model_structural_seed', Path(seed['destination']))
    seed_parent = Path(seed['destination']).parent
    count = model_seed_placeholder_count(document,assets)
    for index in range(1, count+1):
        owned(seed_parent/f'iob_seed_placeholder_{index:02d}.pa0', 'solver_native_binary')
    payloads = plan.input_copies[1:]
    result = materialize_geometry(payloads, session=session, operation_id='materialize_geometry')
    operations = [row for row in session.operations if row['operation_id']=='materialize_geometry']
    if (len(operations) != 1 or operations[0]['observation'].get('exit_confirmed') is not True
            or operations[0]['observation'].get('returncode') != 0):
        raise ValueError('geometry materializer did not complete its original admitted process')
    if not isinstance(result, (list, tuple)) or len(result) != len(payloads):
        raise ValueError('geometry materializer omitted declared payloads')
    native_assets = {domain: {} for domain in assets}
    for index, (copy, actual) in enumerate(zip(payloads, result, strict=True), 1):
        path, original = Path(copy['destination']), copy['source_record']
        if (not path.is_file() or path.is_symlink() or os.path.samefile(path, original['path'])
                or actual.get('exists') is not True or path.stat().st_size != original['bytes']
                or Path(actual['path']).resolve() != session.canonical_path(path)
                or (actual.get('bytes'), str(actual.get('sha256', '')).upper()) !=
                   (original['bytes'], str(original['sha256']).upper())):
            raise ValueError('geometry materializer did not produce an independent identity-preserving file')
        # The admitted transport's receipt owns the guarded source/destination
        # byte verification. Do not reread a multi-GB PA three more times here.
        # These are declared owned outputs; the original closed-payload publisher
        # records/verifies them again before binding product data to its outputs.
        identity = (Path(original['path']).resolve(), original['bytes'], str(original['sha256']).upper())
        if identity not in source_members:
            raise ValueError('materialized geometry lacks its exact source member binding')
        domain, label = source_members.pop(identity)
        key = 'geometry_'+str(index)
        records[key] = dict(path=str(session.canonical_path(path)), exists=True,
            bytes=actual['bytes'], sha256=str(actual['sha256']).upper(),
            retention_role='required_evidence' if label in {'surface_witnesses', 'surface_state'} else 'solver_native_binary')
        native_assets[domain][label] = key
    if source_members:
        raise ValueError('materialized geometry omitted a declared native member binding')
    for ordinal, operation in enumerate(plan.operations[1:], 2):
        arguments = model_operation_arguments(operation,sources=sources,frozen_directory=frozen,
            executable=session.context.tools['simion'],allow_asynchronous_io=allow_asynchronous_io)
        session.run_process(operation['operation_id'], executable=session.context.tools['simion'], arguments=arguments,
            role=operation['role'], stage=operation['stage'], limits=limits, immutable_input_records=provider_guards)
        require_model_operation_outputs(operation,(session.log_dir/f'operation_{ordinal:04d}.stdout.log').read_bytes())
    for record in provider_guards:verify_record('model provider source before publication',record)
    for path in plan.declared_outputs:
        name = Path(path).name
        if name.endswith(('.iob', '.txt', '.fly2')):
            label = model_output_label(path)
            records[label] = file_record(session.canonical_path(path),
                'solver_native_binary' if name.endswith('.iob') else 'required_evidence')
    metadata = dict(backend='simion', geometry_materialized=True, drive_configured=True, field_status='not_solved',
        source_status='not_requested', refine_calls=0, fly_calls=0, gui_calls=0,
        particle_format_control='explicit_zero_beam_native_serialization', sampled_particles=0,
        model_identity_sha256=document['model_identity_sha256'], scientific_qualification='not_granted',
        native_assets=native_assets,
        view_profile='raw_geometry_no_program_hook', drive_profile='explicit_saved_model_consumer_readback',
        relocation_qualification='not_assessed', requested_allow_asynchronous_io=allow_asynchronous_io)
    if 'native_frame_id' in document:
        metadata['native_frame_id'] = document['native_frame_id']
    return dict(status='success', summary=metadata, output_paths=list(plan.declared_outputs),
        required_output_paths=list(plan.declared_outputs), retention_preserve_paths=[],
        manifest_extra_fields={'products': {'model': dict(schema_version=1, kind='prepared_model', status='complete',
            metadata=metadata, data=records)}})


def prepare_view(session: RunSession, *, model_reference: Mapping | OpenedArtifact,
                 seed_record: Mapping[str, Any], limits: Mapping[str, Any],
                 materialize_geometry: Callable, materializer_record: Mapping[str, Any],
                 allow_asynchronous_io: bool | None = None) -> dict:
    """Rebuild and cold-verify a viewing IOB, not its PA geometry or fields.

    The model's actual clock/drive and raw/surface closure remain unchanged.
    Only the container refers to this new owned run. The two real native
    operations are declared; no byte-identical original IOB claim is made.
    """
    if session.expected_operation_ids != ('materialize_geometry', 'build_model', 'verify_model', 'view_model'):
        raise ValueError('SIMION model view requires exactly materialize/build/verify/view operations')
    _require_materializer(materialize_geometry, materializer_record)
    from msplatform.execution.owner import current_managed_native_store
    from msplatform.applications.simion_source_admission import guard_simion_native_source
    scope = current_managed_native_store()
    if scope is None:
        raise ValueError('SIMION model viewing requires its active Store owner')
    reference = model_reference.reference if isinstance(model_reference, OpenedArtifact) else model_reference
    guarded = scope['lifetime'].enter_context(guard_simion_native_source(reference,
        expected_kind='prepared_model', expected_artifact_root=session.context.workspace / 'artifacts',
        artifact_store=scope['store']))
    selected = load_field_model(guarded)
    source = selected.artifact
    source_manifest = dict(source.reference['manifest'], path=str(source.manifest_location))
    result = _execute_model_preparation(session, model=selected.model, assets=selected.native_assets,
        source_manifest_record=source_manifest, clock_authority_reference=selected.clock_authority_reference,
        seed_record=seed_record, limits=limits, materialize_geometry=materialize_geometry,
        materializer_record=materializer_record, allow_asynchronous_io=allow_asynchronous_io)
    product = result['manifest_extra_fields']['products']['model']
    records = product['data']
    # This is still the action's unpublished preparation result, not a second
    # artifact registry or permission to bypass the eventual owner publication.
    expected = ('materialize_geometry', 'build_model', 'verify_model')
    actual = [row for row in session.operations if row['operation_id'] in expected]
    if (tuple(row['operation_id'] for row in actual) != expected
            or any(row['observation'].get('exit_confirmed') is not True
                   or row['observation'].get('returncode') != 0 for row in actual)):
        raise ValueError('view preparation lacks its three actual successful operation receipts')
    copied = [records[key] for names in product['metadata']['native_assets'].values() for key in names.values()]
    return dict(action_result=result, source_reference=source.reference,
        model_identity_sha256=selected.model.document['model_identity_sha256'],
        workbench_record=records['workbench'], zero_control_record=records['zero_particle_format_control'],
        native_asset_records=copied, data_records=records, preparation_operations=actual,
        view_profile='raw_geometry_no_program_hook', original_iob_bytes_preserved=False,
        path_policy='new_owned_container_same_raw_geometry_and_drive',
        working_directory=str(Path(records['workbench']['path']).parent))
