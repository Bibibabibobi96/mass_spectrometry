"""Produce RF/OA fractional and static-world fields through the existing run owner."""
from __future__ import annotations

import inspect
import json
from pathlib import Path
from typing import Mapping

from msplatform.io.manifest_records import freeze_file
from msplatform.io.file_identity import file_sha256, guarded_file_identity
from msplatform.io.manifest_records import file_record

from msplatform.adapters.simion.surface_wire import write_private_surface_wire
from msplatform.adapters.simion.prepared_model import model_geometry, require_prepared_model
from msplatform.adapters.simion.model_execution import _clock_reference, _require_materializer
from msplatform.adapters.simion.resources import native_resource_path
from msplatform.adapters.simion.lua_serialization import lua_value


from msplatform.adapters.simion.rf_fields import (_mirror_oa, _field_contract, _domain_labels, plan_rf_fields, rf_spatial_identity, static_world_voltage_vector, static_world_operating_identity, STATIC_WORLD_OPERATING_REPRESENTATION)
from msplatform.applications.field_admission import require_rf_reuse, require_static_world_reuse
from msplatform.adapters.simion import field_binding, field_worker, rf_fields as rf_plan
from msplatform.adapters.simion.field_worker import run_rf_field_lua
from msplatform.applications import field_admission
from msplatform.results import field_solution_product
from msplatform.applications.simion_source_admission import _protect_field_source

