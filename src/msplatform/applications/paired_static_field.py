"""Store-managed paired OA static field comparison on one common point set."""
from __future__ import annotations

from contextlib import ExitStack
from functools import partial
import json
from pathlib import Path

from msplatform.analysis.paired_static_samples import validate_common_points, validate_samples
from msplatform.adapters.comsol.paired_static_sample_facts import read_sample_facts
from msplatform.adapters.comsol.paired_static_model_source import (
    guard_paired_failed_prepared_model, guard_paired_saved_model, guard_paired_saved_samples,
)
from msplatform.applications.paired_static_preparation import prepare
from msplatform.adapters.comsol.paired_static_model import paired_comsol_inputs
from msplatform.applications.paired_static_simion import run_paired_static_simion
from msplatform.applications.simion_source_admission import guard_simion_native_source
from msplatform.adapters.simion.paired_static_sample_facts import read_sample_facts as read_simion_sample_facts
from msplatform.adapters.simion.resources import native_resource_path
from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.io.manifest_records import freeze_file
from msplatform.execution.native_source_guard import store_manifest_asset
from msplatform.execution.owner import current_managed_native_store, run_managed_stage, standalone_native_store
from msplatform.execution.stage_policy import read_stage_policy
from msplatform.io.executable_files import missing_executable_files
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.strict_json import load_json_object
from msplatform.io.manifest_records import file_record, record_path, validate_file_record, verify_record

_SIMION = {'builder':'build_dirichlet_patch_operating_pa.lua','exporter':'export_detached_standalone_pa.lua',
           'sampler':'export_paired_accelerator_field.lua'}


def sample_fact_decoder_sources() -> dict:
    """Project the exact technical readers into managed source records."""
    return {name: file_record(Path(reader.__code__.co_filename).resolve(), 'required_evidence')
            for name, reader in (('comsol', read_sample_facts), ('simion', read_simion_sample_facts))}


