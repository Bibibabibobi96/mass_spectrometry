"""Source admission for neutral-world sampled collision field publication."""
from __future__ import annotations
from msplatform.contracts.stage_wire import stage_wire_version
import copy
from pathlib import Path
from collections.abc import Mapping
from typing import Any
from msplatform.execution.run_session import RunSession
from msplatform.adapters.simion import neutral_sampled_fields as _native
from msplatform.assembly.scalar_domain_coverage import require_scalar_domain_coverage
from msplatform.assembly.model import Assembly
from msplatform.components.catalog import _from_provider
from msplatform.components.registry import component_descriptor
from msplatform.io.manifest_records import verify_record, record_path, file_record
from msplatform.applications.field_admission import load_field_model

from msplatform.applications.linear_scalar_fields import admit_linear_samples
from msplatform.applications.collision_sources import plan_neutral_collision_conversions
from msplatform.results.scalar_sample_lineage import read_json_object, read_metadata_product


def prepare_neutral_sampled_inputs(model_reference: Mapping[str, Any], *, selection: Mapping[str, Any], output_directory: Path) -> dict[str, Any]:
    """Resolve registered sources and fresh collision conversion destinations."""
    return _resolve_neutral_sampled_inputs(model_reference, selection=selection, output_directory=output_directory)


def verify_neutral_sampled_inputs(model_reference: Mapping[str, Any], *, selection: Mapping[str, Any]) -> dict[str, Any]:
    """Revalidate the same sources without planning or writing collision outputs."""
    return _resolve_neutral_sampled_inputs(model_reference, selection=selection, output_directory=None)