def execute_rf_fields(session, *, source, numerics, limits, materialize_geometry, materializer_record,
                      allow_asynchronous_io=None, reuse_fields_reference=None, surface_validator_record=None):
    """Refine fresh raw geometry or audit the protected original fractional family."""
    if model_geometry(source.model).frontend_geometry.get('role') == 'simion_neutral_world_collision_geometry':
        return _execute_static_world_fields(session, source=source, numerics=numerics, limits=limits,
            materialize_geometry=materialize_geometry, materializer_record=materializer_record,
            allow_asynchronous_io=allow_asynchronous_io, reuse_fields_reference=reuse_fields_reference,
            surface_validator_record=surface_validator_record)
    geometry = model_geometry(source.model).frontend_geometry
    mirror = _mirror_oa(geometry)
    if mirror:
        from msplatform.adapters.simion import native_surface_state
        from msplatform.io.manifest_records import verify_record
        actual = file_record(Path(native_surface_state.__file__).resolve(), 'required_evidence')
        if surface_validator_record is None or any(actual[k] != surface_validator_record[k] for k in ('path','bytes','sha256')):
            raise ValueError('mirror OA surface validator source differs')
        verify_record('mirror OA surface validator', dict(surface_validator_record))
    elif surface_validator_record is not None:
        raise ValueError("unexpected static surface validator record")
    from msplatform.adapters.simion.assembly_fields import _copy_records
    _require_materializer(materialize_geometry, materializer_record)
    graph = plan_rf_fields(source.model, numerics=numerics, reuse_fields_reference=reuse_fields_reference)
    if (tuple(graph['expected_operation_ids']) != session.expected_operation_ids
            or dict(session.operation_dependencies) != graph['operation_dependencies']):
        raise ValueError('RF field graph differs from its admitted owner operations')
    if type(limits.get('reserved_run_payload_bytes')) is not int or limits['reserved_run_payload_bytes'] < 0:
        raise ValueError('RF fields require explicit reserved_run_payload_bytes')
    if allow_asynchronous_io is not None and type(allow_asynchronous_io) is not bool:
        raise TypeError('RF asynchronous I/O control must be boolean or None')
    _protect_field_source(session, source.artifact, required_paths=[
        record['path'] for row in source.native_assets.values()
        for record in [row['raw_record'], *row['surface_records'], row['witness_record'], *([row['state_record']] if 'state_record' in row else [])]])
    document = require_prepared_model(source.model)
    geometry = model_geometry(source.model).frontend_geometry
    records = {}
    def small(name, path, *, source_path=None, value=None, text=None):
        path = session.declare_file(path, 'required_evidence')
        if path.exists():
            raise FileExistsError('RF fields refuse an existing input or output: '+str(path))
        path.parent.mkdir(parents=True, exist_ok=True)
        if source_path is not None:
            freeze_file(Path(source_path), path)
        else:
            path.write_text(text if text is not None else json.dumps(value, allow_nan=False, indent=2)+'\n', encoding='utf-8', newline='\n')
        record = file_record(session.canonical_path(path), 'required_evidence')
        session.add_input(name, record)
        records[name] = record
        return path
    refiner = small('rf_field_refiner', session.input_dir/'native_sources/refine_rf_field_family.lua',
                    source_path=native_resource_path('refine_rf_field_family.lua'))
    auditor = small('rf_field_auditor', session.input_dir/'native_sources/audit_rf_field_family.lua',
                    source_path=native_resource_path('audit_rf_field_family.lua'))
    small('rf_field_action', session.input_dir/'rf_field_execution.py', source_path=Path(inspect.getsourcefile(execute_rf_fields)))
    small('rf_plan_source', session.input_dir/'rf_field_plan.py', source_path=Path(rf_plan.__file__).resolve())
    small('rf_reader_source', session.input_dir/'rf_field_reader.py', source_path=Path(field_admission.__file__).resolve())
    small('rf_binding_source', session.input_dir/'rf_field_binding.py', source_path=Path(field_binding.__file__).resolve())
    small('field_solution_reader_source', session.input_dir/'field_solution_product.py', source_path=Path(field_solution_product.__file__).resolve())
    small('rf_operator_source', session.input_dir/'rf_field_operator.py', source_path=Path(field_worker.__file__).resolve())
    small('rf_source_guard', session.input_dir/'rf_field_source_guard.py',
          source_path=Path(inspect.getsourcefile(_protect_field_source)))
    if mirror:
        small('surface_validator_source', session.input_dir/'native_surface_state.py', source_path=surface_validator_record['path'])
    small('compiled_model', session.input_dir/'compiled_model.json', value=document)
    small('source_model_manifest', session.input_dir/'source_model_manifest.json', source_path=source.artifact.reference['manifest']['path'])
    small('field_numerics', session.input_dir/'field_numerics.json', value=numerics)
    clock_relative = _clock_reference(document, source.clock_authority_reference)
    small('clock_authority', session.input_dir/'clock/clock_authority.json', source_path=source.clock_authority_reference['contract']['path'])
    small('instrument_epoch', session.input_dir/'clock'/clock_relative, source_path=source.clock_authority_reference['authority']['path'])
    _clock_reference(document, dict(contract=records['clock_authority'], authority=records['instrument_epoch'], data_root=str(session.input_dir/'clock')))
    executable = session.context.tools['simion']
    tool = dict(release='SIMION 2020', executable_bytes=executable.stat().st_size, executable_sha256=file_sha256(executable))
    audit_sources = ['rf_field_auditor', 'rf_field_refiner'] + (['surface_validator_source'] if mirror else [])
    identity = rf_spatial_identity(source.model, source.native_assets, numerics=numerics, tool_identity=tool, auditor_identity={key:records[key]['sha256'] for key in audit_sources})
    small('spatial_identity', session.input_dir/'spatial_identity.json', value=identity)
    assets, producer = {}, None
    if reuse_fields_reference is not None:
        selected, producer, assets = require_rf_reuse(reuse_fields_reference, identity=identity, geometry=geometry)
        for artifact in [selected, producer]:
            _protect_field_source(session, artifact, required_paths=[
                record['path'] for row in assets.values() for record in [*row['family_records'], row['witness_record'], *([row['state_record']] if 'state_record' in row else [])]])
        small('reuse_field_manifest', session.input_dir/'reuse_field_manifest.json', source_path=selected.reference['manifest']['path'])
        small('family_producer_manifest', session.input_dir/'family_producer_manifest.json', source_path=producer.reference['manifest']['path'])
    else:
        copies = []
        for name, row in source.native_assets.items():
            target = session.run_dir/'simion/fields'/name/(name+'.pa#')
            for record, destination in [(row['raw_record'],target),
                    *([] if mirror else [(row['surface_records'][0],target.with_suffix('.pa-surf'))])]:
                copies.append(dict(source_record=record, destination=str(destination)))
            small(name+'_surface_witnesses', session.run_dir/'results'/(name+'_surface.parquet'), source_path=row['witness_record']['path'])
            if mirror:
                grid = field_binding.field_domains(geometry)[name]
                native_grid = dict(grid['dimensions'], **{'d'+axis+'_mm': grid['cell_mm_xyz'][axis] for axis in 'xyz'})
                if row['surface_records'] or field_binding.read_native_surface_mode(row.get('state_record'), None, native_grid) != 'empty':
                    raise ValueError('mirror OA geometry surface must be verified empty')
                small(name+'_surface_state', session.run_dir/'results'/(name+'_surface_state.json'), source_path=row['state_record']['path'])
        for copy in copies:
            Path(copy['destination']).parent.mkdir(parents=True, exist_ok=True)
        _copy_records(session, copies, callback=materialize_geometry, operation_id='materialize_geometry')
        for name in graph['numerical_domains']:
            raw = session.run_dir/'simion/fields'/name/(name+'.pa#')
            labels = _domain_labels(geometry, name)
            paths = [raw.with_suffix(suffix) for suffix in ['.pa#','.pa0', *([] if mirror else ['.pa-surf']), *('.pa'+str(eid) for eid in labels)]]
            if any(path.exists() for path in paths if path.suffix not in {'.pa#','.pa-surf'}):
                raise FileExistsError('RF Refine refuses a preexisting response')
            for path in paths:
                session.declare_file(path, 'solver_native_binary')
            refine_spec = dict(input=str(raw))
            if numerics['refine_policy'] == 'explicit_convergence':
                refine_spec['convergence_v'] = numerics['convergence_v'][name]
            spec_path = small(name+'_refine_spec', session.input_dir/(name+'_refine.lua'),
                              text='return '+lua_value(refine_spec)+'\n')
            run_rf_field_lua(session, operation_id='refine_'+name, script=refiner, arguments=[spec_path],
                stage='pa_refine', limits=limits, allow_asynchronous_io=allow_asynchronous_io)
            ordinal = session.expected_operation_ids.index('refine_'+name)+1
            if b'INDEPENDENT_RF_REFINE=PASS' not in (session.log_dir/f'operation_{ordinal:04d}.stdout.log').read_bytes():
                raise ValueError('RF Refine completion marker is absent')
            if mirror and raw.with_suffix('.pa-surf').exists():
                raise ValueError('mirror OA Refine unexpectedly produced a fractional surface')
            family = [file_record(session.canonical_path(path), 'solver_native_binary') for path in paths]
            if any(not row['exists'] or row['bytes'] <= 0 for row in family):
                raise ValueError('RF Refine did not produce its complete fractional family')
            assets[name] = dict(carrier_record=family[1], family_records=family,
                witness_record=records[name+'_surface_witnesses'])
            if mirror:
                assets[name]['state_record'] = records[name+'_surface_state']
        receipt_rows = [row for row in session.operations if row['operation_id'].startswith('refine_')]
        small('field_native_receipts', session.input_dir/'field_native_receipts.json', value=receipt_rows)
    audit_path = session.declare_file(session.run_dir/'results/rf_field_audit.json', 'required_evidence')
    if audit_path.exists():
        raise FileExistsError('RF field audit already exists')
    audit_path.parent.mkdir(parents=True, exist_ok=True)
    audits, guards = [], ([dict(surface_validator_record), records['surface_validator_source']] if mirror else [])
    native_assets = {}
    for name in graph['numerical_domains']:
        asset = assets[name]
        grid = field_binding.field_domains(geometry)[name]
        keys = []
        for index, record in enumerate(asset['family_records']):
            key = name+'_family_'+str(index)
            records[key] = record
            keys.append(key)
        witness_key = name+'_surface_witnesses'
        records[witness_key] = asset['witness_record']
        carrier_key = next(key for key in keys if records[key] == asset['carrier_record'])
        native_assets[name] = dict(carrier=carrier_key, family=keys, surface_witnesses=witness_key)
        guards.extend([*asset['family_records'], asset['witness_record']])
        if mirror:
            state_key = name+'_surface_state'
            records[state_key] = asset['state_record']
            native_assets[name]['surface_state'] = state_key
            guards.append(asset['state_record'])
        wire = write_private_surface_wire(session, asset['witness_record'], name=name + '_surface.csv')
        guards.append(file_record(wire, 'required_evidence'))
        audits.append(dict(domain_id=name, carrier_path=asset['carrier_record']['path'],
            family_paths=[row['path'] for row in asset['family_records']],
            response_ids=_domain_labels(geometry, name),
            grid=dict(grid['dimensions'], **{'d'+axis+'_mm':grid['cell_mm_xyz'][axis] for axis in 'xyz'}),
            physical_samples=(geometry['physical_samples'] if geometry.get('role') == 'simion_neutral_world_collision_geometry' else geometry['raw_physical_samples'][name]), surface_witnesses=str(wire),
            **({'surface_mode':'empty', 'mirror_x':True} if mirror else {})))
    spec = small('field_audit_spec', session.input_dir/'rf_field_audit.lua', text='return '+lua_value(dict(assets=audits, output=str(audit_path)))+'\n')
    run_rf_field_lua(session, operation_id='audit_fields', script=auditor, arguments=[spec],
        stage='inspect', limits=limits, allow_asynchronous_io=allow_asynchronous_io, immutable_input_records=guards)
    ordinal = session.expected_operation_ids.index('audit_fields')+1
    if b'INDEPENDENT_RF_FIELDS_READBACK=PASS' not in (session.log_dir/f'operation_{ordinal:04d}.stdout.log').read_bytes():
        raise ValueError('RF cold field readback completion marker is absent')
    audit = json.loads(audit_path.read_text(encoding='utf-8'))
    if (audit.get('status') != 'success' or audit.get('role') != 'simion_rf_fractional_field_audit'
            or audit.get('checked_domains') != graph['numerical_domains']):
        raise ValueError('RF cold field readback report differs from the actual domain scope')
    records['field_audit'] = file_record(session.canonical_path(audit_path), 'required_evidence')
    if producer is not None:
        records['field_native_receipts'] = producer.data_record('field_native_receipts')
    metadata = dict(backend='simion', field_status='available', source_status='not_requested',
        field_representation=_field_contract(geometry)[0], spatial_identity=identity, native_assets=native_assets,
        model_identity_sha256=document['model_identity_sha256'], clock=document['drive']['clock'],
        fields_reused=producer is not None, refine_calls=0 if producer else len(assets),
        sampled_particles=0, fly_calls=0, gui_calls=0, scientific_qualification='not_granted',
        relocation_qualification='not_assessed', requested_allow_asynchronous_io=allow_asynchronous_io)
    if geometry['role'] == 'simion_independent_oa_geometry':
        # The immutable Lua utility predates OA support. Its RF-named report
        # format describes generic fractional electrode-response checks only.
        metadata.update(component_kind='orthogonal_accelerator',
            field_domain_coupling='independent_component_domains',
            native_audit_format='legacy_shared_simion_rf_fractional_field_audit')
    if producer is not None:
        metadata['family_producer_reference'] = producer.reference
    # External members remain owned by the original producer. Bind them as
    # consumed inputs so the normal artifact reader can verify every product row.
    for name, record in records.items():
        if not Path(record['path']).is_relative_to(session.artifact_run_dir):
            session.add_input('rf_reuse_'+name, record)
    outputs = [Path(record['path']) for record in records.values() if Path(record['path']).is_relative_to(session.artifact_run_dir)]
    return dict(status='success', summary=metadata, output_paths=outputs, required_output_paths=outputs,
        retention_preserve_paths=[], manifest_extra_fields={'products':{'fields':dict(schema_version=1,
            kind='field_bundle',status='complete',metadata=metadata,data=records)}})


