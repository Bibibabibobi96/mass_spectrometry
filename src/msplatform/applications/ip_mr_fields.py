"""Admit IP鈥揗R sampled fields and publish through the existing Store action."""
from __future__ import annotations
from msplatform.contracts.stage_wire import stage_wire_version

import copy
import json
from pathlib import Path
from typing import Any, Mapping

from msplatform.assembly.model import Assembly
from msplatform.components.catalog import _from_provider
from msplatform.io.manifest_records import record_path, verify_record
from msplatform.applications.field_admission import load_field_model

from msplatform.applications.ip_mr_scalar_sources import resolve_ip_mr_scalar_basis
from msplatform.results.scalar_sample_lineage import read_json_object, read_metadata_product
from msplatform.applications.collision_sources import plan_collision_conversions
from msplatform.applications.ip_mr_collision import compile_ip_mr_priority


from msplatform.adapters.simion.ip_mr_field_transport import _priority_projection, execute_ip_mr_collision_preparation


def prepare_ip_mr_field_inputs(model_reference: Mapping[str, Any], *, scalar_field_basis: Mapping[str, Any],
                               priority_evidence: Mapping[str, Mapping[str, Any]],
                               output_directory: Path) -> dict[str, Any]:
    """Admit source records before existing owner admission; no native action occurs."""
    source=load_field_model(model_reference,field_representation='assembly_sampled_basis_with_collision_geometry')
    model_manifest=source.artifact.manifest_location
    manifest=json.loads(model_manifest.read_text(encoding='utf-8-sig'))
    request_record=manifest['inputs']['execution_request']
    verify_record('prepared model execution request',request_record,base_dir=model_manifest.parent)
    model_request=dict(request_record,path=str(record_path(request_record,base_dir=model_manifest.parent)))
    request=read_json_object(Path(model_request['path']))
    stage_wire_version(request, 'request')
    if request['payload'].get('action')!='prepare_model':
        raise ValueError('prepared model source request differs')
    geometry_reference=request['payload']['geometry']
    original=geometry_reference['manifest'];frozen=source.artifact.data_record('source_manifest')
    if any(str(original[k]).upper()!=str(frozen[k]).upper() for k in ('bytes','sha256')):
        raise ValueError('prepared model geometry source manifest differs')
    plan=plan_collision_conversions(source.model,geometry_reference,output_directory=output_directory)
    for task in plan['tasks']:
        owned=source.native_assets[task['role']]
        actual={'raw_geometry':owned['raw_record'],'surface_witnesses':owned['witness_record']}
        if owned['surface_records']: actual['fractional_surface']=owned['surface_records'][0]
        if 'state_record' in owned: actual['surface_state']=owned['state_record']
        if set(actual)!=set(task['source_records']):raise ValueError('model-owned collision surface closure differs')
        for label,record in actual.items():
            expected=task['source_records'][label]
            if any(str(record[k]).upper()!=str(expected[k]).upper() for k in ('bytes','sha256')):
                raise ValueError('model-owned collision source differs from original '+task['role']+' '+label)
        task['source_records']=copy.deepcopy(actual)
        task['raw_path']=actual['raw_geometry']['path']
    if not isinstance(scalar_field_basis,Mapping) or not {'geometry_artifact','operator','samples'}<=scalar_field_basis.keys() or set(scalar_field_basis)-{'geometry_artifact','operator','samples','refinement_windows'}:
        raise ValueError('explicit scalar basis geometry, operator and samples required')
    producer,geometry_product,location=read_metadata_product(scalar_field_basis['geometry_artifact'],'geometry_artifact',('projection',))
    request_record=producer['inputs']['execution_request']
    verify_record('COMSOL geometry execution request',request_record,base_dir=location.parent)
    request=read_json_object(record_path(request_record,base_dir=location.parent))
    stage_wire_version(request, 'request')
    if request['payload'].get('action')!='build_comsol_geometry':
        raise ValueError('COMSOL geometry source request differs')
    snapshot=request['payload']['assembly'];layout=snapshot['composition_plan']
    provider_ids_by_component={'rf_multipole_ion_optics':'rf_multipole',
        'ion_processor':'ion_processor',
        'multi_reflection_tof':'multi_reflection_tof'}
    components={name:_from_provider(provider_ids_by_component[layout['components'][name]['component_id']],
        snapshot['components_resolved'][name],layout['components'][name],source_design=snapshot['components_source'][name])
        for name in layout['scope']['instance_ids']}
    assembly=Assembly(layout,components)
    binding=resolve_ip_mr_scalar_basis(model=source.model,assembly=assembly,**dict(scalar_field_basis))
    if binding['rf'] is None:
        raise ValueError('selected sampled-field action requires the RF component')
    references=[source.artifact.reference['manifest'],geometry_reference['manifest'],binding['geometry_reference']['manifest']]
    prepared_records={key:source.artifact.data_record(key) for key in
                      ('compiled_model','clock_authority','instrument_epoch','source_manifest')}
    guards=[model_request,*plan['immutable_input_records'],*prepared_records.values()]
    for task in plan['tasks']: guards.extend(task['source_records'].values())
    guards.append(dict(request_record,path=str(record_path(request_record,base_dir=location.parent))))
    projection_record=geometry_product['data']['projection']
    guards.append(dict(projection_record,path=str(record_path(projection_record,base_dir=location.parent))))
    for row in binding['bases'].values():
        for level in [row,*row.get('refinement_windows',[])]:
            references.extend((level['reference']['manifest'],level['field_solution_reference']['manifest']))
            if level.get('original_samples_reference') is not None:
                references.append(level['original_samples_reference']['manifest'])
            guards.extend(level['records'].values())
            small_names=('projection','request','report','reopen_geometry','reopen_solution',
                         'geometry_validation','field_solution_manifest')
            _,sample_product,sample_path=read_metadata_product(level['reference'],'scalar_field_samples',small_names)
            for name in small_names:
                record=sample_product['data'][name]
                guards.append(dict(record,path=str(record_path(record,base_dir=sample_path.parent))))
            solution_names=('request','projection','geometry_validation','reopen_geometry','reopen_solution')
            _,solution_product,solution_path=read_metadata_product(level['field_solution_reference'],'field_solution',solution_names)
            for name in solution_names:
                record=solution_product['data'][name]
                guards.append(dict(record,path=str(record_path(record,base_dir=solution_path.parent))))
    guards.extend(references)
    def unique(rows):
        result={}
        for row in rows:
            path=str(Path(row['path']).resolve());prior=result.get(path)
            if prior is not None and any(prior[k]!=row[k] for k in ('bytes','sha256')):
                raise ValueError('one protected path has conflicting identities')
            result[path]=dict(row)
        return result
    unique_refs=unique(references)
    unique_guards=unique([dict(row,retention_role=row.get('retention_role','required_evidence')) for row in guards])
    priority_projection=_priority_projection(source.model,binding,priority_evidence,priority_validator=compile_ip_mr_priority)
    ids=[name for task in plan['tasks'] for name in (task['build_operation'],task['verify_operation'])]
    ids.extend(['background_build','background_verify','collision_iob_build','collision_iob_verify'])
    return dict(model=source.model,prepared_source=source.artifact.reference,geometry_plan=plan,binding=binding,
        expected_operation_ids=tuple(ids),prepared_records=prepared_records,priority_projection=priority_projection,
        source_references=[dict(manifest_record=row) for row in unique_refs.values()],
        immutable_input_records=list(unique_guards.values()))