def _resolve_neutral_sampled_inputs(model_reference: Mapping[str, Any], *, selection: Mapping[str, Any], output_directory: Path | None) -> dict[str, Any]:
    if not isinstance(selection,Mapping) or set(selection)-{'geometry_artifact','operator','samples','refinement_windows'} or not {'geometry_artifact','operator','samples'}<=set(selection):
        raise ValueError('explicit generic scalar geometry, operator and samples required')
    source=load_field_model(model_reference)
    owner=source.artifact
    manifest=read_json_object(owner.manifest_location)
    request=manifest['inputs']['execution_request']
    verify_record('prepared model execution request',request,base_dir=owner.manifest_location.parent)
    request_path=record_path(request,base_dir=owner.manifest_location.parent)
    payload=read_json_object(request_path)
    stage_wire_version(payload, 'request')
    if payload['payload'].get('action')!='prepare_model':
        raise ValueError('prepared model source request differs')
    geometry_ref=payload['payload']['geometry']
    original=geometry_ref['manifest'];frozen=owner.data_record('source_manifest')
    if any(str(original[k]).upper()!=str(frozen[k]).upper() for k in ('bytes','sha256')):
        raise ValueError('prepared model source geometry differs')
    if output_directory is None:
        from msplatform.applications.collision_sources import verify_neutral_collision_sources
        plan=verify_neutral_collision_sources(source.model, geometry_ref)
    else:
        plan=plan_neutral_collision_conversions(source.model,geometry_ref,output_directory=Path(output_directory))
    geometry=source.model.document['geometry']['frontend_geometry']
    multi=geometry.get('role')=='simion_neutral_multi_domain_collision_geometry'
    expected=set(geometry['domain_order']) if multi else {'world'}
    if {task['role'] for task in plan['tasks']} != expected or set(source.native_assets)!=expected:
        raise ValueError('complete declared collision assets required')
    for task in plan['tasks']:
        owned=source.native_assets[task['role']]
        actual={'raw_geometry':owned['raw_record'],'surface_witnesses':owned['witness_record']}
        if owned['surface_records']:actual['fractional_surface']=owned['surface_records'][0]
        if 'state_record' in owned:actual['surface_state']=owned['state_record']
        if set(actual)!=set(task['source_records']):raise ValueError('model-owned collision surface closure differs')
        for label,record in actual.items():
            if any(str(record[k]).upper()!=str(task['source_records'][label][k]).upper() for k in ('bytes','sha256')):
                raise ValueError('model-owned collision source differs: '+label)
        task['source_records']=copy.deepcopy(actual);task['raw_path']=actual['raw_geometry']['path']
    snapshot=source.model.document['geometry']['frontend_geometry']['source_snapshot'];layout=snapshot['composition_plan']
    components={}
    for name,interface in layout['components'].items():
        descriptor=component_descriptor(interface['component_id'])
        components[name]=_from_provider(descriptor.provider_id,snapshot['components_resolved'][name],interface,source_design=snapshot['components_source'][name])
    assembly=Assembly(layout,components)
    if multi:
        from msplatform.adapters.simion.resources import STRUCTURAL_SEEDS
        if len(plan['tasks'])+1 not in STRUCTURAL_SEEDS:
            raise ValueError('no registered sampled-field structural seed for domain count plus background')
    binding=admit_linear_samples(model_reference=model_reference,assembly=assembly,geometry_artifact=selection['geometry_artifact'],operator=selection['operator'],samples=selection['samples'],refinement_windows=selection.get('refinement_windows'))
    products=[source.artifact.reference,geometry_ref,binding['geometry_reference']]
    references=[row['manifest'] for row in products]
    _,projection_product,projection_path=read_metadata_product(binding['geometry_reference'],'geometry_artifact',('projection',))
    projection_record=projection_product['data']['projection']
    guards=[dict(request,path=str(request_path)),binding['geometry_execution_request'],dict(projection_record,path=str(record_path(projection_record,base_dir=projection_path.parent))),plan['compiled_geometry_record'],plan['geometry_completion_record']]

    prepared={key:owner.data_record(key) for key in ('compiled_model','clock_authority','instrument_epoch')}
    guards.extend(prepared.values())
    for task in plan['tasks']:guards.extend(task['source_records'].values())
    for row in binding['bases'].values():
        for level in [row,*row.get('refinement_windows',[])]:
            level_products=[level['reference'],level['field_solution_reference']]
            if level.get('original_samples_reference') is not None: level_products.append(level['original_samples_reference'])
            products.extend(level_products)
            references.extend(row['manifest'] for row in level_products)
            guards.extend(level['records'].values())
            for ref,kind,names in ((level['reference'],'scalar_field_samples',('projection','grid','request','geometry_validation','reopen_geometry','reopen_solution','report','field_solution_manifest')),(level['field_solution_reference'],'field_solution',('request','projection','geometry_validation','reopen_geometry','reopen_solution'))):
                _,product,path=read_metadata_product(ref,kind,names)
                for name in names:
                    record=product['data'][name];guards.append(dict(record,path=str(record_path(record,base_dir=path.parent))))
    guards.extend(references)
    def unique(records):
        result={}
        for row in records:
            key=str(Path(row['path']).resolve());prior=result.get(key)
            if prior is not None and any(prior[k]!=row[k] for k in ('bytes','sha256')):raise ValueError('conflicting protected source identity')
            result[key]=dict(row)
        return list(result.values())
    return dict(model=source.model,prepared_source=source.artifact.reference,prepared_records=prepared,geometry_plan=plan,binding=binding,
                source_references=[dict(manifest_record=row) for row in unique(references)],protected_products=products,immutable_input_records=unique(guards),
                expected_operation_ids=tuple(name for index in range(1,len(plan['tasks'])+1) for name in (f'collision_build_{index:02d}',f'collision_verify_{index:02d}')) + ('background_build','background_verify','collision_iob_build','collision_iob_verify'))


def protect_neutral_records(session, products, records):
    """Hold only records bound to the actual authenticated source products."""
    from msplatform.execution.owner import current_managed_native_store
    from msplatform.applications.simion_source_admission import guard_simion_native_source
    from msplatform.io.file_identity import guarded_file_identity
    from msplatform.applications.simion_model_execution import _protected_source

    scope = current_managed_native_store()
    if scope is None:
        for reference in products:
            _protected_source(session, reference['manifest'])
        _protected_source(session, products[0]['manifest'], required_paths=[row['path'] for row in records])
        return
    manifests = {}
    for reference in products:
        path = Path(reference['manifest']['path']).resolve()
        key = (str(path), reference['product_id'])
        if key in manifests:
            continue
        manifest = read_json_object(path)
        kind = manifest['products'][reference['product_id']]['kind']
        scope['lifetime'].enter_context(guard_simion_native_source(reference, expected_kind=kind,
            expected_artifact_root=session.context.workspace / 'artifacts', artifact_store=scope['store']))
        manifests[key] = manifest
    bound = {}
    for (name, product_id), manifest in manifests.items():
        reference = next(row for row in products if str(Path(row['manifest']['path']).resolve()) == name and row['product_id'] == product_id)
        bound.setdefault(name, set()).add((reference['manifest']['bytes'],str(reference['manifest']['sha256']).upper()))
        base = Path(name).parent
        for item in [*manifest.get('inputs', {}).values(), *manifest.get('outputs', [])]:
            if isinstance(item, Mapping) and {'path','bytes','sha256'} <= set(item):
                path = str(record_path(item, base_dir=base).resolve())
                bound.setdefault(path, set()).add((item['bytes'],str(item['sha256']).upper()))
    held = {}
    for row in records:
        path = Path(row['path']).resolve(strict=True)
        identity = (row['bytes'],str(row['sha256']).upper())
        if identity not in bound.get(str(path), set()):
            raise ValueError('neutral source record is not bound by an authenticated source manifest')
        if path in held and held[path] != identity:
            raise ValueError('neutral source has conflicting record identities')
        if path not in held:
            scope['lifetime'].enter_context(guarded_file_identity(path,expected_bytes=identity[0],expected_sha256=identity[1]))
            held[path] = identity