def _execute_static_world_fields_inner(session, *, source, numerics, limits, materialize_geometry,
                                 materializer_record, allow_asynchronous_io, reuse_fields_reference, surface_validator_record):
    """Produce or reuse one workpoint-bound standalone PA within the existing owner."""
    from msplatform.adapters.simion.assembly_fields import _copy_records
    _require_materializer(materialize_geometry, materializer_record)
    graph = plan_rf_fields(source.model, numerics=numerics, reuse_fields_reference=reuse_fields_reference)
    if (tuple(graph['expected_operation_ids']) != session.expected_operation_ids
            or dict(session.operation_dependencies) != graph['operation_dependencies']):
        raise ValueError('static field graph differs from its admitted operations')
    if type(limits.get('reserved_run_payload_bytes')) is not int or limits['reserved_run_payload_bytes'] < 0:
        raise ValueError('static field requires explicit reserved_run_payload_bytes')
    if allow_asynchronous_io is not None and type(allow_asynchronous_io) is not bool:
        raise TypeError('SIMION asynchronous I/O control must be boolean or None')
    _protect_field_source(session, source.artifact, required_paths=[
        record['path'] for row in source.native_assets.values()
        for record in [row['raw_record'], *row['surface_records'], row['witness_record'], *([row['state_record']] if 'state_record' in row else [])]])
    document = require_prepared_model(source.model)
    geometry = model_geometry(source.model).frontend_geometry
    voltages = static_world_voltage_vector(source.model)
    records = {}

    def small(name, path, *, source_path=None, value=None, text=None):
        path = session.declare_file(path, 'required_evidence')
        if path.exists():
            raise FileExistsError('static field refuses an existing input or output: '+str(path))
        path.parent.mkdir(parents=True, exist_ok=True)
        if source_path is not None:
            freeze_file(Path(source_path), path)
        else:
            path.write_text(text if text is not None else json.dumps(value, allow_nan=False, indent=2)+'\n',
                            encoding='utf-8', newline='\n')
        record = file_record(session.canonical_path(path), 'required_evidence')
        session.add_input(name, record)
        records[name] = record
        return path

    from msplatform.adapters.simion import native_surface_state
    from msplatform.io.manifest_records import verify_record
    actual_validator = Path(native_surface_state.__file__).resolve(strict=True)
    if not isinstance(surface_validator_record, Mapping) or Path(surface_validator_record.get('path', '')).resolve() != actual_validator:
        raise ValueError('static surface validator source differs from admitted record')
    verify_record('static surface validator source', dict(surface_validator_record))
    with guarded_file_identity(actual_validator, expected_bytes=surface_validator_record['bytes'],
                               expected_sha256=surface_validator_record['sha256']):
        frozen_validator = small('native_surface_state', session.input_dir/'native_sources/native_surface_state.py',
                                 source_path=actual_validator)
        verify_record('frozen static surface validator', dict(surface_validator_record, path=str(session.canonical_path(frozen_validator))))
    validator_guards = [dict(surface_validator_record), records['native_surface_state']]

    resources = {}
    for name, resource in (('refiner', 'refine_rf_field_family.lua'),
                           ('family_auditor', 'audit_rf_field_family.lua'),
                           ('exporter', 'export_detached_standalone_pa.lua'),
                           ('operating_auditor', 'audit_static_operating_pa.lua')):
        resources[name] = small(name, session.input_dir/'native_sources'/resource,
                                source_path=native_resource_path(resource))
    small('field_action', session.input_dir/'rf_field_execution.py',
          source_path=Path(inspect.getsourcefile(execute_rf_fields)))
    small('rf_plan_source', session.input_dir/'rf_field_plan.py', source_path=Path(rf_plan.__file__).resolve())
    small('rf_reader_source', session.input_dir/'rf_field_reader.py', source_path=Path(field_admission.__file__).resolve())
    small('rf_binding_source', session.input_dir/'rf_field_binding.py', source_path=Path(field_binding.__file__).resolve())
    small('field_solution_reader_source', session.input_dir/'field_solution_product.py', source_path=Path(field_solution_product.__file__).resolve())
    small('rf_operator_source', session.input_dir/'rf_field_operator.py', source_path=Path(field_worker.__file__).resolve())
    small('rf_source_guard', session.input_dir/'rf_field_source_guard.py',
          source_path=Path(inspect.getsourcefile(_protect_field_source)))
    small('compiled_model', session.input_dir/'compiled_model.json', value=document)
    small('source_model_manifest', session.input_dir/'source_model_manifest.json',
          source_path=source.artifact.reference['manifest']['path'])
    small('field_numerics', session.input_dir/'field_numerics.json', value=numerics)
    clock_relative = _clock_reference(document, source.clock_authority_reference)
    small('clock_authority', session.input_dir/'clock/clock_authority.json',
          source_path=source.clock_authority_reference['contract']['path'])
    small('instrument_epoch', session.input_dir/'clock'/clock_relative,
          source_path=source.clock_authority_reference['authority']['path'])
    _clock_reference(document, dict(contract=records['clock_authority'], authority=records['instrument_epoch'],
                                    data_root=str(session.input_dir/'clock')))
    executable = session.context.tools['simion']
    tool = dict(release='SIMION 2020', executable_bytes=executable.stat().st_size,
                executable_sha256=file_sha256(executable))
    identity = static_world_operating_identity(source.model, source.native_assets, numerics=numerics, tool_identity=tool,
        auditor_identity={name: records[name]['sha256'] for name in resources})
    small('spatial_identity', session.input_dir/'spatial_identity.json', value=identity)
    voltage_lua = ','.join('['+str(row['electrode_id'])+']='+lua_value(row['voltage_v']) for row in voltages)
    workpoint = small('static_workpoint', session.input_dir/'static_workpoint.lua',
                      text='return {native_voltages={'+voltage_lua+'}}\n')
    family_dir = session.run_dir/'simion/fields/world'
    producer = None

    def run(operation, script, args, guards=()):
        run_rf_field_lua(session, operation_id=operation, script=script, arguments=args,
            stage='inspect' if operation.startswith('audit') else 'pa_refine', limits=limits,
            allow_asynchronous_io=allow_asynchronous_io, immutable_input_records=[*guards, *validator_guards])
        ordinal = session.expected_operation_ids.index(operation)+1
        return (session.log_dir/f'operation_{ordinal:04d}.stdout.log').read_bytes()

    if reuse_fields_reference is not None:
        selected, producer, assets = require_static_world_reuse(reuse_fields_reference,
                                                                 identity=identity, geometry=geometry)
        asset = assets['world']
        for artifact in (selected, producer):
            _protect_field_source(session, artifact,
                              required_paths=[row['path'] for row in asset.values()])
        small('reuse_field_manifest', session.input_dir/'reuse_field_manifest.json',
              source_path=selected.reference['manifest']['path'])
        small('operating_producer_manifest', session.input_dir/'operating_producer_manifest.json',
              source_path=producer.reference['manifest']['path'])
    else:
        source_asset = source.native_assets['world']
        raw = family_dir/'world.pa#'
        family_dir.mkdir(parents=True, exist_ok=False)
        source_surfaces = source_asset['surface_records']
        if len(source_surfaces) > 1: raise ValueError('static world requires at most one fractional surface')
        grid_domain = field_binding.field_domains(geometry)['world']
        expected_grid = dict(grid_domain['dimensions'], **{'d'+axis+'_mm': grid_domain['cell_mm_xyz'][axis] for axis in 'xyz'})
        source_state = source_asset.get('state_record')
        if source_surfaces and Path(source_surfaces[0]['path']) != Path(source_asset['raw_record']['path']).with_suffix('.pa-surf'):
            raise ValueError('static source surface must be the raw PA sibling')
        surface_mode = field_binding.read_native_surface_mode(source_state, source_surfaces[0] if source_surfaces else None, expected_grid)
        if surface_mode=='empty' and Path(source_asset['raw_record']['path']).with_suffix('.pa-surf').exists():
            raise ValueError('empty source surface unexpectedly has a companion')
        copy_rows = [(source_asset['raw_record'], raw)]
        if source_surfaces: copy_rows.append((source_surfaces[0], raw.with_suffix('.pa-surf')))
        copies = [dict(source_record=record, destination=str(path)) for record, path in copy_rows]
        _copy_records(session, copies, callback=materialize_geometry, operation_id='materialize_geometry')
        if source_state is not None:
            with guarded_file_identity(source_state['path'], expected_bytes=source_state['bytes'], expected_sha256=source_state['sha256']):
                frozen_state = small('world_surface_state', session.run_dir/'results/world_surface_state.json', source_path=source_state['path'])
                from msplatform.io.manifest_records import verify_record
                verify_record('frozen original surface state', dict(source_state, path=str(session.canonical_path(frozen_state))))
        else:
            state = dict(schema_version=1, mode='present', grid=[expected_grid[k] for k in ('nx','ny','nz')],
                         pitch=[expected_grid[k] for k in ('dx_mm','dy_mm','dz_mm')], scanned_nodes=None, offset_nodes=None)
            small('world_surface_state', session.run_dir/'results/world_surface_state.json', text=json.dumps(state,separators=(',',':'))+'\n')
        original_witness = source_asset['witness_record']
        with guarded_file_identity(original_witness['path'], expected_bytes=original_witness['bytes'],
                                   expected_sha256=original_witness['sha256']):
            witness = small('world_surface_witnesses', session.run_dir/'results/world_surface.parquet',
                            source_path=original_witness['path'])
            from msplatform.io.manifest_records import verify_record
            verify_record('frozen original surface witness',
                          dict(original_witness, path=str(session.canonical_path(witness))))
        labels = _domain_labels(geometry, 'world')
        paths = [raw.with_suffix(suffix) for suffix in ['.pa#', '.pa0', *(['.pa-surf'] if surface_mode=='present' else []), *('.pa'+str(eid) for eid in labels)]]
        if any(path.exists() for path in paths if path.suffix not in {'.pa#', '.pa-surf'}):
            raise FileExistsError('static Refine refuses preexisting response files')
        for path in paths:
            session.declare_file(path, 'solver_native_binary')
        refine_spec = dict(input=str(raw))
        if numerics['refine_policy'] == 'explicit_convergence':
            refine_spec['convergence_v'] = numerics['convergence_v']['world']
        spec = small('world_refine_spec', session.input_dir/'world_refine.lua',
                     text='return '+lua_value(refine_spec)+'\n')
        if b'INDEPENDENT_RF_REFINE=PASS' not in run('refine_world', resources['refiner'],
                [spec], [records['refiner'], records['world_refine_spec']]):
            raise ValueError('static Refine completion marker is absent')
        family = [file_record(session.canonical_path(path), 'solver_native_binary') for path in paths]
        if any(not row['exists'] or row['bytes'] <= 0 for row in family):
            raise ValueError('static Refine did not produce its complete family')
        grid = field_binding.field_domains(geometry)['world']
        grid = dict(grid['dimensions'], **{'d'+axis+'_mm': grid['cell_mm_xyz'][axis] for axis in 'xyz'})
        family_output = session.declare_file(session.run_dir/'results/static_family_audit.json', 'required_evidence')
        family_wire = write_private_surface_wire(session, records['world_surface_witnesses'], name='world_family_surface.csv')
        family_spec = dict(assets=[dict(domain_id='world', carrier_path=str(paths[1]),
            family_paths=[str(path) for path in paths], response_ids=labels, grid=grid,
            physical_samples=geometry['physical_samples'], surface_witnesses=str(family_wire), surface_mode=surface_mode)], output=str(family_output))
        family_input = small('family_audit_spec', session.input_dir/'family_audit.lua',
                             text='return '+lua_value(family_spec)+'\n')
        if b'INDEPENDENT_RF_FIELDS_READBACK=PASS' not in run('audit_family', resources['family_auditor'],
                [family_input], family+[file_record(family_wire, 'required_evidence'), records['world_surface_witnesses'], records['world_surface_state'],
                                       records['family_auditor'], records['family_audit_spec']]):
            raise ValueError('static family audit completion marker is absent')
        report = json.loads(family_output.read_text(encoding='utf-8'))
        if (report.get('role') != 'simion_rf_fractional_field_audit' or report.get('status') != 'success'
                or report.get('checked_domains') != ['world']):
            raise ValueError('static family audit differs from actual world scope')
        records['family_audit'] = file_record(session.canonical_path(family_output), 'required_evidence')
        # Keep the existing short execution alias in the native writer's arguments;
        # declare_file returns canonical identity paths for records, not transport.
        operating = family_dir/'world_operating.pa'
        surface = operating.with_suffix('.pa-surf')
        session.declare_file(operating, 'solver_native_binary')
        if surface_mode=='present': session.declare_file(surface, 'solver_native_binary')
        if operating.exists() or surface.exists():
            raise FileExistsError('static operating output already exists')
        if b'DETACHED_STANDALONE_PA_EXPORT=PASS' not in run('export_operating', resources['exporter'],
                [paths[1], operating, workpoint], [records['static_workpoint'], records['exporter']]):
            raise ValueError('static operating export completion marker is absent')
        asset = dict(carrier_record=file_record(session.canonical_path(operating), 'solver_native_binary'),
                     witness_record=records['world_surface_witnesses'], state_record=records['world_surface_state'])
        if surface_mode=='present': asset['surface_record'] = file_record(session.canonical_path(surface), 'solver_native_binary')
        elif surface.exists(): raise ValueError('empty static surface unexpectedly produced a companion')
        if any(not row['exists'] or row['bytes'] <= 0 for row in asset.values()):
            raise ValueError('static operating PA or surface evidence is missing')

    grid = field_binding.field_domains(geometry)['world']
    grid = dict(grid['dimensions'], **{'d'+axis+'_mm': grid['cell_mm_xyz'][axis] for axis in 'xyz'})
    values = {row['electrode_id']: row['voltage_v'] for row in voltages}
    samples = [dict(row, **({'expected_voltage_v': values[row['electrode_id']]} if row['metal'] else {}))
               for row in geometry['physical_samples']]
    audit_path = session.declare_file(session.run_dir/'results/static_operating_audit.json', 'required_evidence')
    surface = asset.get('surface_record')
    surface_mode = field_binding.read_native_surface_mode(asset.get('state_record'), surface, grid)
    operating_wire = write_private_surface_wire(session, asset['witness_record'], name='world_operating_surface.csv')
    audit = dict(assets=[dict(domain_id='world', carrier_path=asset['carrier_record']['path'],
        surface_path=str(Path(asset['carrier_record']['path']).with_suffix('.pa-surf')), surface_mode=surface_mode, grid=grid, physical_samples=samples,
        surface_witnesses=str(operating_wire), sample_points_gu=[[0.5, 0.5, 0.5]])], output=str(audit_path))
    audit_spec = small('operating_audit_spec', session.input_dir/'operating_audit.lua',
                       text='return '+lua_value(audit)+'\n')
    if b'STATIC_OPERATING_FIELDS_READBACK=PASS' not in run('audit_fields', resources['operating_auditor'],
                                                           [audit_spec], [*asset.values(), file_record(operating_wire, 'required_evidence'), records['operating_auditor'],
                                                                          records['operating_audit_spec']]):
        raise ValueError('static operating cold audit marker is absent')
    report = json.loads(audit_path.read_text(encoding='utf-8'))
    if (report.get('role') != 'simion_static_operating_field_audit' or report.get('status') != 'success'
            or report.get('checked_domains') != ['world']):
        raise ValueError('static operating cold audit differs from world scope')
    records['field_audit'] = file_record(session.canonical_path(audit_path), 'required_evidence')
    for record in validator_guards: verify_record('static surface validator after field action', record)
    if producer is not None:
        records['field_native_receipts'] = producer.data_record('field_native_receipts')
    else:
        small('field_native_receipts', session.input_dir/'field_native_receipts.json',
              value=[row for row in session.operations if row['operation_id'] in
                     {'refine_world', 'audit_family', 'export_operating', 'audit_fields'}])
    records.update(world_operating=asset['carrier_record'], world_surface_witnesses=asset['witness_record'])
    binding = dict(operating='world_operating', surface_witnesses='world_surface_witnesses')
    if surface is not None: records['world_surface']=surface; binding['surface']='world_surface'
    if 'state_record' in asset: records['world_surface_state']=asset['state_record']; binding['surface_state']='world_surface_state'
    metadata = dict(backend='simion', field_status='available', source_status='not_requested',
        field_representation=STATIC_WORLD_OPERATING_REPRESENTATION, spatial_identity=identity,
        native_assets={'world': binding},
        model_identity_sha256=document['model_identity_sha256'], clock=document['drive']['clock'],
        fields_reused=producer is not None, refine_calls=0 if producer else 1, sampled_particles=0,
        fly_calls=0, gui_calls=0, scientific_qualification='not_granted', relocation_qualification='not_assessed',
        requested_allow_asynchronous_io=allow_asynchronous_io)
    if producer is not None:
        metadata['operating_producer_reference'] = producer.reference
    for name, record in records.items():
        if not Path(record['path']).is_relative_to(session.artifact_run_dir):
            session.add_input('static_reuse_'+name, record)
    outputs = [Path(record['path']) for record in records.values()
               if Path(record['path']).is_relative_to(session.artifact_run_dir)]
    return dict(status='success', summary=metadata, output_paths=outputs, required_output_paths=outputs,
        retention_preserve_paths=[], manifest_extra_fields={'products': {'fields': dict(schema_version=1,
            kind='field_bundle', status='complete', metadata=metadata, data=records)}})


def _execute_static_world_fields(session, **kwargs):
    """Retain actual partial outputs while preserving the original failure."""
    try:
        return _execute_static_world_fields_inner(session, **kwargs)
    except BaseException as primary:
        try:
            result_dir = session.run_dir/'results'
            family_dir = session.run_dir/'simion/fields/world'
            paths = []
            for directory in (result_dir, family_dir):
                if directory.is_dir():
                    paths.extend(path for path in directory.iterdir() if path.is_file())
            for path in paths:
                role = ('solver_native_binary' if path.parent == family_dir or
                        path.name.endswith(('.pa', '.pa-surf')) else 'required_evidence')
                session.declare_file(path, role)
            primary.failure_output_paths = [str(path) for path in paths]
        except BaseException as secondary:
            primary.add_note('Failed to bind partial static field evidence: '+repr(secondary))
        raise