def _protect_input_sources(session: Any, plan: Mapping[str, Any]) -> None:
    from msplatform.applications.simion_model_execution import _protected_source

    references = [plan['prepared_source']['manifest']]
    references.extend(row['manifest_record'] for row in plan['source_references'])
    sources = {}
    for record in references:
        path = record_path(record).resolve(strict=True)
        if path not in sources:
            sources[path] = (record, json.loads(path.read_text(encoding='utf-8-sig')))
    members_by_source = {}
    for path, (_, document) in sources.items():
        bound = [*document.get('inputs', {}).values(), *document.get('outputs', [])]
        members_by_source[path] = {
            (record_path(candidate, base_dir=path.parent),
             candidate.get('bytes'), str(candidate.get('sha256', '')).upper())
            for candidate in bound if isinstance(candidate, Mapping)
        }
    required_by_source = {path: [] for path in sources}
    for record in plan['immutable_input_records']:
        selected_path = Path(record['path']).resolve()
        identity = (selected_path, record['bytes'], str(record['sha256']).upper())
        matches = [path for path, members in members_by_source.items()
                   if path != selected_path and identity in members]
        if not matches and any(path == selected_path for path in sources):
            continue
        if not matches:
            raise ValueError('sampled source member has no authenticated producer')
        for path in matches:
            required_by_source[path].append(record['path'])
    for path, (record, _) in sources.items():
        _protected_source(session, record, required_paths=required_by_source[path])