def neutral_source_paths(model_value: Any) -> dict[str, Path]:
    """Resolve the existing registered source closure for neutral field consumers."""
    from msplatform.execution import inputs as execution_inputs
    from msplatform.execution.inputs import resolve_python_module_sources
    from msplatform.applications import neutral_sampled_fields
    from msplatform.adapters.simion import neutral_sampled_fields as neutral_native
    from msplatform.assembly import scalar_domain_coverage
    from msplatform.applications import collision_sources
    from msplatform.adapters.simion import collision_conversion
    from msplatform.adapters.simion import assembly_geometry
    from msplatform.applications import linear_scalar_fields
    from msplatform.adapters.simion import field_binding
    from msplatform.applications import field_admission
    from msplatform.adapters.simion import prepared_model, generic_geometry, gem_primitives
    from msplatform.applications import static_field_binding
    from msplatform.adapters.simion import native_surface_state, collision_pa
    from msplatform.adapters.comsol import assembly_geometry as comsol_geometry, assembly_electrostatic_model, assembly_field_export, assembly_field_solution
    from msplatform.results import field_solution_product
    from msplatform.adapters.cadquery import geometry as cadquery_geometry
    from msplatform.components import shape_query, geometry_members, registry, catalog, cad_geometry
    from msplatform.assembly import model as assembly_model, resolve_assembly
    from msplatform.contracts import rigid_transform
    from msplatform.applications import scalar_samples
    from msplatform.assembly import scalar_representation
    from msplatform.results import scalar_sample_lineage
    from msplatform.adapters.simion import scalar_samples as native_scalar_samples
    from msplatform.applications import comsol_tracing
    modules=[neutral_sampled_fields,comsol_tracing,neutral_native,scalar_domain_coverage,collision_sources,collision_conversion,linear_scalar_fields,scalar_samples,scalar_representation,scalar_sample_lineage,native_scalar_samples,field_admission,field_binding,native_surface_state,prepared_model,assembly_geometry,static_field_binding,collision_pa,generic_geometry,gem_primitives,comsol_geometry,assembly_electrostatic_model,assembly_field_export,assembly_field_solution,field_solution_product,shape_query,geometry_members,registry,catalog,cad_geometry,cadquery_geometry,assembly_model,resolve_assembly,rigid_transform,execution_inputs]
    paths={module.__name__:Path(module.__file__).resolve(strict=True) for module in modules}
    snapshot=model_value.document['geometry']['frontend_geometry']['source_snapshot']
    for name in snapshot['composition_plan']['scope']['instance_ids']:
        descriptor=component_descriptor(snapshot['composition_plan']['components'][name]['component_id'])
        paths.update(resolve_python_module_sources(descriptor.source_closure))
    return paths


