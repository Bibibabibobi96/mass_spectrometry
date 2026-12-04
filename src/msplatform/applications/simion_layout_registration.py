"""Publish provider GUI registration and nonphysical OA seeds through the common Store owner."""
from __future__ import annotations

from contextlib import ExitStack
from functools import partial
from pathlib import Path

from msplatform.adapters.simion.layout_registration import inspect_layout, build_oa_placeholders
from msplatform.adapters.simion.resources import native_resource_path
from msplatform.contracts.simion_layout import OA_LAYOUT_KIND, RF_LAYOUT_KIND
from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.io.executable_files import missing_executable_files
from msplatform.io.manifest_records import freeze_file
from msplatform.execution.owner import run_managed_stage
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.execution.stage_policy import read_stage_policy
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import file_record
from msplatform.results.simion_layout_registration import (
    layout_bundle_names, registration_metadata, validate_layout_registration, validate_structure_report,
)

MODE = 'simion_layout_template_registration'


def source_records(request) -> dict:
    """Admit only the actual matching GUI pair and adjacent PA inside provider scratch."""
    scratch = (request.source_artifact_project_root / 'scratch').resolve(strict=True)
    iob, con = (path.resolve(strict=True) for path in (request.source_iob_path, request.source_con_path))
    if not iob.is_relative_to(scratch) or not con.is_relative_to(scratch):
        raise ValueError('template IOB+CON must come from the provider project scratch directory')
    if (iob.parent != con.parent or iob.stem != con.stem
            or iob.suffix.lower() != '.iob' or con.suffix.lower() != '.con'):
        raise ValueError('template source must be a matching .iob + .con pair in one GUI directory')
    if {'formal','archive','history'}.intersection(part.lower() for part in iob.parts+con.parts):
        raise ValueError('GUI registration cannot select a recorded release, archive or history source')
    paths = dict(iob=iob,con=con)
    if request.layout_kind == RF_LAYOUT_KIND:
        paths['placeholder_pa0'] = iob.with_suffix('.pa0').resolve(strict=True)
    else:
        paths.update({name:(iob.parent/filename).resolve(strict=True)
            for name,filename in layout_bundle_names(request.layout_kind).items() if name not in {'iob','con'}})
    if any(not path.is_relative_to(scratch) or path.parent != iob.parent for path in paths.values()):
        raise ValueError('template placeholder PA must remain beside the GUI IOB')
    return {name:file_record(path,'required_evidence') for name,path in paths.items()}



def _action(session, *, sources, inspector_source, layout_kind, limits):
    paths = {}
    for name, filename in layout_bundle_names(layout_kind).items():
        target = session.declare_file(session.input_dir / 'template_bundle' / filename, 'required_evidence')
        target.parent.mkdir(parents=True, exist_ok=True)
        frozen = freeze_file(Path(sources[name]['path']), target, retention_role='required_evidence')
        if any(frozen[key] != sources[name][key] for key in ('bytes', 'sha256')):
            raise ValueError('GUI template source changed while freezing: ' + name)
        session.add_input('template_'+name,file_record(target,'required_evidence'))
        paths[name] = target
    inspector = session.declare_file(session.input_dir / ('code/'+Path(inspector_source['path']).name), 'required_evidence')
    inspector.parent.mkdir(parents=True, exist_ok=True)
    freeze_file(Path(inspector_source['path']), inspector, retention_role='required_evidence')
    session.add_input('structure_verifier', file_record(inspector, 'required_evidence'))
    report = session.declare_file(session.log_dir / 'simion_layout_structure_report.txt', 'required_evidence')
    if layout_kind == OA_LAYOUT_KIND:
        session.declare_file(report.with_suffix('.program.txt'),'required_evidence')
    inspect_layout(session,layout_kind=layout_kind,paths=paths,inspector=inspector,report=report,limits=limits)
    validate_structure_report(report,layout_kind=layout_kind)
    metadata = registration_metadata(sources,layout_kind=layout_kind)
    product = dict(schema_version=1, kind='simion_layout_template', status='complete', metadata=metadata,
        data={name:file_record(session.canonical_path(path), 'required_evidence')
              for name,path in dict(paths, structure_report=report).items()})
    validate_layout_registration(product, 'success')
    summary = session.declare_file(session.run_dir / 'summary.json', 'required_evidence')
    value = dict(schema_version=1,role='simion_layout_registration_summary',status='success',layout_kind=layout_kind,
        runtime_structure_verified=True,particle_fly_executed=False,recorded_release_modified=False,physical_model=False)
    if layout_kind == RF_LAYOUT_KIND:
        value['program_executed']=False
    else:
        value['program_load_verified']=False
    write_json_atomic(summary, value)
    outputs = [*paths.values(), report, summary]
    if layout_kind == OA_LAYOUT_KIND and report.with_suffix('.program.txt').is_file():
        outputs.append(report.with_suffix('.program.txt'))
    return dict(status='success', summary=value, output_paths=outputs, required_output_paths=outputs,
        retention_preserve_paths=[], manifest_extra_fields={'products': {'layout': product}})