def execute_ip_mr_sampled_fields(session, *, model_reference: Mapping[str, Any],
        scalar_field_basis: Mapping[str, Any], priority_evidence: Mapping[str, Mapping[str, Any]],
        limits: Mapping[str, Any], allow_asynchronous_io: bool | None = None) -> dict[str, Any]:
    """Run collision preparation in the already-admitted field owner, with no field solve.

    All three kinds of PA remain explicit: sampled scalar fields, physical collision
    arrays, and the electrode-free numerical background. This action does not fly.
    """
    from msplatform.io.manifest_records import freeze_file
    from msplatform.io.manifest_records import file_record
    from msplatform.adapters.simion.prepared_model import require_prepared_model

    if set(priority_evidence)!={'boxes_record','clearance_record','source_record'}:
        raise ValueError('explicit numerical boxes and clearance/source evidence required')
    owned_root=session.artifact_run_dir
    plan=prepare_ip_mr_field_inputs(model_reference,scalar_field_basis=scalar_field_basis,
                                   priority_evidence=priority_evidence,output_directory=owned_root/'simion/collision')
    tasks=plan['geometry_plan']['tasks']
    ids=tuple([name for task in tasks for name in (task['build_operation'],task['verify_operation'])]
        +['background_build','background_verify','collision_iob_build','collision_iob_verify'])
    if session.expected_operation_ids!=ids:
        raise ValueError('sampled field action differs from admitted operations')
    _protect_input_sources(session, plan)
    session.add_inputs(('sampled_source_'+str(index),record)
                       for index,record in enumerate(plan['immutable_input_records'],1))
    priority_evidence={name:dict(record,retention_role='required_evidence')
                       for name,record in priority_evidence.items()}
    for name,record in priority_evidence.items():
        verify_record(name,dict(record));session.add_input(name,dict(record))

    def owned(path: Path, role: str) -> Path:
        path=Path(path)
        if not path.is_absolute() or not session.canonical_path(path).is_relative_to(owned_root):
            raise ValueError('sampled field destination escapes admitted run')
        if path.exists() or path.is_symlink():
            raise FileExistsError('sampled field destination already exists: '+str(path))
        session.declare_file(path,role)
        return path

    frozen=session.input_dir/'native_sources'
    from msplatform.applications import field_admission, ip_mr_fields
    from msplatform.adapters.simion import field_binding, ip_mr_field_transport
    from msplatform.applications import collision_sources, ip_mr_collision as collision_admission
    from msplatform.adapters.simion import collision_conversion, ip_mr_collision as collision_native
    from msplatform.assembly import ip_mr_collision_priority as collision_clearance
    import msplatform.applications.ip_mr_scalar_sources as ip_mr_scalar_binding
    from msplatform.applications import scalar_samples
    from msplatform.assembly import scalar_representation
    from msplatform.results import scalar_sample_lineage
    from msplatform.adapters.simion import scalar_samples as native_scalar_samples
    from msplatform.adapters.simion import native_surface_state
    from msplatform.results import field_solution_product
    code_guards=[]
    modules = (ip_mr_fields, collision_sources, collision_admission, collision_conversion,
               collision_native, collision_clearance, ip_mr_scalar_binding, scalar_samples,
               scalar_representation, scalar_sample_lineage, native_scalar_samples, field_admission,
               field_binding, field_solution_product, native_surface_state)
    sources = {module.__name__.rsplit('.', 1)[-1]: Path(module.__file__).resolve(strict=True)
               for module in modules}
    sources.update(ip_mr_field_transport.collision_preparation_source_paths())
    for name, path in sources.items():
        original=file_record(path,'required_evidence')
        target=owned(frozen/(name+'.py'),'required_evidence');target.parent.mkdir(parents=True,exist_ok=True)
        freeze_file(path,target);copied=file_record(session.canonical_path(target),'required_evidence')
        if any(copied[k]!=original[k] for k in ('bytes','sha256')):
            raise ValueError('frozen Python source differs: '+name)
        session.add_input('sampled_source_code_'+name,copied)
        code_guards.extend((original,copied))

    prepared = execute_ip_mr_collision_preparation(session, plan=plan,
        priority_evidence=priority_evidence, limits=limits,
        allow_asynchronous_io=allow_asynchronous_io, operation_ids=ids, declare_owned_path=owned,
        code_guards=code_guards)
    collision_records, audits = prepared['collision_records'], prepared['audits']
    background, bg = prepared['background'], prepared['background_record']
    iob, iob_record = prepared['iob'], prepared['iob_record']
    policy_record, spec_record = prepared['policy_record'], prepared['spec_record']
    background_id = prepared['background_id']

    for record in plan['immutable_input_records']:
        verify_record('sampled field source before publication',dict(record))
    basis=owned(session.input_dir/'sampled_basis.json','required_evidence');basis.write_text(json.dumps(plan['binding'],allow_nan=False,indent=2)+'\n',encoding='utf8')
    basis_record=file_record(session.canonical_path(basis),'required_evidence');session.add_input('sampled_basis',basis_record)
    audit_path=owned(session.result_dir/'collision_audits.json','required_evidence');audit_path.parent.mkdir(parents=True,exist_ok=True)
    audit_path.write_text(json.dumps(audits,allow_nan=False,indent=2)+'\n',encoding='utf8')
    published_sources=dict(plan['prepared_records'])
    for name,asset in collision_records.items():
        if name==background_id:
            continue
        published_sources[name+'_witness']=asset['surface_witnesses']
        if 'surface_state' in asset:
            published_sources[name+'_surface_state']=asset['surface_state']
    records={}
    for name,original in published_sources.items():
        target=owned(session.input_dir/'published_sources'/Path(original['path']).name,'required_evidence')
        target.parent.mkdir(parents=True,exist_ok=True)
        copied=freeze_file(Path(original['path']),target,retention_role='required_evidence')
        copied.pop('source_path',None)
        if any(copied[key]!=original[key] for key in ('bytes','sha256')):
            raise ValueError('sampled published source copy differs: '+name)
        session.add_input('published_'+name,copied)
        records[name]=copied
    zero_control=file_record(session.canonical_path(iob.with_suffix('.fly2')),'required_evidence')
    records.update(sampled_basis=basis_record,collision_priority=policy_record,collision_iob_spec=spec_record,
                   zero_particle_format_control=zero_control,
                   collision_audits=file_record(session.canonical_path(audit_path),'required_evidence'),
                   background=bg,workbench=iob_record)
    for name,asset in collision_records.items():
        if name!=background_id:
            records[name+'_collision']=asset['pa']
            if 'fractional_surface' in asset: records[name+'_surface']=asset['fractional_surface']
    document=require_prepared_model(plan['model'])
    metadata=dict(backend='simion',field_status='available',source_status='not_requested',
        model_identity_sha256=document['model_identity_sha256'],clock=copy.deepcopy(document['drive']['clock']),
        field_representation='assembly_sampled_basis_with_collision_geometry',
        refine_calls=0,compute_calls=0,fly_calls=0,scientific_qualification='not_granted',
        scalar_coverage='not_qualified',native_collision_qualification='not_granted')
    outputs=[str(session.canonical_path(path)) for path in [background,iob,iob.with_suffix('.fly2'),audit_path,
        *(Path(row['output_path']) for row in tasks),*(Path(row['output_path']).with_suffix('.pa-surf') for row in tasks if Path(row['output_path']).with_suffix('.pa-surf').is_file())]]
    return dict(status='success',summary=metadata,output_paths=outputs,required_output_paths=outputs,
        retention_preserve_paths=[],manifest_extra_fields={'products':{'fields':dict(schema_version=1,
        kind='field_bundle',status='complete',metadata=metadata,data=records)}})


