"""Protect selected assembly field sources throughout the native field action."""
from __future__ import annotations

import copy
from pathlib import Path
from typing import Any, Callable, Mapping

from msplatform.adapters.simion import assembly_fields as simion_fields
from msplatform.io.file_identity import guarded_file_identity
from msplatform.inputs.native_trace_request import NativeTraceRequest
from msplatform.io.manifest_records import verify_record

from functools import partial
import inspect
import json
from msplatform.adapters.simion import field_audit, field_binding, field_identity, field_validation, field_worker
from msplatform.adapters.simion.field_worker import run_member, _run_rebias_operations, run_field_workbench_operations
from msplatform.adapters.simion.model_execution import _clock_reference
from msplatform.adapters.simion.resources import native_resource_path
from msplatform.io.manifest_records import freeze_file
from msplatform.execution.resources import resource_path
from msplatform.io.file_identity import file_sha256
from msplatform.io.manifest_records import file_record
from msplatform.adapters.simion.field_bank import field_bank
from msplatform.applications.field_admission import load_field_model, require_downstream_reuse, load_reflectron_response_records

from msplatform.adapters.simion.field_identity import downstream_identity
from msplatform.adapters.simion.downstream_fields_worker import DOWNSTREAM_RESOURCES, run_downstream
from msplatform.adapters.simion.prepared_model import model_geometry, require_prepared_model
from msplatform.adapters.simion.native_plans import _plan_downstream_solve_with_assets, plan_field_workbench
from msplatform.applications import field_admission
from msplatform.results import field_solution_product


_FIELD_IMPLEMENTATION = {
    'simion_assembly_field_implementation': simion_fields,
    'simion_assembly_field_worker_implementation': field_worker,
    'assembly_field_admission_implementation': field_admission,
    'simion_field_binding_implementation': field_binding,
    'field_solution_reader_implementation': field_solution_product,
    'simion_field_identity_implementation': field_identity,
    'simion_field_audit_implementation': field_audit,
    'simion_field_validation_implementation': field_validation,
}



def admit_split_field_facts(model, *, rf_reference_voltage_v=None):
    """Admit actual source workpoints before native planning or a field workbench."""
    from msplatform.adapters.simion.prepared_model import model_geometry, require_prepared_model
    from msplatform.adapters.simion.frontend import frontend_electrode_maps
    from msplatform.assembly.models.oa_tof.split_geometry import admit_split_geometry_facts
    from msplatform.assembly.models.oa_tof.split_fields import prepare_split_workpoints
    from msplatform.contracts.split_fields import SplitFieldFacts
    from msplatform.io.file_identity import canonical_json_sha256
    document = require_prepared_model(model)
    geometry = model_geometry(model).frontend_geometry
    if geometry.get("role") != "simion_split_oa_tof_geometry":
        return None
    physical = admit_split_geometry_facts(dict(composition_plan=geometry["composition_plan"],
        components_resolved=document["components_resolved"])).document
    mappings, ids = frontend_electrode_maps(geometry)
    workpoints = prepare_split_workpoints(physics=document["physics"], multipole_ids=mappings,
        ids=ids, oa_native_ids=geometry["electrode_bindings"][geometry["oa_instance_id"]],
        electrical_projection=document["electrical_projection"], pulse=document["drive"]["pulse"],
        rf_reference_voltage_v=rf_reference_voltage_v)
    return SplitFieldFacts(dict(model_identity_sha256=document["model_identity_sha256"],
        geometry_sha256=canonical_json_sha256(geometry), workpoints=workpoints,
        member_kinds={row["member_id"]: "ideal_sheet" if row["representation_role"] == "ideal_surface" else "physical_solid"
            for row in physical["members"]}))