def register_layout(request, *, context, artifact_store, run_id, committed_new_bytes):
    """Keep source protection, capacity admission and terminal publication in the common owner."""
    sources = source_records(request)
    executable = context.tools.get('simion')
    if missing_executable_files({'simion': executable}):
        raise FileNotFoundError('SIMION executable is missing')
    name = 'inspect_simion_layout_template.lua' if request.layout_kind == RF_LAYOUT_KIND else 'verify_iob_runtime_contract.lua'
    inspector = file_record(native_resource_path(name),'required_evidence')
    stage, policy = read_stage_policy(context, MODE, required_roles=('required_evidence',))
    with ExitStack() as guards:
        for record in (*sources.values(), inspector):
            guards.enter_context(guarded_file_identity(Path(record['path']),
                expected_bytes=record['bytes'], expected_sha256=record['sha256']))
        return run_managed_stage(context,
            descriptor=dict(project=registration_metadata(sources,layout_kind=request.layout_kind)['provider_project_id'],mode=MODE,software=['SIMION 2020']),
            run_id=run_id, payload=dict(action='register_simion_layout', source_is_user_created_layout=True,
                physical_model=False,layout_kind=request.layout_kind,
                structural_contract=registration_metadata(sources,layout_kind=request.layout_kind)['structural_contract']),
            committed_new_bytes=committed_new_bytes,
            commitment_inputs=[*sources.values(), inspector, file_record(executable, 'required_evidence'), policy],
            retention=stage['artifact_retention'], expected_operation_ids=('inspect_layout',), operation_dependencies={},
            action=partial(_action,sources=sources,inspector_source=inspector,layout_kind=request.layout_kind,limits=stage['limits']),
            action_record=file_record(Path(__file__).resolve(), 'required_evidence'), artifact_store=artifact_store,
            completion_api=no_particle_batch_completion_api, use_short_execution_path=True)


PLACEHOLDER_MODE = 'simion_layout_placeholder_preparation'


def _placeholder_action(session, *, resources, limits):
    local = {}
    for name, record in resources.items():
        path = session.declare_file(session.input_dir/Path(record['path']).name,'required_evidence')
        freeze_file(Path(record['path']),path,retention_role='required_evidence')
        session.add_input('layout_placeholder_'+name,file_record(path,'required_evidence'))
        local[name]=path
    directory = session.result_dir/'layout_placeholders'
    directory.mkdir(parents=True,exist_ok=True)
    paths={name:session.declare_file(directory/filename,'required_evidence')
        for name,filename in layout_bundle_names(OA_LAYOUT_KIND).items() if name not in {'iob','con'}}
    build_oa_placeholders(session,builder=local['builder'],gem=local['gem'],directory=directory,limits=limits)
    if any(not path.is_file() or path.stat().st_size == 0 for path in paths.values()):
        raise ValueError('OA layout placeholder builder did not produce its four seed files')
    metadata=dict(layout_kind=OA_LAYOUT_KIND,provider_project_id='single_reflection_oa_tof_mass_analyzer',
        scope='gui_layout_placeholder_seed',physical_model=False,gui_registered=False,
        pa_order=list(layout_bundle_names(OA_LAYOUT_KIND).values())[2:])
    data={name:file_record(session.canonical_path(path),'required_evidence') for name,path in paths.items()}
    summary=session.declare_file(session.run_dir/'summary.json','required_evidence')
    write_json_atomic(summary,dict(status='success',**metadata))
    return dict(status='success',summary=metadata,output_paths=[*paths.values(),summary],
        required_output_paths=[*paths.values(),summary],retention_preserve_paths=[],manifest_extra_fields={
            'products':{'layout_seed':dict(schema_version=1,kind='geometry_artifact',status='complete',metadata=metadata,data=data)}})


def prepare_placeholders(request, *, context, artifact_store, run_id, committed_new_bytes):
    """Use the existing native compiler only for the explicit nonphysical OA GUI seed."""
    if request.layout_kind != OA_LAYOUT_KIND:
        raise ValueError('placeholder preparation requires the explicit OA four-slot seed')
    executable=context.tools.get('simion')
    if missing_executable_files({'simion': executable}):
        raise FileNotFoundError('SIMION executable is missing')
    resources={name:file_record(native_resource_path(filename),'required_evidence') for name,filename in
        (('builder','build_oa_layout_placeholders.lua'),('gem','oa_layout_placeholder.gem'))}
    stage,policy=read_stage_policy(context,PLACEHOLDER_MODE,required_roles=('required_evidence',))
    with ExitStack() as guards:
        for record in resources.values():
            guards.enter_context(guarded_file_identity(Path(record['path']),
                expected_bytes=record['bytes'],expected_sha256=record['sha256']))
        return run_managed_stage(context,descriptor=dict(project='single_reflection_oa_tof_mass_analyzer',
            mode=PLACEHOLDER_MODE,software=['SIMION 2020']),run_id=run_id,
            payload=dict(layout_kind=request.layout_kind,physical_model=False,gui_registered=False),
            committed_new_bytes=committed_new_bytes,commitment_inputs=[*resources.values(),file_record(executable,'required_evidence'),policy],
            retention=stage['artifact_retention'],expected_operation_ids=('build_layout_placeholders',),operation_dependencies={},
            action=partial(_placeholder_action,resources=resources,limits=stage['limits']),
            action_record=file_record(Path(__file__).resolve(),'required_evidence'),artifact_store=artifact_store,
            completion_api=no_particle_batch_completion_api,use_short_execution_path=True)