def prepare_reused_ip_mr_collisions(model_reference, *, scalar_field_basis, priority_evidence, reuse_reference, output_directory):
    """Admit a fresh basis while borrowing one verified collision producer."""
    from msplatform.results.artifacts import open_artifact
    from msplatform.adapters.simion.prepared_model import require_prepared_model
    normalized_evidence={name:dict(record,retention_role='required_evidence')
                         for name,record in priority_evidence.items()}
    plan = prepare_ip_mr_field_inputs(model_reference, scalar_field_basis=scalar_field_basis,
                                      priority_evidence=normalized_evidence, output_directory=output_directory)
    previous = open_artifact(reuse_reference, expected_kind='field_bundle')
    previous_reference = previous.reference
    previous_reference['manifest']['path'] = str(previous.manifest_location)
    producer_reference = previous.metadata.get('collision_producer_reference', previous_reference)
    producer = previous if producer_reference == previous_reference else open_artifact(producer_reference, expected_kind='field_bundle')
    producer_reference = producer.reference
    producer_reference['manifest']['path'] = str(producer.manifest_location)
    expected_representation = 'assembly_sampled_basis_with_collision_geometry'
    for source in (previous, producer):
        if (source.producer['status'] != 'success' or source.metadata.get('backend') != 'simion'
                or source.metadata.get('field_representation') != expected_representation
                or source.metadata.get('field_status') != 'available'
                or source.metadata.get('source_status') != 'not_requested'):
            raise ValueError('collision reuse requires successful sampled field producers')
        manifest=read_json_object(source.manifest_location)
        producer_request=manifest['inputs']['execution_request']
        verify_record('collision producer request',producer_request,base_dir=source.manifest_location.parent)
        request_path=record_path(producer_request,base_dir=source.manifest_location.parent)
        request=read_json_object(request_path)
        stage_wire_version(request, 'request')
        if request['payload'].get('action')!='solve_fields':
            raise ValueError('collision producer workflow request differs')
    if producer.metadata.get('collision_producer_reference') is not None:
        raise ValueError('collision producer must be the original native producer')
    document = require_prepared_model(plan['model'])
    for source in (previous, producer):
        if (source.metadata.get('model_identity_sha256') != document['model_identity_sha256']
                or source.metadata.get('clock') != document['drive']['clock']):
            raise ValueError('collision reuse prepared model or clock differs')
        for key in ('compiled_model','clock_authority','instrument_epoch'):
            selected=plan['prepared_records'][key]; existing=source.data_records[key]
            if any(str(selected[k]).lower()!=str(existing[k]).lower() for k in ('bytes','sha256')):
                raise ValueError('collision reuse prepared record differs: '+key)
        policy=read_json_object(source.data_locations['collision_priority'])
        if plan['priority_projection']['verified_priority'] != policy:
            raise ValueError('collision reuse priority or background grid differs')
    excluded = {'compiled_model', 'clock_authority', 'instrument_epoch', 'sampled_basis'}
    keys = set(producer.data_records) - excluded
    required={'collision_priority','collision_iob_spec','zero_particle_format_control','collision_audits','background','workbench'}
    roles=plan['priority_projection']['roles']
    for name in (roles['rf'],roles['ip'],roles['analyzer'],roles['detector']):
        required.update((name+'_collision',name+'_witness'))
        if name+'_surface' not in keys and name+'_surface_state' not in keys:
            raise ValueError('collision reuse requires surface evidence: '+name)
    if not required <= keys:
        raise ValueError('collision reuse required records are missing')
    if keys != set(previous.data_records) - excluded:
        raise ValueError('collision reuse record closure differs')
    for key in keys:
        previous_record = dict(previous.data_records[key], path=str(previous.data_locations[key]))
        producer_record = dict(producer.data_records[key], path=str(producer.data_locations[key]))
        if previous_record != producer_record:
            raise ValueError('collision reuse producer record differs: ' + key)
    plan['collision_producer_reference'] = producer_reference
    plan['collision_source_records'] = {key: dict(producer.data_records[key],
        path=str(producer.data_locations[key])) for key in keys}
    plan['collision_metadata'] = producer.metadata
    plan['source_references'].extend([{'manifest_record':previous_reference['manifest']},
                                      {'manifest_record':producer_reference['manifest']}])
    return plan