def execute_fields(session, *, model_reference: Mapping, numerics: dict, limits: Mapping,
                   materialize_geometry: Callable, materializer_record: Mapping,
                   allow_asynchronous_io: bool | None = None,
                   reuse_fields_reference: Mapping | None = None,
                   surface_validator_record: Mapping | None = None,
                   compensated_basis: Mapping | None = None) -> dict[str, Any]:
    """Hold each actual source owner while the existing field action consumes it."""
    from contextlib import ExitStack
    from msplatform.applications.simion_source_admission import guard_simion_native_source
    from msplatform.execution.owner import current_managed_native_store
    if not callable(materialize_geometry) or materializer_record is None:
        raise ValueError('field execution requires the unique admitted payload materializer')
    reserve = limits.get('reserved_run_payload_bytes')
    if type(reserve) is not int or reserve < 0:
        raise ValueError('field execution requires explicit reserved_run_payload_bytes')
    if allow_asynchronous_io is not None and type(allow_asynchronous_io) is not bool:
        raise TypeError('field asynchronous I/O control must be boolean or None')
    verify_record('field payload materializer', dict(materializer_record))
    if not isinstance(model_reference, Mapping) or set(model_reference) != {'manifest', 'product_id'}:
        raise ValueError('artifact reference requires manifest record and product_id')
    scope = current_managed_native_store()
    options = dict(model_reference=model_reference, numerics=numerics, limits=limits,
        materialize_geometry=materialize_geometry, materializer_record=materializer_record,
        allow_asynchronous_io=allow_asynchronous_io, reuse_fields_reference=reuse_fields_reference,
        surface_validator_record=surface_validator_record, compensated_basis=compensated_basis)
    if scope is None:
        raise ValueError('field execution requires the managed native Store scope')
    with ExitStack() as stack:
        root = session.context.workspace / 'artifacts'
        options['model_reference'] = stack.enter_context(guard_simion_native_source(model_reference,
            expected_kind='prepared_model', expected_artifact_root=root, artifact_store=scope['store'])).reference
        source = compensated_basis['reference'] if compensated_basis is not None else reuse_fields_reference
        if source is not None:
            guarded = stack.enter_context(guard_simion_native_source(source, expected_kind='field_bundle',
                expected_artifact_root=root, artifact_store=scope['store']))
            if compensated_basis is not None:
                options['compensated_basis'] = dict(compensated_basis, reference=guarded.reference)
            else:
                options['reuse_fields_reference'] = guarded.reference
        for module in _FIELD_IMPLEMENTATION.values():
            stack.enter_context(guarded_file_identity(Path(module.__file__).resolve()))
        return _execute_fields(session, **options)