def execute_paired_static_field(bvp_request_path, source_kind, source_manifest, *, caller_record,
                                context, artifact_store, run_id, committed_new_bytes) -> dict:
    """Guard the chosen input and submit one managed sampling and comparison stage."""
    if artifact_store is None:
        raise ValueError('paired static preparation requires an ArtifactStore')
    request_path = bvp_request_path.resolve(strict=True)
    request_record = file_record(request_path, 'required_evidence')
    decoders = sample_fact_decoder_sources()
    stage, policy = read_stage_policy(context, 'paired_accelerator_static_field')
    with ExitStack() as guards:
        for record in (*decoders.values(), caller_record, request_record):
            guards.enter_context(guarded_file_identity(Path(record['path']),
                expected_bytes=record['bytes'], expected_sha256=record['sha256']))
        request = load_json_object(request_path)
        verify_record('paired static request', request_record)
        reference = request.get('prepared_model')
        if (not isinstance(reference, dict) or set(reference) != {'manifest', 'product_id'}
                or reference['product_id'] != 'model'):
            raise ValueError('paired static preparation requires an explicit prepared_model product')
        parent_record = validate_file_record(reference['manifest'], 'paired static prepared-model manifest')
        parent_path = record_path(parent_record, base_dir=request_path.parent).resolve(strict=True)
        source_asset = store_manifest_asset(artifact_store, parent_path)
        if source_asset is None or parent_path.name != 'run_manifest.json':
            raise ValueError('paired static prepared model must belong to this ArtifactStore')
        reference = dict(reference, manifest=dict(parent_record, path=str(parent_path)))
        prepared = guards.enter_context(guard_simion_native_source(reference, expected_kind='prepared_model',
            expected_artifact_root=artifact_store.root, artifact_store=artifact_store))
        if (prepared.producer.get('project') != 'instrument_assembly'
                or prepared.producer.get('mode') != 'prepared_model'
                or prepared.producer.get('status') != 'success'
                or prepared.metadata.get('backend') != 'simion'):
            raise ValueError('paired static preparation requires the current SIMION Assembly model')
        model_path = prepared.data_path('compiled_model')
        model_record = dict(prepared.data_records['compiled_model'], path=str(model_path))
        saved_model = None
        saved_samples = None
        commitments = [caller_record, request_record, *decoders.values(), reference['manifest'], model_record, policy]
        if source_kind in {'saved_model', 'failed_prepared'}:
            guard = guard_paired_saved_model if source_kind == 'saved_model' else guard_paired_failed_prepared_model
            saved_model = guards.enter_context(guard(artifact_store, source_manifest))
            commitments.extend(saved_model[name] for name in ('manifest', 'plan', 'solution', 'model'))
            commitments.extend(saved_model.get('source_chain', []))
        elif source_kind == 'saved_samples':
            saved_samples = guards.enter_context(guard_paired_saved_samples(artifact_store, source_manifest))
            commitments.extend(saved_samples[name] for name in ('manifest', 'plan', 'samples', 'facts'))
        run_comsol = None
        native_operations = ['paired_simion']
        selected_paths = {'simion': context.tools.get('simion')}
        if saved_samples is None:
            from msplatform.adapters.comsol.paired_static_execution import run_paired_static_comsol as run_comsol
            from msplatform.adapters.comsol.tool_paths import comsol_tool_paths

            native_operations.append('paired_comsol')
            selected_paths.update(comsol_tool_paths(context.tools))
        missing = missing_executable_files(selected_paths)
        if missing:
            raise ValueError('paired static execution requires explicit tool: ' + ', '.join(missing))
        scope = current_managed_native_store()
        standalone = scope is None
        if standalone:
            source_assets = {source_asset}
            for previous in (saved_model, saved_samples):
                if previous is not None and previous['asset_id'] is not None:
                    source_assets.add(previous['asset_id'])
            scope = guards.enter_context(standalone_native_store(artifact_store, task_key='paired-static:' + run_id,
                budget=committed_new_bytes, required_assets=tuple(sorted(source_assets))))
        result = run_managed_stage(context, descriptor=dict(project='instrument_assembly', mode='paired_accelerator_static_field',
                software=['SIMION 2020', 'COMSOL 6.4', 'MATLAB R2025b']), run_id=run_id,
            payload=dict(qualification='descriptive_only_no_equivalence_tolerance', comsol_source=source_kind),
            committed_new_bytes=committed_new_bytes, commitment_inputs=commitments, retention=stage['artifact_retention'],
            expected_operation_ids=[*native_operations, 'paired_analysis'],
            operation_dependencies={'paired_analysis': native_operations},
            action=partial(_action, caller_record=caller_record, request_record=request_record,
                prepared_model_record=model_record, prepared_model_reference=reference, source_asset=source_asset,
                source_base=request_path.parent, limits=stage['limits'], sample_fact_decoders=decoders,
                run_comsol=run_comsol, saved_model=saved_model, saved_samples=saved_samples),
            action_record=file_record(Path(__file__).resolve(), 'required_evidence'), artifact_store=artifact_store,
            source_references=[{'manifest_record': reference['manifest']}],
            completion_api=no_particle_batch_completion_api, use_short_execution_path=True)
        if standalone:
            scope['reported_status'] = result['status']
    if standalone:
        published = scope['published_path']
        return dict(result, store_run_id=scope['parent_run_id'],
                    store_run_path=str(published) if published is not None else None)
    return result


def _freeze(session, source, name):
    target = session.declare_file(session.input_dir/name, 'required_evidence')
    target.parent.mkdir(parents=True, exist_ok=True)
    frozen = freeze_file(Path(source['path']), target, retention_role='required_evidence')
    frozen.pop('source_path',None)
    if any(frozen[key] != source[key] for key in ('bytes','sha256')):
        raise ValueError('paired frozen source differs: '+name)
    session.add_input(name.replace('/','_').replace('.','_'), frozen)
    return target, frozen