def execute_reused_ip_mr_collisions(session, *, model_reference, scalar_field_basis, priority_evidence, reuse_reference):
    """Publish an independently admitted basis using protected original collisions."""
    from msplatform.applications.simion_model_execution import _protected_source
    from msplatform.io.manifest_records import freeze_file
    from msplatform.io.manifest_records import file_record
    plan=prepare_reused_ip_mr_collisions(model_reference,scalar_field_basis=scalar_field_basis,
        priority_evidence=priority_evidence,reuse_reference=reuse_reference,
        output_directory=session.artifact_run_dir/'simion/collision')
    if session.expected_operation_ids != ():
        raise ValueError('collision reuse requires no native operations')
    _protect_input_sources(session,plan)
    _protected_source(session,plan['collision_producer_reference']['manifest'],required_paths=[record['path'] for record in plan['collision_source_records'].values()])
    records={}
    for key in ('compiled_model','clock_authority','instrument_epoch'):
        original=plan['prepared_records'][key]
        target=session.declare_file(session.input_dir/'prepared'/Path(original['path']).name,'required_evidence')
        target.parent.mkdir(parents=True,exist_ok=True)
        copied=freeze_file(Path(original['path']),target,retention_role='required_evidence')
        copied.pop('source_path',None)
        if any(copied[name]!=original[name] for name in ('bytes','sha256')):
            raise ValueError('collision reuse prepared source copy differs: '+key)
        records[key]=copied
    records.update(plan['collision_source_records'])
    for key,record in records.items():
        verify_record('collision reuse '+key,record);session.add_input('reuse_'+key,record)
    for i,record in enumerate(plan['immutable_input_records']):
        verify_record('new basis input',record);session.add_input('basis_source_'+str(i),record)
    basis=session.declare_file(session.input_dir/'sampled_basis.json','required_evidence')
    basis.write_text(json.dumps(plan['binding'],allow_nan=False,indent=2)+'\n',encoding='utf8')
    records['sampled_basis']=file_record(session.canonical_path(basis),'required_evidence')
    session.add_input('sampled_basis',records['sampled_basis'])
    metadata=copy.deepcopy(plan['collision_metadata'])
    metadata['collision_producer_reference']=plan['collision_producer_reference']
    metadata.update(refine_calls=0,compute_calls=0,fly_calls=0,scalar_coverage='not_qualified')
    return dict(status='success',summary=metadata,output_paths=[str(session.canonical_path(basis))],
        required_output_paths=[str(session.canonical_path(basis))],retention_preserve_paths=[],
        manifest_extra_fields={'products':{'fields':dict(schema_version=1,kind='field_bundle',status='complete',metadata=metadata,data=records)}})