def _execute_fields(session, *, model_reference: Mapping, numerics: dict, limits: Mapping,
                   materialize_geometry: Callable, materializer_record: Mapping,
                   allow_asynchronous_io: bool | None = None,
                   reuse_fields_reference: Mapping | None = None,
                   surface_validator_record: Mapping | None = None,
                   compensated_basis: Mapping | None = None) -> dict[str, Any]:
    """Solve only explicit model fields and publish their owned source-free data closure.

    This action returns the original owner's six completion keys. It never
    creates a scheduler, samples particles, installs a Program, flies, or writes
    another manifest. Cache source keys remain protected through publication.
    """
    for role, module in _FIELD_IMPLEMENTATION.items():
        session.add_input(role, file_record(Path(module.__file__).resolve(), 'required_evidence'))
    callback = materialize_geometry.func if isinstance(materialize_geometry, partial) else materialize_geometry
    source_file = inspect.getsourcefile(inspect.unwrap(callback))
    if source_file is None or Path(source_file).resolve() != Path(materializer_record['path']).resolve():
        raise ValueError('field payload materializer source differs from its bound record')
    source = load_field_model(model_reference)
    if model_geometry(source.model).frontend_geometry.get('role') in {'simion_independent_rf_geometry', 'simion_independent_oa_geometry', 'simion_rf_ip_geometry', 'simion_neutral_world_collision_geometry'}:
        from msplatform.applications.rf_fields import execute_rf_fields
        return execute_rf_fields(session, source=source, numerics=numerics, limits=limits,
            materialize_geometry=materialize_geometry, materializer_record=materializer_record,
            allow_asynchronous_io=allow_asynchronous_io, reuse_fields_reference=reuse_fields_reference,
            surface_validator_record=surface_validator_record)
    if surface_validator_record is not None:
        raise ValueError("unexpected static surface validator record")
    model, document = source.model, require_prepared_model(source.model)
    field_facts = admit_split_field_facts(model, rf_reference_voltage_v=numerics.get("rf_reference_voltage_v"))
    graph = simion_fields.plan_fields_execution(model, numerics=numerics, field_facts=field_facts, reuse_fields_reference=reuse_fields_reference,
                                  compensated_basis=compensated_basis)
    if tuple(graph['expected_operation_ids']) != session.expected_operation_ids:
        raise ValueError('field graph differs from its admitted original owner operations')
    if dict(session.operation_dependencies) != graph['operation_dependencies']:
        raise ValueError('field dependencies differ from their frozen owner graph')
    frozen = session.input_dir/'native_sources'
    records = {}

    def small(name, target, *, source_path=None, value=None):
        target = session.declare_file(target, 'required_evidence')
        if target.exists():
            raise FileExistsError('field action refuses existing input: '+str(target))
        target.parent.mkdir(parents=True, exist_ok=True)
        if source_path is not None:
            freeze_file(Path(source_path), target)
        else:
            target.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2)+'\n', encoding='utf-8', newline='\n')
        record = file_record(session.canonical_path(target), 'required_evidence')
        session.add_input(name, record)
        return record

    for name in simion_fields.FIELD_RESOURCES:
        records['resource_'+name] = small('field_source_'+name, frozen/name, source_path=native_resource_path(name))
    records['resource_native_run_path.lua'] = small('field_source_native_run_path', frozen/'native_run_path.lua',
                                                  source_path=resource_path('native_run_path.lua'))
    records['compiled_model'] = small('compiled_model', session.input_dir/'compiled_model.json', value=document)
    records['source_model_manifest'] = small('model_source_manifest', session.input_dir/'source_model_manifest.json',
                                            source_path=source.artifact.reference['manifest']['path'])
    small('field_materializer_source', session.input_dir/'field_materializer_source.py', source_path=source_file)
    clock_root = session.input_dir/'clock'
    clock_relative = _clock_reference(document, source.clock_authority_reference)
    records['clock_authority'] = small('clock_authority', clock_root/'clock_authority.json',
        source_path=source.clock_authority_reference['contract']['path'])
    records['instrument_epoch'] = small('instrument_epoch', clock_root/clock_relative,
        source_path=source.clock_authority_reference['authority']['path'])
    _clock_reference(document, dict(contract=records['clock_authority'], authority=records['instrument_epoch'], data_root=str(clock_root)))
    records['field_design'] = small('field_design', session.input_dir/'field_design.json', value=graph['field_plan']['field_design'])
    records['field_numerics'] = small('field_numerics', session.input_dir/'field_numerics.json', value=numerics)
    resources = {name:frozen/name for name in simion_fields.FIELD_RESOURCES}
    executable = session.context.tools['simion']
    tool = dict(release='SIMION 2020', executable_bytes=executable.stat().st_size, executable_sha256=file_sha256(executable))
    member_tool = dict(simion_identity=tool, builder_identity=dict(
        operating_builder=records['resource_build_dirichlet_patch_operating_pa.lua']['sha256'],
        exporter=records['resource_export_detached_standalone_pa.lua']['sha256']))
    raw_static = {role:source.native_assets[role] for role in ('flight_tube','reflectron','detector')}
    static_identity = downstream_identity(model, raw_assets=raw_static, convergence_v=graph['downstream_convergence_v'],
        tool_identity=tool, builder_identities={name:records['resource_'+name]['sha256'] for name in DOWNSTREAM_RESOURCES})
    work = session.run_dir/'simion/fields/downstream'
    downstream_plan, asset_plan = _plan_downstream_solve_with_assets(model, raw_geometry_assets=raw_static,
        working_directory=work, convergence_v=graph['downstream_convergence_v'],
        exporter_resource=resources['export_standalone_pa.lua'], verifier_resource=resources['audit_downstream_fields.lua'])
    copies, frontend_raw = [], {}
    for domain in graph['field_plan']['field_design']['domains']:
        name = domain['domain_id']
        target = session.run_dir/'simion/fields/geometry'/name/'frontend.pa#'
        copies.append(dict(source_record=source.native_assets[name]['raw_record'], destination=str(target)))
        frontend_raw[name] = target
    reused_assets = None
    reuse_source = None
    rebias_plan = None
    rebias_base = None
    if reuse_fields_reference is None and compensated_basis is None:
        copies.extend(downstream_plan.input_copies)
    else:
        reflectron_plan = next(row for row in asset_plan if row['role'] == 'reflectron')
        if compensated_basis is not None:
            from msplatform.results.artifacts import open_artifact
            from msplatform.adapters.simion.model_types import CompiledPreparedModel
            from msplatform.applications.reflectron_response import plan_compensated_reflectron
            reuse_source = open_artifact(compensated_basis['reference'], expected_kind='field_bundle')
            old_model = CompiledPreparedModel(reuse_source.data_path('compiled_model').read_text(encoding='utf-8-sig'))
            old_identity = downstream_identity(old_model, raw_assets=raw_static,
                convergence_v=graph['downstream_convergence_v'], tool_identity=tool,
                builder_identities={name:records['resource_'+name]['sha256'] for name in DOWNSTREAM_RESOURCES})
            rebias_plan = plan_compensated_reflectron(reuse_source, original_model=old_model, compensated_model=model,
                expected_downstream_identity=old_identity, expected_grid=reflectron_plan['grid'],
                expected_frame_id=document['geometry']['frontend_geometry']['composition_plan']['assembly_frame_id'],
                fit=compensated_basis['fit'], regularization=compensated_basis['regularization'])
            _, prior = require_downstream_reuse(reuse_source, old_identity)
            prior_responses = [row['record'] for row in rebias_plan['responses']]
            rebias_base = work/'reflectron_original.pa'
        else:
            reuse_source, prior = require_downstream_reuse(reuse_fields_reference, static_identity)
            has_response_basis = reuse_source.metadata.get('reflectron_response_basis') is not None
            prior_responses = load_reflectron_response_records(reuse_source,
                expected_model_identity_sha256=document['model_identity_sha256'],
                expected_downstream_identity=static_identity, expected_grid=reflectron_plan['grid'],
                expected_symmetry=reflectron_plan['symmetry']) if has_response_basis else None
        records['reuse_field_manifest'] = small('reuse_field_manifest', session.input_dir/'reuse_field_manifest.json',
            source_path=reuse_source.reference['manifest']['path'])
        records['reuse_downstream_audit'] = small('reuse_downstream_audit', session.input_dir/'reuse_downstream_audit.json',
            source_path=reuse_source.data_record('downstream_audit')['path'])
        reused_assets = {}
        for row in asset_plan:
            role = row['role']
            targets = {Path(path).suffix:Path(path) for path in row['family_paths']}
            entries = prior[role]['family_records'] or [prior[role]['carrier_record']]
            for record in entries:
                target = targets[Path(record['path']).suffix] if targets else Path(row['carrier_path'])
                if role == 'reflectron' and rebias_base is not None:
                    target = rebias_base
                copies.append(dict(source_record=record, destination=str(target)))
            response_paths = []
            if role == 'reflectron' and prior_responses is not None:
                response_paths = row['response_paths']
                for record, target in zip(prior_responses, response_paths, strict=True):
                    copies.append(dict(source_record=record, destination=str(target)))
            elif role == 'reflectron':
                response_paths = None
            reused_assets[role] = dict(carrier_path=row['carrier_path'], family_paths=row['family_paths'],
                response_paths=response_paths)
    copied = simion_fields._copy_records(session, copies, callback=materialize_geometry, operation_id='materialize_geometry')
    by_path = {row['path']:row for row in copied}
    frontend_records = {name:by_path[str(session.canonical_path(path))] for name,path in frontend_raw.items()}
    if rebias_plan is not None:
        records['reuse_downstream_audit'] = _run_rebias_operations(session,
            reflectron_plan=reflectron_plan, rebias_plan=rebias_plan, rebias_base=rebias_base,
            by_path=by_path, copied=copied, resources=resources, records=records,
            downstream_plan=downstream_plan, limits=limits, allow_asynchronous_io=allow_asynchronous_io)
    if reused_assets is not None:
        materialized_reuse = {}
        for role, row in reused_assets.items():
            asset = dict(carrier_record=by_path[str(session.canonical_path(row['carrier_path']))],
                family_records=[by_path[str(session.canonical_path(path))] for path in row['family_paths']])
            if role == 'reflectron':
                asset['response_records'] = None if row['response_paths'] is None else [dict(response_id=index,
                    record=by_path[str(session.canonical_path(path))])
                    for index, path in enumerate(row['response_paths'], 1)]
            materialized_reuse[role] = asset
        reused_assets = materialized_reuse
    parents, members = {}, []
    for member in graph['field_plan']['ordered_members']:
        domain, member_id = member['domain_id'], member['member_id']
        parent = parents.get(member_id) if member['requires_published_parent'] else None
        report = run_member(session, operation_id='frontend_'+domain+'_'+member_id, limits=limits,
            parameters=dict(field_plan=graph['field_plan'], domain_id=domain, member_id=member_id,
                tool_identity=member_tool, raw_geometry_record=frontend_records[domain],
                resources=dict(operating_builder=resources['build_dirichlet_patch_operating_pa.lua'],
                    exporter=resources['export_detached_standalone_pa.lua'], verifier=resources['audit_frontend_working_fields.lua']),
                published_parent=parent, allow_asynchronous_io=allow_asynchronous_io))
        point = next(point for point in graph['field_plan']['field_design']['working_points']
                     if (point.get('working_point_id') or point['kind']) == member_id)
        bound = dict(report['record'], kind=point['kind'])
        if point.get('working_point_id'): bound['working_point_id'] = point['working_point_id']
        if domain == 'parent': parents[member_id] = dict(cache_key=report['cache_key'], record=bound)
        members.append(dict(domain_id=domain, member_id=member_id, report=report, record=bound))
    for path in downstream_plan.declared_outputs:
        session.declare_file(path, 'required_evidence' if Path(path).suffix == '.json' else 'solver_native_binary')
    for path in downstream_plan.materializations:
        session.declare_file(path, 'required_evidence')
    downstream = run_downstream(session, limits=limits, parameters=dict(compiled_model_record=records['compiled_model'],
        raw_geometry_assets=raw_static, owned_geometry_records=copied, working_directory=work,
        convergence_v=graph['downstream_convergence_v'], resources={name:resources[name] for name in DOWNSTREAM_RESOURCES},
        spatial_identity=static_identity, reuse_assets=reused_assets,
        reuse_identity=static_identity if reused_assets is not None else None,
        reuse_audit_record=records.get('reuse_downstream_audit'), allow_asynchronous_io=allow_asynchronous_io))
    response_copies = [dict(source_record=row['record'], destination=str(session.run_dir/'simion/fields/frontend'/
        row['domain_id']/Path(row['record']['path']).name)) for row in members]
    owned_responses = simion_fields._copy_records(session, response_copies, callback=materialize_geometry, operation_id='materialize_field_responses')
    carriers = {row['role']:row['carrier_record'] for row in downstream['assets']}
    frontend_meta, responses = {}, []
    field_design = graph['field_plan']['field_design']
    for index, (member, record) in enumerate(zip(members, owned_responses, strict=True), 1):
        domain, member_id = member['domain_id'], member['member_id']
        key = 'frontend_'+str(index)
        records[key] = record
        frontend_meta.setdefault(domain, {})[member_id] = dict(data_key=key, cache_key=member['report']['cache_key'],
            generation_directory=member['report']['generation_directory'])
        if member_id == 'carrier_off': carriers['accelerator' if domain == 'parent' else domain] = record
        else:
            definition = next(row for row in field_design['domains'] if row['domain_id'] == domain)
            grid = dict(definition['dimensions'], **{f'd{axis}_mm':definition['cell_mm_xyz'][axis] for axis in 'xyz'})
            responses.append(dict(domain=domain, kind=member_id, path=record['path'], grid=grid))
        records['member_audit_'+str(index)] = small('member_audit_'+str(index), session.input_dir/('member_audit_'+str(index)+'.json'),
            source_path=member['report']['audit_record']['path'])
        records['member_receipt_'+str(index)] = file_record(session.canonical_path(session.result_dir/('frontend_'+domain+'_'+member_id+'.json')), 'required_evidence')
    records['field_bank'] = small('field_bank', session.input_dir/'field_bank.json',
        value=field_bank(field_design, [row['domain_id'] for row in field_design['domains']]))
    seed = source.artifact.data_record('structural_seed')
    # The workbench places already-solved carriers; it does not author downstream voltages.
    compiled = model_geometry(model)
    plan = plan_field_workbench(compiled, field_design=field_design, field_facts=field_facts, components_resolved=document['components_resolved'],
        carriers=carriers, response_fields=responses, run_directory=session.run_dir, seed_record=seed,
        native_path_resource=frozen/'native_run_path.lua')
    for ordinal, copy in enumerate(plan.input_copies, 1):
        small('field_structural_seed_'+str(ordinal), Path(copy['destination']), source_path=copy['source_record']['path'])
        for index in range(1, len(carriers)+1):
            session.declare_file(Path(copy['destination']).parent/f'iob_seed_placeholder_{index:02d}.pa0', 'solver_native_binary')
    for index, (path, text) in enumerate(plan.materializations.items(), 1):
        target = session.declare_file(path, 'required_evidence')
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open('x', encoding='utf-8', newline='\n') as stream: stream.write(text)
        records['field_spec_'+str(index)] = file_record(session.canonical_path(target), 'required_evidence')
        session.add_input('field_spec_'+str(index), records['field_spec_'+str(index)])
    for path in plan.declared_outputs:
        session.declare_file(path, 'required_evidence' if Path(path).suffix == '.fly2' else 'solver_native_binary')
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    # The workbench consumes complete carrier families, not just PA0. Freeze
    # their existing identities so the process owner can retain delete guards
    # independently of this Python controller's lifetime.
    workbench_inputs = [*carriers.values(), *owned_responses]
    for asset in downstream['assets']:
        workbench_inputs.extend([asset['carrier_record'], *asset['family_records']])
        if asset.get('response_records') is not None:
            workbench_inputs.extend(row['record'] for row in asset['response_records'])
    workbench_inputs.extend(record for name, record in records.items() if name.startswith(
        ('field_structural_seed_', 'field_spec_', 'resource_build_field_iob.lua',
         'resource_iob_core.lua', 'resource_native_run_path.lua')))
    unique_inputs = {}
    for record in workbench_inputs:
        key = str(Path(record['path']).resolve())
        if key in unique_inputs and any(unique_inputs[key][name] != record[name] for name in ('bytes', 'sha256')):
            raise ValueError('field workbench input has conflicting frozen identities: ' + key)
        unique_inputs[key] = record
    run_field_workbench_operations(session, plan=plan, executable=executable, frozen=frozen,
        resource_names=simion_fields.FIELD_RESOURCES, immutable_input_records=list(unique_inputs.values()),
        limits=limits, allow_asynchronous_io=allow_asynchronous_io)
    native_assets = {}
    response_basis = None
    for asset in downstream['assets']:
        role = asset['role']
        carrier_key = role+'_carrier'
        records[carrier_key] = asset['carrier_record']
        keys = []
        for index, record in enumerate(asset['family_records'], 1):
            key = role+'_family_'+str(index)
            records[key] = record
            keys.append(key)
        native_assets[role] = dict(carrier=carrier_key, family=keys)
        if role == 'reflectron' and asset.get('response_records') is not None:
            planned = next(row for row in asset_plan if row['role'] == role)
            response_bindings = []
            for response in asset['response_records']:
                response_id = response['response_id']
                key = 'reflectron_response_'+str(response_id)
                records[key] = response['record']
                response_bindings.append(dict(response_id=response_id, data_key=key))
            response_basis = dict(schema_version=2,
                model_identity_sha256=document['model_identity_sha256'], downstream_identity=static_identity,
                grid=planned['grid'], symmetry=planned['symmetry'], responses=response_bindings)
    records['downstream_audit'] = downstream['audit_record']
    for path in plan.declared_outputs:
        key = 'workbench' if Path(path).suffix == '.iob' else 'zero_particle_format_control'
        records[key] = file_record(session.canonical_path(path), 'solver_native_binary' if key == 'workbench' else 'required_evidence')
    metadata = dict(backend='simion', field_status='available', source_status='not_requested',
        model_identity_sha256=document['model_identity_sha256'], clock=document['drive']['clock'],
        native_assets=native_assets, frontend_members=frontend_meta, downstream_identity=static_identity,
        reflectron_response_basis=response_basis,
        downstream_reused=reuse_source is not None, downstream_native_operations=downstream['native_count'],
        rebias_native_operations=2 if rebias_plan is not None else 0,
        frontend_native_operations=sum(row['report']['native_count'] for row in members),
        sampled_particles=0, fly_calls=0, gui_calls=0, scientific_qualification='not_granted',
        particle_format_control='explicit_zero_beam_native_serialization', relocation_qualification='not_assessed',
        requested_allow_asynchronous_io=allow_asynchronous_io)
    outputs = [Path(record['path']) for record in records.values()
               if Path(record['path']).is_relative_to(session.artifact_run_dir)]
    return dict(status='success', summary=metadata, output_paths=outputs, required_output_paths=outputs,
        retention_preserve_paths=[], manifest_extra_fields={'products': {'fields': dict(schema_version=1,
            kind='field_bundle', status='complete', metadata=metadata, data=records)}})