def execute_neutral_sampled_fields(session: RunSession, *, model_reference: Mapping[str, Any], selection: Mapping[str, Any], limits: Mapping[str, Any], allow_asynchronous_io: bool | None = None) -> dict[str, Any]:
    """Use the existing owner to build and reopen world collision and background arrays."""
    import json
    from msplatform.adapters.simion.lua_serialization import bind_native_wire_paths
    from msplatform.adapters.simion.surface_wire import write_private_surface_wire
    from msplatform.io.manifest_records import freeze_file
    from msplatform.execution.resources import resource_path
    from msplatform.execution.run_paths import project_run_path
    from msplatform.io.manifest_records import file_record
    from msplatform.adapters.simion.collision_conversion import collision_conversion_result
    from msplatform.adapters.simion.prepared_model import require_prepared_model, model_geometry
    from msplatform.adapters.simion.resources import native_resource_path, structural_seed_path
    plan=prepare_neutral_sampled_inputs(model_reference,selection=selection,output_directory=session.artifact_run_dir/'simion/collision')
    ids=plan['expected_operation_ids']
    if session.expected_operation_ids!=ids:raise ValueError('neutral sampled action operation graph differs')
    protect_neutral_records(session,plan['protected_products'],plan['immutable_input_records'])
    session.add_inputs(('neutral_source_'+str(i),r) for i,r in enumerate(plan['immutable_input_records'],1))
    def owned(path,role):
        path=Path(path)
        if not path.is_absolute() or not session.canonical_path(path).is_relative_to(session.artifact_run_dir):raise ValueError('neutral field destination escapes owner')
        if path.exists() or path.is_symlink():raise FileExistsError('neutral field destination exists: '+str(path))
        path.parent.mkdir(parents=True,exist_ok=True);session.declare_file(path,role);return path
    def project(path):return project_run_path(str(path),session.artifact_run_dir,session.run_dir)
    modules=neutral_source_paths(plan['model'])
    guards=[]
    for module_name,path in modules.items():
        original=file_record(path,'required_evidence');name=module_name.replace('.','_');target=owned(session.input_dir/'native_sources'/(name+'.py'),'required_evidence');copied=freeze_file(path,target,retention_role='required_evidence')
        copied.pop('source_path',None)
        if any(original[k]!=copied[k] for k in ('bytes','sha256')):raise ValueError('frozen neutral source differs: '+name)
        session.add_input('neutral_code_'+name,copied);guards.extend((original,copied))
    names=('raw_collision_pa.lua','create_numerical_background.lua','reopen_numerical_background.lua','build_geometry_iob.lua','iob_core.lua')
    resources={name:native_resource_path(name) for name in names};resources['native_run_path.lua']=resource_path('native_run_path.lua');frozen={}
    for name,path in resources.items():
        original=file_record(path,'required_evidence');target=owned(session.input_dir/'native_sources'/name,'required_evidence');record=freeze_file(path,target,retention_role='required_evidence')
        record.pop('source_path',None)
        if any(original[k]!=record[k] for k in ('bytes','sha256')):raise ValueError('frozen native resource differs: '+name)
        session.add_input('neutral_resource_'+name,record);frozen[name]=record;guards.extend((original,record))
    def run(operation,args,marker,extra=()):
        unique={}
        for record in [*guards,*plan['immutable_input_records'],*extra]:
            key=str(Path(record['path']).resolve());prior=unique.get(key)
            if prior is not None and any(prior[k]!=record[k] for k in ('bytes','sha256')):raise ValueError('conflicting neutral guard identity')
            unique[key]=dict(record)
        argv=_native.native_argv(session.context.tools['simion'], args, allow_asynchronous_io=allow_asynchronous_io)
        session.run_process(operation,executable=session.context.tools['simion'],arguments=argv[1:],role='SIMION',stage='prepare',limits=limits,immutable_input_records=list(unique.values()))
        ordinal=ids.index(operation)+1;log=session.canonical_path(session.log_dir/f'operation_{ordinal:04d}.stdout.log')
        if marker.encode('ascii') not in log.read_bytes():raise ValueError('neutral native completion marker missing: '+operation)
        return file_record(log,'required_evidence')
    # Publish model and clock as this stage's exact small frozen copies. The
    # original product remains guarded and defines their provenance.
    prepared_copies = {}
    for name, original in plan['prepared_records'].items():
        target = owned(session.input_dir / 'prepared' / Path(original['path']).name, 'required_evidence')
        copied = freeze_file(Path(original['path']), target, retention_role='required_evidence')
        copied.pop('source_path', None)
        if any(copied[key] != original[key] for key in ('bytes', 'sha256')):
            raise ValueError('neutral prepared source copy differs: ' + name)
        session.add_input('prepared_' + name, copied)
        prepared_copies[name] = copied
    plan['prepared_records'] = prepared_copies
    if plan['model'].document['geometry']['frontend_geometry'].get('role') == 'simion_neutral_multi_domain_collision_geometry':
        return _execute_neutral_multi(session,plan=plan,owned=owned,project=project,run=run,frozen=frozen)
    task=plan['geometry_plan']['tasks'][0];target=owned(Path(task['output_path']),'solver_native_binary');side=owned(target.with_suffix('.pa-surf'),'solver_native_binary')
    tail=[project(task['raw_path']),project(target),project(frozen['native_run_path.lua']['path'])]
    if 'surface_state' in task['source_records']:tail.append(project(task['source_records']['surface_state']['path']))
    prefix=['lua',project(frozen['raw_collision_pa.lua']['path'])]
    built=run('collision_build_01',[*prefix,'build',*tail],'RAW_COLLISION_BUILD=PASS',task['source_records'].values())
    collision=file_record(session.canonical_path(target),'solver_native_binary');surface=file_record(session.canonical_path(side),'solver_native_binary') if side.is_file() else None
    verified=run('collision_verify_01',[*prefix,'verify',*tail],'RAW_COLLISION_VERIFY=PASS',[collision,*([surface] if surface else [])])
    audit=collision_conversion_result(plan['geometry_plan'],task,output_record=collision,surface_record=surface,build_log_record=built,verify_log_record=verified,converter_record=frozen['raw_collision_pa.lua'])
    compiled=model_geometry(plan['model']);geo=compiled.frontend_geometry;dims=geo['dimensions'];pitch=[geo['pitch_mm']]*3;origin=geo['domain']['minimum_mm'];grid=dict(zip(('nx','ny','nz'),dims,strict=True),dx_mm=pitch[0],dy_mm=pitch[1],dz_mm=pitch[2])
    background=owned(session.artifact_run_dir/'simion/collision/background.pa','solver_native_binary');args=[project(background),*(str(x) for x in dims),*(format(x,'.17g') for x in pitch),project(frozen['native_run_path.lua']['path'])]
    run('background_build',['lua',project(frozen['create_numerical_background.lua']['path']),*args],'NUMERICAL_CARRIER_REOPEN=PASS')
    bg=file_record(session.canonical_path(background),'solver_native_binary')
    run('background_verify',['lua',project(frozen['reopen_numerical_background.lua']['path']),*args],'NUMERICAL_CARRIER_COLD_REOPEN=PASS',[bg])
    seed_source=structural_seed_path(2);seed=owned(session.input_dir/'collision_seed/2_instance_seed.iob','required_evidence');freeze_file(seed_source,seed);seed_record=file_record(session.canonical_path(seed),'required_evidence');session.add_input('collision_seed',seed_record)
    control=owned(session.input_dir/'collision_empty.fly2','required_evidence');control.write_text('particles{coordinates=0,}\n',encoding='utf8');control_record=file_record(session.canonical_path(control),'required_evidence');session.add_input('collision_empty',control_record)
    iob=owned(session.artifact_run_dir/'simion/collision/collision.iob','solver_native_binary');fly=owned(iob.with_suffix('.fly2'),'required_evidence')
    for i in range(1,3):owned(seed.parent/f'iob_seed_placeholder_{i:02d}.pa0','solver_native_binary')
    instances = _native.single_world_instances(geo, grid, origin, bg, collision, task, target)
    spec = _native.collision_iob_spec(instances, seed=seed, iob=iob, control=control, multi=False)
    witness = task['source_records']['surface_witnesses']
    wire = write_private_surface_wire(session, witness)
    spec_path=owned(session.input_dir/'collision_iob.lua','required_evidence');spec_path.write_text(bind_native_wire_paths(_native.render_iob_spec(spec), {witness['path']: wire}, field='surface_witnesses'),encoding='utf8');spec_record=file_record(session.canonical_path(spec_path),'required_evidence');session.add_input('collision_iob_spec',spec_record)
    tail=[project(spec_path),'build_geometry',project(frozen['native_run_path.lua']['path'])];wrapper=['lua',project(frozen['build_geometry_iob.lua']['path'])]
    iob_guards=[seed_record,control_record,spec_record,bg,collision,file_record(wire, 'required_evidence'),*([surface] if surface else [])]
    run('collision_iob_build',[*wrapper,*tail],'NEUTRAL_SAMPLED_COLLISION_IOB=PASS',iob_guards)
    iob_record=file_record(session.canonical_path(iob),'solver_native_binary');tail[1]='verify_geometry'
    run('collision_iob_verify',[*wrapper,*tail],'NEUTRAL_SAMPLED_COLLISION_IOB_REOPEN=PASS',[*iob_guards,iob_record])
    for record in plan['immutable_input_records']:verify_record('neutral field source before publication',dict(record))
    basis=owned(session.input_dir/'sampled_basis.json','required_evidence');basis.write_text(json.dumps(plan['binding'],allow_nan=False,indent=2)+'\n',encoding='utf8');basis_record=file_record(session.canonical_path(basis),'required_evidence');session.add_input('sampled_basis',basis_record)
    audit_path=owned(session.result_dir/'collision_audit.json','required_evidence');audit_path.write_text(json.dumps(audit,allow_nan=False,indent=2)+'\n',encoding='utf8')
    records=dict(plan['prepared_records'],sampled_basis=basis_record,background=bg,collision=collision,workbench=iob_record,zero_particle_format_control=file_record(session.canonical_path(fly),'required_evidence'),collision_audit=file_record(session.canonical_path(audit_path),'required_evidence'))
    if surface is not None:records['collision_surface']=surface
    document=require_prepared_model(plan['model']);metadata=dict(backend='simion',field_status='available',source_status='not_requested',model_identity_sha256=document['model_identity_sha256'],clock=document['drive']['clock'],field_representation='neutral_sampled_basis_with_collision_geometry',refine_calls=0,compute_calls=0,fly_calls=0,scientific_qualification='not_granted',scalar_coverage='not_qualified')
    outputs=[str(session.canonical_path(path)) for path in [target,background,iob,fly,audit_path,*([side] if surface else [])]]
    return dict(status='success',summary=metadata,output_paths=outputs,required_output_paths=outputs,retention_preserve_paths=[],manifest_extra_fields={'products':{'fields':dict(schema_version=1,kind='field_bundle',status='complete',metadata=metadata,data=records)}})