def _action(session, *, caller_record, request_record, prepared_model_record, prepared_model_reference,
            source_asset, source_base, limits, sample_fact_decoders, run_comsol, saved_model=None, saved_samples=None):
    if set(sample_fact_decoders) != {'comsol', 'simion'}:
        raise ValueError('paired sampling requires both exact decoder sources')
    for name, record in sample_fact_decoders.items():
        _freeze(session, record, 'sample_fact_decoders/' + name + '.py')
    _freeze(session,caller_record,'paired_calculation.py')
    request_path,_ = _freeze(session,request_record,'request.json')
    _freeze(session, prepared_model_reference['manifest'], 'sources/prepared_model_manifest.json')
    frozen_model, _ = _freeze(session, prepared_model_record, 'sources/prepared_model.json')
    current_managed_native_store()['required_source_assets'].add(source_asset)
    output = session.input_dir/'bvp'; output.mkdir(parents=True,exist_ok=True)
    for name in ('paired_accelerator.gem','paired_accelerator_geometry.json',
                 'paired_accelerator_field_points.parquet','paired_accelerator_static_field_plan.json'):
        session.declare_file(output/name,'required_evidence')
    plan = prepare(request_path, output, prepared_model_path=frozen_model,
        prepared_model_reference=prepared_model_reference, source_base_dir=source_base)
    if saved_model is not None:
        previous=json.loads(Path(saved_model['plan']['path']).read_text(encoding='utf8'))
        if paired_comsol_inputs(previous)!=paired_comsol_inputs(plan):
            raise ValueError('saved COMSOL field common BVP differs')
        if saved_model['asset_id'] is not None:
            current_managed_native_store()['required_source_assets'].add(saved_model['asset_id'])
    saved_frame = None
    if saved_samples is not None:
        previous=json.loads(Path(saved_samples['plan']['path']).read_text(encoding='utf8'))
        if paired_comsol_inputs(previous)!=paired_comsol_inputs(plan):
            raise ValueError('saved COMSOL samples common BVP differs')
        saved_frame = validate_samples(plan,Path(saved_samples['samples']['path']), representation=saved_samples['sample_format'])
        if saved_samples['asset_id'] is not None:
            current_managed_native_store()['required_source_assets'].add(saved_samples['asset_id'])
    plan_path = output/'paired_accelerator_static_field_plan.json'
    plan_record = file_record(plan_path,'required_evidence')
    gem_record = file_record(output/'paired_accelerator.gem','required_evidence')
    points_record = file_record(output/'paired_accelerator_field_points.parquet','required_evidence')
    for name,record in (('paired_plan',plan_record),('paired_gem',gem_record),('paired_points',points_record),
                        ('paired_geometry',file_record(output/'paired_accelerator_geometry.json','required_evidence'))):
        session.add_input(name,record)
    simion_resources = {}
    for role,name in _SIMION.items():
        source = file_record(native_resource_path(name),'required_evidence')
        target,_ = _freeze(session,source,'simion_resources/'+name)
        simion_resources[role] = target
    simion = run_paired_static_simion(session,operation_id='paired_simion',plan_record=plan_record,
        gem_record=gem_record,points_record=points_record,resources=simion_resources,limits=limits)
    if run_comsol is not None:
        samples, native_facts, model, solution = run_comsol(session,
            plan=plan, plan_path=plan_path, plan_record=plan_record, points_record=points_record,
            limits=limits, validate_points=validate_common_points, saved_model=saved_model)
    else:
        comsol_dir=session.run_dir/'comsol';comsol_dir.mkdir(parents=True,exist_ok=True)
        samples=session.declare_file(comsol_dir/'comsol_field_samples.parquet','required_evidence')
        native_facts=session.declare_file(comsol_dir/'comsol_field_native_facts.json','required_evidence')
        from msplatform.io.paired_field_samples import write_paired_field_samples

        write_paired_field_samples(samples, saved_frame, sampler='comsol', coordinate_frame=plan['coordinate_frame'])
        source = saved_samples['facts']
        frozen=freeze_file(Path(source['path']),native_facts,retention_role='required_evidence')
        if any(frozen[key]!=source[key] for key in ('bytes','sha256')):
            raise ValueError('paired saved sample changed while freezing')
    validate_samples(plan,samples, representation='parquet')
    comparison = session.result_dir/'comparison'
    products = [session.declare_file(comparison/name,'required_evidence') for name in (
        'accelerator_vector_field_comparison.parquet','accelerator_vector_field_metrics.json',
        'accelerator_vector_field_comparison.png')]
    session.run_process('paired_analysis',executable=session.context.python_executable,
        arguments=['-I','-B','-m','msplatform.applications.vector_field_samples',str(samples),
                   str(simion['sample_record']['path']),'--comsol-format','parquet','--simion-format','parquet','--output',str(comparison)],
        role='GATE',stage='postprocess',limits=limits,
        immutable_input_records=[file_record(samples,'required_evidence'),simion['sample_record']])
    outputs=[samples,native_facts,*products,session.result_dir/'paired_simion.json',
             Path(simion['sample_record']['path']),Path(simion['facts_record']['path'])]
    if saved_samples is None and (saved_model is None or saved_model['source_stage']=='prepared_saved'):
        outputs.extend((model,solution))
    return dict(status='success',summary=dict(role='paired_oa_static_comparison',
        qualification='descriptive_only_no_equivalence_tolerance',simion_cache=simion['cache_disposition'],
        simion_native_count=simion['native_count'],comsol_native_count=0 if saved_samples else 1,
        comsol_source=('completed_samples' if saved_samples else 'fresh_solve' if saved_model is None else saved_model['source_stage'])),output_paths=outputs,
        required_output_paths=outputs,retention_preserve_paths=[],manifest_extra_fields={})