def _request_assembly(inputs):
    from msplatform import assembly, components
    resolved = {name: components.resolve_component(request) for name, request in inputs["component_requests"].items()}
    return assembly.assemble(inputs["composition"], resolved, local_scope=inputs.get("local_scope"))


def compile_simion_assembly_background(request: NativeTraceRequest) -> dict:
    """Compile the field-only background from the original frozen Assembly input."""
    from msplatform.assembly.electrostatic_domain import ElectrostaticDomain

    if not isinstance(request, NativeTraceRequest):
        raise TypeError('Assembly background requires a frozen native request')
    inputs = request.to_dict()
    if (inputs['field_source']['kind'] != 'simion_native'
            or set(inputs['field_source']) - {'kind', 'assembly_workpoints'} or inputs['particle_tracer'] != 'simion'
            or inputs['field_assembly_strategy'] != 'native_domain_composition'
            or inputs['gas_environment'] != {'status': 'vacuum'} or 'field_domain' not in inputs['physics']):
        raise ValueError('Assembly background requires native SIMION and the frozen vacuum field domain')
    numerics = inputs['numerics']['geometry']
    required = {'representation', 'pitch_mm', 'ideal_surface_rows'}
    if (not required <= set(numerics) or set(numerics) - required - {'local_patches'}
            or numerics['representation'] != 'assembly_background'):
        raise ValueError('Assembly background requires explicit numerical sheet rows and grid pitch')
    instrument = _request_assembly(inputs)
    component_ids = [item['component_id'] for item in instrument.composition_plan['components'].values()]
    if sorted(component_ids) != ['orthogonal_accelerator', 'single_reflection_tof']:
        raise ValueError('this Assembly background supports independent OA and single-reflection TOF')
    domain = ElectrostaticDomain.from_document(inputs['physics']['field_domain'],
        frame_id=instrument.composition_plan['assembly_frame_id'])
    if domain.relative_permittivity != 1:
        raise ValueError('SIMION shared zero-normal exterior requires vacuum with relative permittivity one')
    constants = []
    for instance, groups in inputs['drive']['groups'].items():
        for group, drive in groups.items():
            if drive['kind'] == 'static':
                voltage = drive['voltage_v']
            elif drive['kind'] == 'pulse' and drive['off_voltage_v'] == drive['on_voltage_v']:
                voltage = drive['off_voltage_v']
            else:
                continue
            constants.append(dict(instance_id=instance, electrode_group_id=group, voltage_v=voltage))
    return compile_assembly_background_geometry(instrument, group_static_voltages=constants, numerics=dict(
        domain=dict(frame_id=domain.frame_id, minimum_mm=list(domain.minimum_mm), maximum_mm=list(domain.maximum_mm)),
        pitch_mm=numerics['pitch_mm'], ideal_surface_rows=numerics['ideal_surface_rows'], boundary='native_zero_neumann'))