def neutral_multi_background_grid(model, binding):
    geometry=model.document['geometry']['frontend_geometry']
    return require_scalar_domain_coverage(model.document['native_frame_id'], binding['grid'],
        [geometry['domains'][name]['domain'] for name in geometry['domain_order']])

def _execute_neutral_multi(session, *, plan, owned, project, run, frozen):
    """Publish each verified collision PA and a scalar-grid background under one owner."""
    import json
    from msplatform.adapters.simion.lua_serialization import bind_native_wire_paths
    from msplatform.adapters.simion.surface_wire import write_private_surface_wire
    from msplatform.adapters.simion.resources import structural_seed_path
    from msplatform.adapters.simion.collision_conversion import collision_conversion_result
    from msplatform.adapters.simion.prepared_model import require_prepared_model
    from msplatform.io.manifest_records import freeze_file
    from msplatform.io.manifest_records import file_record,verify_record
    geometry=plan['model'].document['geometry']['frontend_geometry'];tasks=plan['geometry_plan']['tasks'];sample_grid=neutral_multi_background_grid(plan['model'],plan['binding'])
    dims=sample_grid['dimensions'];pitch=sample_grid['pitch_mm'];origin=sample_grid['origin_mm']
    grid=dict(zip(('nx','ny','nz'),dims,strict=True),**dict(zip(('dx_mm','dy_mm','dz_mm'),pitch,strict=True)))
    background=owned(session.artifact_run_dir/'simion/collision/background.pa','solver_native_binary')
    args=[project(background),*(str(x) for x in dims),*(format(x,'.17g') for x in pitch),project(frozen['native_run_path.lua']['path'])]
    converted=[]; audits=[]; outputs=[]
    for index,task in enumerate(tasks,1):
        target=owned(Path(task['output_path']),'solver_native_binary');side=owned(target.with_suffix('.pa-surf'),'solver_native_binary')
        tail=[project(task['raw_path']),project(target),project(frozen['native_run_path.lua']['path'])]
        if 'surface_state' in task['source_records']:tail.append(project(task['source_records']['surface_state']['path']))
        prefix=['lua',project(frozen['raw_collision_pa.lua']['path'])]
        built=run(f'collision_build_{index:02d}',[*prefix,'build',*tail],'RAW_COLLISION_BUILD=PASS',task['source_records'].values())
        record=file_record(session.canonical_path(target),'solver_native_binary');surface=file_record(session.canonical_path(side),'solver_native_binary') if side.is_file() else None
        verified=run(f'collision_verify_{index:02d}',[*prefix,'verify',*tail],'RAW_COLLISION_VERIFY=PASS',[record,*([surface] if surface else [])])
        audits.append(collision_conversion_result(plan['geometry_plan'],task,output_record=record,surface_record=surface,build_log_record=built,verify_log_record=verified,converter_record=frozen['raw_collision_pa.lua']))
        converted.append((task,record,surface,target));outputs.extend([target,*([side] if surface else [])])
    run('background_build',['lua',project(frozen['create_numerical_background.lua']['path']),*args],'NUMERICAL_CARRIER_REOPEN=PASS')
    bg=file_record(session.canonical_path(background),'solver_native_binary')
    run('background_verify',['lua',project(frozen['reopen_numerical_background.lua']['path']),*args],'NUMERICAL_CARRIER_COLD_REOPEN=PASS',[bg])
    count=len(tasks)+1;seed_source=structural_seed_path(count);seed=owned(session.input_dir/'collision_seed'/f'{count}_instance_seed.iob','required_evidence');freeze_file(seed_source,seed);seed_record=file_record(session.canonical_path(seed),'required_evidence');session.add_input('collision_seed',seed_record)
    control=owned(session.input_dir/'collision_empty.fly2','required_evidence');control.write_text('particles{coordinates=0,}\n',encoding='utf8');control_record=file_record(session.canonical_path(control),'required_evidence');session.add_input('collision_empty',control_record)
    iob=owned(session.artifact_run_dir/'simion/collision/collision.iob','solver_native_binary');fly=owned(iob.with_suffix('.fly2'),'required_evidence')
    for i in range(1,count+1):owned(seed.parent/f'iob_seed_placeholder_{i:02d}.pa0','solver_native_binary')
    instances, assets, collision_records, collision_guards = _native.multi_world_instances(geometry, grid, origin, bg, converted)
    records = dict(plan['prepared_records'], **collision_records)
    guards = [seed_record, control_record, bg, *collision_guards]
    surface_wires = {
        task['source_records']['surface_witnesses']['path']: write_private_surface_wire(
            session, task['source_records']['surface_witnesses'], name=f'domain_{index}_surface.csv')
        for index, task in enumerate(tasks, 1)
    }
    guards.extend(file_record(path, 'required_evidence') for path in surface_wires.values())
    spec = _native.collision_iob_spec(instances, seed=seed, iob=iob, control=control, multi=True)
    spec_path=owned(session.input_dir/'collision_iob.lua','required_evidence');spec_path.write_text(bind_native_wire_paths(_native.render_iob_spec(spec), surface_wires, field='surface_witnesses'),encoding='utf8');spec_record=file_record(session.canonical_path(spec_path),'required_evidence');session.add_input('collision_iob_spec',spec_record);guards.append(spec_record)
    tail=[project(spec_path),'build_geometry',project(frozen['native_run_path.lua']['path'])];wrapper=['lua',project(frozen['build_geometry_iob.lua']['path'])]
    run('collision_iob_build',[*wrapper,*tail],'NEUTRAL_SAMPLED_COLLISION_IOB=PASS',guards);iob_record=file_record(session.canonical_path(iob),'solver_native_binary');tail[1]='verify_geometry'
    run('collision_iob_verify',[*wrapper,*tail],'NEUTRAL_SAMPLED_COLLISION_IOB_REOPEN=PASS',[*guards,iob_record])
    for record in plan['immutable_input_records']:verify_record('neutral field source before publication',dict(record))
    basis=owned(session.input_dir/'sampled_basis.json','required_evidence');basis.write_text(json.dumps(plan['binding'],allow_nan=False,indent=2)+'\n',encoding='utf8');basis_record=file_record(session.canonical_path(basis),'required_evidence');session.add_input('sampled_basis',basis_record)
    audit=owned(session.result_dir/'collision_audit.json','required_evidence');audit.write_text(json.dumps(audits,allow_nan=False,indent=2)+'\n',encoding='utf8')
    records.update(sampled_basis=basis_record,background=bg,workbench=iob_record,zero_particle_format_control=file_record(session.canonical_path(fly),'required_evidence'),collision_audit=file_record(session.canonical_path(audit),'required_evidence'))
    document=require_prepared_model(plan['model']);metadata=dict(backend='simion',field_status='available',source_status='not_requested',model_identity_sha256=document['model_identity_sha256'],clock=document['drive']['clock'],field_representation='neutral_multi_sampled_basis_with_collision_geometry',collision_assets=assets,refine_calls=0,compute_calls=0,fly_calls=0,scientific_qualification='not_granted',scalar_coverage='not_qualified')
    outputs=[str(session.canonical_path(p)) for p in [*outputs,background,iob,fly,audit]]
    return dict(status='success',summary=metadata,output_paths=outputs,required_output_paths=outputs,retention_preserve_paths=[],manifest_extra_fields={'products':{'fields':dict(schema_version=1,kind='field_bundle',status='complete',metadata=metadata,data=records)}})