def compile_simion_assembly_local(request: NativeTraceRequest, *, instance_id: str) -> dict:
    """Place one exact local PA from the same authorized Assembly and field domain."""
    background = compile_simion_assembly_background(request)
    return _compile_simion_local_geometry(background, request.to_dict()['numerics']['geometry'], instance_id)


def _compile_simion_local_geometry(background, numerics, instance_id):
    from types import SimpleNamespace

    patches = numerics.get('local_patches')
    source = background['source_snapshot']
    instances = set(source['composition_plan']['scope']['instance_ids'])
    if not isinstance(patches, dict) or set(patches) != instances or instance_id not in instances:
        raise ValueError('the representative requires one local PA for each selected component')
    world = background['rendered']['domain']
    windows = []
    for name in sorted(patches):
        patch = patches[name]
        if not isinstance(patch, dict) or not isinstance(patch.get('domain'), dict):
            raise ValueError('Assembly local PA requires an explicit solve box')
        domain = patch['domain']
        if (domain.get('frame_id') != world['frame_id']
                or not all(a < b < c < d for a, b, c, d in zip(world['minimum_mm'], domain['minimum_mm'],
                    domain['maximum_mm'], world['maximum_mm'], strict=True))):
            raise ValueError('each local solve box must be strictly inside the frozen outer box')
        if any(row['instance_id'] != name for row in patch['ideal_surface_rows']):
            raise ValueError('local sheet rows must belong to their selected component')
        windows.append(patch['active_window'])
    first, second = windows
    if all(a <= d and c <= b for a, b, c, d in zip(first['minimum_mm'], first['maximum_mm'],
            second['minimum_mm'], second['maximum_mm'], strict=True)):
        raise ValueError('local PA active windows for this Assembly must be disjoint')
    compiled = compile_assembly_local_geometry(SimpleNamespace(**source), numerics=patches[instance_id],
        group_static_voltages=background['group_static_voltages'])
    window = compiled['rendered']['active_window']
    for sheet in compiled['rendered']['ideal_surface_projection']:
        if any(not a <= b <= c <= d for a, b, c, d in zip(window['minimum_mm'], sheet['minimum_mm'],
                sheet['maximum_mm'], window['maximum_mm'], strict=True)):
            raise ValueError('the local active window must contain each of its physical ideal sheets')
    return compiled


def compile_simion_pulse_assembly(request):
    """Resolve the complete supported outer domain and one local PA per component."""
    background = compile_simion_assembly_background(request)
    layout = background['source_snapshot']['composition_plan']
    roles = {'orthogonal_accelerator': 'oa', 'single_reflection_tof': 'tof'}
    local_names = {roles[layout['components'][name]['component_id']]: name for name in layout['scope']['instance_ids']}
    numerics = request.to_dict()['numerics']['geometry']
    return {'background': background, **{role: _compile_simion_local_geometry(background, numerics, local_names[role])
                                        for role in ('oa', 'tof')}}, local_names


def compile_assembly_background_geometry(assembly: Any, *, numerics: Mapping[str, Any],
                                         group_static_voltages: list[dict[str, Any]]) -> dict[str, Any]:
    """Compile an explicit field-only coarse projection, never collision geometry.

    The application binds constant drives and domain to its frozen experiment.
    Numerical sheet rows affect only the PA constraints, not physical members.
    """
    from msplatform.adapters.simion.assembly_geometry import render_assembly_background_gem
    from msplatform.assembly.resolve_assembly import assembly_geometry_members
    required = {'domain', 'pitch_mm', 'boundary', 'ideal_surface_rows'}
    if not isinstance(numerics, Mapping) or set(numerics) != required:
        raise ValueError('background geometry requires explicit domain, pitch, boundary and sheet rows')
    if numerics['boundary'] != 'native_zero_neumann':
        raise ValueError('background field supports explicit native_zero_neumann only')
    snapshot = {name: copy.deepcopy(getattr(assembly, name)) for name in
                ('composition_plan', 'components_resolved', 'components_source')}
    rendered = render_assembly_background_gem(snapshot, assembly_geometry_members(snapshot), **dict(numerics),
                                              group_static_voltages=group_static_voltages)
    return dict(schema_version=1, role='simion_assembly_background_field_geometry',
                source_snapshot=snapshot, numerics=copy.deepcopy(dict(numerics)),
                group_static_voltages=copy.deepcopy(group_static_voltages), rendered=rendered)