def admit_neutral_sampled_tracing_fields(reference: Mapping[str, Any]) -> dict[str, Any]:
    """Revalidate the actual field producer and its complete sampled source closure."""
    import copy
    import json
    from msplatform.results.artifacts import open_artifact
    from msplatform.io.manifest_records import record_path, verify_record

    source = open_artifact(reference, expected_kind='field_bundle')
    if source.metadata.get('field_representation') not in {'neutral_sampled_basis_with_collision_geometry','neutral_multi_sampled_basis_with_collision_geometry'}:
        raise ValueError('published neutral sampled FieldBundle required')
    manifest = json.loads(source.manifest_location.read_text(encoding='utf-8-sig'))
    request_record = manifest['inputs']['execution_request']
    verify_record('neutral sampled field request', request_record, base_dir=source.manifest_location.parent)
    request_path = record_path(request_record, base_dir=source.manifest_location.parent)
    request = json.loads(request_path.read_text(encoding='utf-8-sig'))
    payload = request['payload']
    stage_wire_version(request, 'request')
    if payload.get('action') != 'solve_fields':
        raise ValueError('neutral sampled field producer request differs')
    planned = verify_neutral_sampled_inputs(payload['model'], selection=payload['scalar_field_basis'])
    if json.loads(source.data_path('sampled_basis').read_text(encoding='utf-8-sig')) != planned['binding']:
        raise ValueError('published neutral sampled basis differs from producer sources')
    audits = json.loads(source.data_path('collision_audit').read_text(encoding='utf-8-sig'))
    multi=source.metadata.get('field_representation')=='neutral_multi_sampled_basis_with_collision_geometry'
    if not multi: audits=[audits]
    actual_multi=planned['model'].document['geometry']['frontend_geometry'].get('role')=='simion_neutral_multi_domain_collision_geometry'
    if multi != actual_multi:raise ValueError('field representation and geometry role differ')
    tasks=planned['geometry_plan']['tasks']
    if not isinstance(audits,list) or len(audits)!=len(tasks):raise ValueError('collision audit count differs')
    assets=source.metadata.get('collision_assets') if multi else {'world':dict(collision='collision',**({'surface':'collision_surface'} if 'collision_surface' in source.data_records else {}))}
    if not isinstance(assets,dict) or set(assets)!={task['role'] for task in tasks}:raise ValueError('collision asset roles differ')
    keys=['compiled_model','clock_authority','instrument_epoch','sampled_basis','background','workbench','zero_particle_format_control','collision_audit']
    for index,(audit,task) in enumerate(zip(audits,tasks,strict=True),1):
        if (audit.get('role') != task['role'] or audit.get('source_records') != task['source_records']
                or audit.get('geometry_reference') != planned['geometry_plan']['geometry_reference']
                or audit.get('compiled_geometry_record') != planned['geometry_plan']['compiled_geometry_record']):
            raise ValueError('published collision audit differs from geometry lineage')
        row=assets[task['role']]; expected_collision=f'collision_{index:02d}' if multi else 'collision'
        if not isinstance(row,dict) or set(row) not in ({'collision'},{'collision','surface'}) or row['collision']!=expected_collision:
            raise ValueError('published collision asset keys differ')
        expected_surface=expected_collision+'_surface' if multi else 'collision_surface'
        if 'surface' in row and row['surface']!=expected_surface:raise ValueError('published collision surface key differs')
        for label,key in (('output_record',row['collision']),('surface_record',row.get('surface'))):
            selected=audit.get(label)
            if key is None:
                if selected is not None:raise ValueError('collision audit declares an unpublished '+label)
                continue
            actual=source.data_records[key]
            if (not isinstance(selected,dict) or any(str(selected[k]).lower()!=str(actual[k]).lower() for k in ('bytes','sha256'))
                    or Path(selected['path']).resolve(strict=True)!=source.data_path(key).resolve(strict=True)):
                raise ValueError('collision audit differs from published '+key)
            keys.append(key)
    document = planned['model'].document
    if (source.metadata.get('model_identity_sha256') != document['model_identity_sha256']
            or source.metadata.get('clock') != document['drive']['clock']):
        raise ValueError('neutral sampled field model or clock differs')
    for key in ('compiled_model', 'clock_authority', 'instrument_epoch'):
        expected, actual = planned['prepared_records'][key], source.data_records[key]
        if any(str(expected[k]).lower() != str(actual[k]).lower() for k in ('bytes', 'sha256')):
            raise ValueError('neutral sampled prepared record differs: ' + key)
    records = [dict(source.data_records[k], path=str(source.data_path(k))) for k in keys]
    records.extend(copy.deepcopy(planned['immutable_input_records']))
    records.append(dict(request_record, path=str(request_path)))
    for row in records:
        verify_record('neutral sampled tracing input', row)
    code_records = {name: file_record(path, 'required_evidence')
                    for name, path in neutral_source_paths(planned['model']).items()}
    background_grid = neutral_multi_background_grid(planned['model'], planned['binding']) if multi else None
    return dict(background_grid=background_grid, source=source, model=planned['model'], basis=planned['binding'], plan=planned,
                code_records=code_records, immutable_input_records=records,
                source_manifests=[row['manifest_record'] for row in planned['source_references']])