def validate_assembly_background_geometry(compiled: Mapping[str, Any]) -> None:
    """Rebuild all source-bound fields before admitting any native operation."""
    from types import SimpleNamespace
    if not isinstance(compiled, Mapping) or set(compiled) != {
            'schema_version', 'role', 'source_snapshot', 'numerics', 'group_static_voltages', 'rendered'}:
        raise ValueError('unsupported background geometry contract')
    rebuilt = compile_assembly_background_geometry(SimpleNamespace(**compiled['source_snapshot']),
        numerics=compiled['numerics'], group_static_voltages=compiled['group_static_voltages'])
    if rebuilt != compiled:
        raise ValueError('background geometry differs from canonical source projection')


def compile_assembly_local_geometry(assembly: Any, *, numerics: Mapping[str, Any],
                                    group_static_voltages: list[dict[str, Any]]) -> dict[str, Any]:
    """Compile one local field grid from the entire frozen Assembly, without I/O.

    Solve-box clipping is numerical only. Original sheets must occupy exact
    native rows; original solids keep their source CSG and collision authority.
    """
    from msplatform.adapters.simion.assembly_geometry import render_assembly_local_gem
    from msplatform.assembly.resolve_assembly import assembly_geometry_members
    required = {'domain', 'pitch_mm', 'dimensions', 'active_window', 'ideal_surface_rows'}
    if not isinstance(numerics, Mapping) or set(numerics) != required:
        raise ValueError('local geometry requires explicit domain, grid, active window and sheet rows')
    snapshot = {name: copy.deepcopy(getattr(assembly, name)) for name in
                ('composition_plan', 'components_resolved', 'components_source')}
    rendered = render_assembly_local_gem(snapshot, assembly_geometry_members(snapshot), **dict(numerics),
                                        group_static_voltages=group_static_voltages)
    return dict(schema_version=1, role='simion_assembly_local_field_geometry',
        source_snapshot=snapshot, numerics=copy.deepcopy(dict(numerics)),
        group_static_voltages=copy.deepcopy(group_static_voltages), rendered=rendered)


def validate_assembly_local_geometry(compiled: Mapping[str, Any]) -> None:
    """Rebuild local source selection, clipping and exact rows before dispatch."""
    from types import SimpleNamespace
    if not isinstance(compiled, Mapping) or set(compiled) != {
            'schema_version', 'role', 'source_snapshot', 'numerics', 'group_static_voltages', 'rendered'}:
        raise ValueError('unsupported local geometry contract')
    rebuilt = compile_assembly_local_geometry(SimpleNamespace(**compiled['source_snapshot']),
        numerics=compiled['numerics'], group_static_voltages=compiled['group_static_voltages'])
    if rebuilt != compiled:
        raise ValueError('local geometry differs from canonical source projection')
