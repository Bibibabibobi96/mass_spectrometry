"""Store owners for the explicit MR native-condition and ordered campaign."""
from __future__ import annotations

import argparse
from contextlib import ExitStack
from contextvars import copy_context
from functools import partial
from importlib.resources import files
import json
import os
from pathlib import Path
import sys
from threading import Event, Thread
from typing import Any, Iterable, Mapping

from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.execution.context import ExecutionContext
from msplatform.execution.owner import (
    current_managed_native_store,
    recover_managed_native_store_stage,
    run_managed_stage,
    standalone_native_store,
)
from msplatform.execution.processes import ProcessExecutionError
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.execution.resources import resource_path
from msplatform.execution.retention import classify_file
from msplatform.execution.stage_policy import read_stage_policy
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import file_record
from msplatform.storage import ArtifactStore

_PROJECT = 'multi_reflection_tof'
_SOFTWARE = ['SIMION 2020', 'Python 3.11']


def _resource(name: str) -> Path:
    return Path(str(files('msplatform.workflows').joinpath('resources/'+name))).resolve(strict=True)


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding='utf-8-sig'))


def _unique_records(records: Iterable[dict]) -> list[dict]:
    return list({str(Path(record['path']).resolve()): record for record in records}.values())


def _unique_paths(paths: Iterable[Path]) -> list[Path]:
    return list(dict.fromkeys(Path(path).resolve(strict=True) for path in paths))


def _legacy_artifact_root(context_path: Path) -> Path:
    value = _read_json(context_path).get('legacy_artifact_root')
    if not isinstance(value, str) or not value or not Path(value).is_absolute():
        raise ValueError('condition context requires an absolute legacy_artifact_root for its existing MR children')
    return Path(value)


def _context_sources(context_path: Path) -> list[Path]:
    """Resolve only the explicit paths in the existing condition context."""
    document = _read_json(context_path)
    base = context_path.parent
    paths = []
    for name, value in document.items():
        if not isinstance(value, str) or not value:
            continue
        if name.endswith(('_path', '_manifest')) or name in {
                'geometry_review_run_path', 'native_corridor_bank_run_path'}:
            path = Path(value)
            paths.append(path if path.is_absolute() else base/path)
    return _unique_paths(paths)


def _condition_store_budget(context_path: Path, default: int) -> int:
    value = _read_json(context_path).get('native_store_budget_bytes', default)
    if type(value) is not int or value < default:
        raise ValueError('native_store_budget_bytes must be an integer no smaller than the stage-policy reservation')
    return value


def _receipt(store: ArtifactStore, scope: dict, run_id: str, result: dict | None) -> dict:
    value = dict(result or {}, run_id=run_id, store_run_id=scope['parent_run_id'],
        store_run_path=str(scope['published_path']) if scope['published_path'] else None)
    if 'manifest' not in value:
        with store._db() as db:
            row = db.execute('SELECT asset_id FROM native_run_ids WHERE run_id=?', (run_id,)).fetchone()
        if row is not None:
            asset = store.asset_status(row[0])
            value['manifest'] = file_record(asset['path']/'runs'/run_id/'run_manifest.json', 'required_evidence')
    if 'manifest' in value:
        value['run_directory'] = str(Path(value['manifest']['path']).parent)
        value['summary'] = str(Path(value['manifest']['path']).parent/'summary.json')
    return value


def _write_receipt(path: Path | None, store: ArtifactStore, scope: dict | None,
                   run_id: str, result: dict | None) -> None:
    if path is not None and scope is not None:
        write_json_atomic(path, _receipt(store, scope, run_id, result))


def _append_arguments(argv: list[str], arguments: Mapping[str, Any]) -> None:
    for name, value in arguments.items():
        if value is None or value == '':
            continue
        option = '-'+name
        if isinstance(value, bool):
            if value:
                argv.append(option)
        elif isinstance(value, (list, tuple)):
            argv.append(option)
            argv.extend(str(item) for item in value)
        else:
            argv.extend([option, str(value)])


def _declare_action_files(session, include_all: bool = False) -> list[Path]:
    for path in session.artifact_run_dir.rglob('*'):
        if path.is_file() and path != session.artifact_run_dir/'run_manifest.json' and str(path) not in session.file_roles:
            session.declare_file(path, classify_file(path))
    if include_all:
        return [path for path in session.artifact_run_dir.rglob('*')
                if path.is_file() and path != session.artifact_run_dir/'run_manifest.json']
    return [path for path in (session.artifact_run_dir/'summary.json', *session.result_dir.rglob('*'),
            *session.log_dir.rglob('*')) if path.is_file()]


def _action_result(session, summary: dict, status: str, include_all: bool = False) -> dict:
    outputs = _declare_action_files(session, include_all=include_all)
    return dict(status=status, summary=summary, output_paths=outputs,
        required_output_paths=[session.artifact_run_dir/'summary.json'],
        retention_preserve_paths=[], manifest_extra_fields={})


def _serve_oa_mr_requests(context: ExecutionContext, artifact_store: ArtifactStore,
                          session, directory: Path, stop: Event,
                          workpoint_options: Mapping[str, Any] | None = None) -> None:
    from msplatform.workflows.oa_mr.store_workflow import run_oa_mr

    while True:
        pending = [path for path in sorted(directory.glob('*.request.json'))
                   if not Path(str(path)+'.complete').is_file()]
        for request in pending:
            envelope = _read_json(request)
            source = Path(envelope['request_path']).resolve(strict=True)
            output = Path(envelope['output_path']).resolve()
            if (not source.is_relative_to(session.artifact_run_dir)
                    or not output.is_relative_to(session.artifact_run_dir)):
                raise ValueError('OA–MR broker request escapes its workpoint run')
            try:
                child_kind = envelope.get('kind')
                if child_kind is None:
                    result = run_oa_mr(context=context, artifact_store=artifact_store, request_path=source)
                else:
                    if workpoint_options is None:
                        raise ValueError('Scientific child broker is not configured')
                    child_arguments = _read_json(source)
                    child_options = workpoint_options
                    if child_kind == 'workpoint':
                        script_name, mode = 'run_downstream_workpoint_iteration.ps1', 'downstream_fixed_grid_workpoint_iteration'
                    elif child_kind == 'source_publication':
                        script_name, mode = 'run_publish_bunch_source.ps1', 'deterministic_bunch_source_materialization'
                    elif child_kind == 'fixed_grid':
                        script_name, mode = 'run_downstream_fixed_grid_workpoint.ps1', 'downstream_fixed_grid_workpoint'
                    elif child_kind == 'screening':
                        script_name, mode = 'run_native_corridor_bunch_screening.ps1', 'native_corridor_candidate_bunch_screening'
                    elif child_kind in {'field_comsol', 'field_simion'}:
                        if child_kind == 'field_comsol':
                            from msplatform.backends.comsol.corridor_field import compile_request
                            script_name, mode = 'backends/comsol/launcher/run_corridor_field_provider.ps1', 'same_mesh_ps_field_provider'
                        else:
                            from msplatform.backends.simion.native_static_field_provider import compile_request
                            script_name, mode = 'backends/simion/resources/run_native_static_field_provider.ps1', 'native_static_field_provider'
                        provider_plan = compile_request(_read_json(Path(child_arguments['RequestPath']).resolve(strict=True)))
                        child_options = dict(workpoint_options,
                            committed_new_bytes=int(provider_plan['committed_new_bytes' if child_kind == 'field_simion' else 'artifact_budget_bytes']),
                            retention=(dict(provider_plan['artifact_retention']) if child_kind == 'field_comsol' else
                                dict(policy_version=1, **{'class': 'solver_review'},
                                     reason='Native static PA payloads retained for downstream consumers.')))
                    else:
                        raise ValueError('Unknown scientific child broker kind')
                    result = _run_store_child(context, artifact_store=artifact_store,
                        script_name=script_name, mode=mode, run_id=child_arguments['RunId'],
                        arguments=child_arguments, **child_options)
                    result = dict(result, run_id=child_arguments['RunId'])
            except BaseException as failure:
                result = dict(status='failed', error=dict(type=type(failure).__name__,
                    message=str(failure), notes=list(getattr(failure, '__notes__', ()))))
            write_json_atomic(output, result)
            write_json_atomic(Path(str(request)+'.complete'), dict(output=str(output)))
        stop.wait(0.05)
        if stop.is_set() and not pending:
            break


def _invoke_powershell(session, *, operation_id: str, script: Path, arguments: Mapping[str, Any],
                       limits: Mapping[str, Any], source_records: list[dict],
                       oa_mr_broker: bool = False,
                       workpoint_broker: Mapping[str, Any] | None = None) -> dict:
    package = session.declare_file(session.input_dir/(operation_id+'_package.json'), 'required_evidence')
    write_json_atomic(package, dict(run_dir=str(session.run_dir), artifact_run_dir=str(session.artifact_run_dir),
        input_dir=str(session.input_dir), result_dir=str(session.result_dir), log_dir=str(session.log_dir),
        run_config=str(session.run_config), summary=str(session.artifact_run_dir/'summary.json'),
        project_root=str(session.context.workspace), capacity_session=session.capacity_session))
    session.add_input(operation_id+'_package', file_record(package, 'required_evidence'))
    argv = ['-NoProfile', '-NonInteractive', '-File', str(script), '-PackagePath', str(package)]
    _append_arguments(argv, arguments)
    records = [file_record(script, 'required_evidence'), file_record(package, 'required_evidence'), *source_records]
    stop = Event()
    broker = None
    broker_directory = session.log_dir/'oa_mr_broker'
    environment = {}
    if oa_mr_broker or workpoint_broker is not None:
        broker_directory.mkdir(parents=True, exist_ok=True)
        environment['MASS_SPECTROMETRY_OA_MR_BROKER_DIRECTORY'] = str(broker_directory)
        store = current_managed_native_store()['store']
        invocation = copy_context()
        broker = Thread(target=lambda: invocation.run(_serve_oa_mr_requests,
            session.context, store, session, broker_directory, stop, workpoint_broker),
            name='mr-oa-mr-scientific-actions', daemon=True)
        broker.start()
    try:
        try:
            session.run_process(operation_id, executable=session.context.powershell_executable,
                arguments=argv, role='GATE', stage='mr_native_condition', limits=limits,
                environment=environment, immutable_input_records=_unique_records(records))
        finally:
            stop.set()
            if broker is not None:
                broker.join(30)
                if broker.is_alive():
                    raise RuntimeError('OA–MR scientific-action broker did not drain')
    except ProcessExecutionError as failure:
        summary_path = session.artifact_run_dir/'summary.json'
        if not summary_path.is_file():
            failure.failure_output_paths = _declare_action_files(session)
            raise
        summary = _read_json(summary_path)
        if summary.get('status') != 'failed':
            failure.failure_output_paths = _declare_action_files(session)
            raise
        return summary
    return _read_json(session.artifact_run_dir/'summary.json')


def _powershell_action(session, *, operation_id: str, script: Path, arguments: Mapping[str, Any],
                       limits: Mapping[str, Any], source_records: list[dict],
                       oa_mr_broker: bool = False,
                       workpoint_broker: Mapping[str, Any] | None = None) -> dict:
    summary = _invoke_powershell(session, operation_id=operation_id, script=script,
        arguments=arguments, limits=limits, source_records=source_records, oa_mr_broker=oa_mr_broker,
        workpoint_broker=workpoint_broker)
    return _action_result(session, summary, 'failed' if summary.get('status') == 'failed' else 'success',
        include_all=operation_id == 'field_action')


def _child_records(arguments: Mapping[str, Any]) -> list[dict]:
    records = []

    def add(value):
        if isinstance(value, (list, tuple)):
            for item in value:
                add(item)
        elif isinstance(value, (str, Path)) and value:
            path = Path(value)
            if path.is_file():
                records.append(file_record(path.resolve(), 'required_evidence'))

    for value in arguments.values():
        add(value)
    return _unique_records(records)


def _run_store_child(context: ExecutionContext, *, artifact_store: ArtifactStore, script_name: str,
                     mode: str, run_id: str, arguments: Mapping[str, Any], policy: Mapping[str, Any],
                     retention: Mapping[str, Any], limits: Mapping[str, Any], committed_new_bytes: int) -> dict:
    scope = current_managed_native_store()
    if scope is None or scope['store'] is not artifact_store:
        raise ValueError('MR scientific children require the active condition Store scope')
    script = (Path(str(files('msplatform').joinpath(script_name))).resolve(strict=True)
              if script_name.startswith('backends/') else _resource(script_name))
    records = _child_records(arguments)
    operation = ('candidate_action' if mode == 'native_candidate_end_to_end_chain'
                 else 'workpoint_action' if mode == 'downstream_fixed_grid_workpoint_iteration'
                 else 'source_action' if mode == 'deterministic_bunch_source_materialization'
                 else 'fixed_grid_action' if mode == 'downstream_fixed_grid_workpoint'
                 else 'screening_action' if mode == 'native_corridor_candidate_bunch_screening'
                 else 'field_action' if mode in {'same_mesh_ps_field_provider', 'native_static_field_provider'}
                 else 'coverage_action' if mode.endswith('coverage') else 'continuation_action')
    software = (['SIMION 2020', 'Python 3.11', 'NumPy'] if operation in {'candidate_action', 'workpoint_action'}
                else ['Python 3.11', 'NumPy'] if operation == 'fixed_grid_action'
                else ['Python 3.11'] if operation == 'source_action'
                else ['SIMION 2020', 'Python 3.11'] if operation == 'screening_action'
                else ['COMSOL=6.4', 'MATLAB=R2025b', 'Python 3.11'] if mode == 'same_mesh_ps_field_provider'
                else ['SIMION 2020', 'Python 3.11'] if mode == 'native_static_field_provider'
                else ['Python 3.11', 'SciPy'])
    return run_managed_stage(context, descriptor=dict(project=_PROJECT, mode=mode,
        software=software), run_id=run_id,
        payload=dict(store_managed=True, scientific_child=mode), committed_new_bytes=committed_new_bytes,
        commitment_inputs=[policy, file_record(script, 'required_evidence'), *records], retention=retention,
        expected_operation_ids=[operation], operation_dependencies={},
        action=partial(_powershell_action, operation_id=operation, script=script, arguments=arguments,
                       limits=limits, source_records=records,
                       oa_mr_broker=(operation in {'candidate_action', 'workpoint_action', 'screening_action'}),
                       workpoint_broker=(dict(policy=policy, retention=retention, limits=limits,
                           committed_new_bytes=committed_new_bytes)
                           if operation in {'candidate_action', 'workpoint_action', 'screening_action'} else None)),
        action_record=file_record(Path(__file__).resolve(), 'required_evidence'),
        use_short_execution_path=True, completion_api=no_particle_batch_completion_api,
        artifact_store=artifact_store)


def _forbidden_context_arguments(document: Mapping[str, Any], forbidden: set[str]) -> None:
    overlap = sorted(forbidden & set(document))
    if overlap:
        raise ValueError('Condition context may not override orchestrator argument: '+', '.join(overlap))


def _run_prism_sequence(session, *, context: ExecutionContext, artifact_store: ArtifactStore,
                        script: Path, arguments: Mapping[str, Any], limits: Mapping[str, Any],
                        source_records: list[dict], policy: Mapping[str, Any], retention: Mapping[str, Any],
                        committed_new_bytes: int, state_path: Path, candidate_state_path: Path,
                        workpoint_state_path: Path) -> dict:
    prepare = dict(arguments, Phase='prepare', ConditionStatePath=state_path,
                   ConditionCandidateStatePath=candidate_state_path,
                   ConditionWorkpointStatePath=workpoint_state_path)
    summary = _invoke_powershell(session, operation_id='condition_prepare', script=script,
        arguments=prepare, limits=limits, source_records=source_records)
    if summary.get('status') == 'failed':
        return summary
    state = _read_json(state_path)
    condition_document = _read_json(Path(arguments['ContextPath']))
    stamp = str(arguments['RunId']).split('__', 1)[0]
    coverage_arguments = dict(condition_document['coverage_arguments'])
    _forbidden_context_arguments(coverage_arguments, {
        'ExactKRunManifest', 'StripeSeedRunManifest', 'FixedMirrorStripeRunManifest',
        'AcceleratorExitRunManifest', 'ContractPath', 'RunId', 'WorkspaceRoot', 'ArtifactRoot', 'PythonExe'})
    coverage_arguments.update(AcceleratorComponentContractPath=state['frozenOaComponentContract'],
        AcceleratorGeometryProfileId=state['oaGeometryProfileId'],
        FixedMirrorStripeRunManifest=state['stripeManifest'],
        AcceleratorExitRunManifest=state['safeExitManifest'], ContractPath=state['conditionContract'],
        RunId=stamp+'__analysis__python__mrtof-condition-prism-coverage', PythonExe=context.python_executable)
    coverage = _run_store_child(context, artifact_store=artifact_store,
        script_name='two_prism_segmented_coverage_action.ps1',
        mode='two_prism_segmented_voltage_branch_coverage', run_id=coverage_arguments['RunId'],
        arguments=coverage_arguments, policy=policy, retention=retention, limits=limits,
        committed_new_bytes=committed_new_bytes)
    if coverage['status'] != 'success':
        return dict(schema_version=1, role='mrtof_native_candidate_single_condition_summary',
            status='failed', failure_stage='pair_specific_coverage',
            reason=_read_json(Path(coverage['run_directory'])/'summary.json').get('reason', 'Coverage child failed'))
    continuation_arguments = dict(condition_document['continuation_arguments'])
    _forbidden_context_arguments(continuation_arguments, {
        'CoverageRunManifest', 'ExpectedTopologySignatureSha256', 'SolveMode', 'InitialP1V',
        'InitialP2LowerV', 'InitialP2UpperV', 'P1MinimumV', 'P1MaximumV', 'P2MinimumV',
        'P2MaximumV', 'RunId', 'WorkspaceRoot', 'ArtifactRoot', 'PythonExe'})
    continuation_arguments.update(CoverageRunManifest=coverage['manifest']['path'],
        RunId=stamp+'__analysis__python__mrtof-condition-prism-continuation', PythonExe=context.python_executable)
    continuation = _run_store_child(context, artifact_store=artifact_store,
        script_name='two_prism_segmented_continuation_action.ps1',
        mode='two_prism_segmented_voltage_branch_continuation', run_id=continuation_arguments['RunId'],
        arguments=continuation_arguments, policy=policy, retention=retention, limits=limits,
        committed_new_bytes=committed_new_bytes)
    if continuation['status'] != 'success':
        return dict(schema_version=1, role='mrtof_native_candidate_single_condition_summary',
            status='failed', failure_stage='pair_specific_continuation',
            reason=_read_json(Path(continuation['run_directory'])/'summary.json').get('reason', 'Continuation child failed'))
    resume = dict(arguments, Phase='resume', ConditionStatePath=state_path,
        ConditionCandidateStatePath=candidate_state_path, ConditionWorkpointStatePath=workpoint_state_path,
        CoverageRunManifest=coverage['manifest']['path'], ContinuationRunManifest=continuation['manifest']['path'])
    return _invoke_powershell(session, operation_id='condition_resume', script=script,
        arguments=resume, limits=limits, source_records=[*source_records,
            file_record(state_path, 'required_evidence'), coverage['manifest'], continuation['manifest']])


def _condition_action(session, *, context: ExecutionContext, artifact_store: ArtifactStore,
                      script: Path, arguments: Mapping[str, Any], limits: Mapping[str, Any],
                      source_records: list[dict], policy: Mapping[str, Any], retention: Mapping[str, Any],
                      committed_new_bytes: int, phased_prism: bool) -> dict:
    needs_candidate = not arguments.get('CandidateReuseRunManifest')
    needs_workpoint = needs_candidate and not arguments.get('QualifiedWorkpointRunPath')
    candidate_state_path = session.declare_file(
        session.input_dir/'condition_candidate_handoff.json', 'required_evidence')
    workpoint_state_path = session.declare_file(
        session.input_dir/'condition_workpoint_handoff.json', 'required_evidence')
    if phased_prism:
        state_path = session.declare_file(session.input_dir/'condition_prism_handoff.json', 'required_evidence')
        summary = _run_prism_sequence(session, context=context, artifact_store=artifact_store,
            script=script, arguments=arguments, limits=limits, source_records=source_records,
            policy=policy, retention=retention, committed_new_bytes=committed_new_bytes,
            state_path=state_path, candidate_state_path=candidate_state_path,
            workpoint_state_path=workpoint_state_path)
    else:
        complete = dict(arguments, Phase='complete', ConditionCandidateStatePath=candidate_state_path,
                        ConditionWorkpointStatePath=workpoint_state_path)
        summary = _invoke_powershell(session, operation_id='condition_action', script=script,
            arguments=complete, limits=limits, source_records=source_records)
    if summary.get('status') == 'failed':
        write_json_atomic(session.artifact_run_dir/'summary.json', summary)
        return _action_result(session, summary, 'failed')
    if needs_workpoint:
        if workpoint_state_path.is_file():
            workpoint_state = _read_json(workpoint_state_path)
            workpoint_arguments = dict(workpoint_state['workpoint_arguments'])
            workpoint = _run_store_child(context, artifact_store=artifact_store,
                script_name='run_downstream_workpoint_iteration.ps1',
                mode='downstream_fixed_grid_workpoint_iteration', run_id=workpoint_arguments['RunId'],
                arguments=workpoint_arguments, policy=policy, retention=retention, limits=limits,
                committed_new_bytes=committed_new_bytes)
            if workpoint['status'] != 'success':
                summary = dict(schema_version=1, role='mrtof_native_candidate_single_condition_summary',
                    status='failed', failure_stage='n1_workpoint', reason='Workpoint child failed')
                write_json_atomic(session.artifact_run_dir/'summary.json', summary)
                return _action_result(session, summary, 'failed')
            after = dict(arguments, Phase='resume', ConditionStatePath=workpoint_state_path,
                ConditionCandidateStatePath=candidate_state_path, ConditionWorkpointStatePath=workpoint_state_path,
                QualifiedWorkpointRunPath=workpoint['run_directory'], WorkpointStoreHandoff=True,
                CoverageRunManifest=workpoint_state['coverageManifest'],
                ContinuationRunManifest=workpoint_state['continuationManifest'])
            summary = _invoke_powershell(session, operation_id='condition_after_workpoint', script=script,
                arguments=after, limits=limits, source_records=[*source_records,
                    file_record(workpoint_state_path, 'required_evidence'), workpoint['manifest']])
        else:
            write_json_atomic(candidate_state_path, dict(final_summary=summary))
            after = dict(arguments, Phase='finalize', ConditionCandidateStatePath=candidate_state_path)
            summary = _invoke_powershell(session, operation_id='condition_after_workpoint', script=script,
                arguments=after, limits=limits, source_records=[*source_records,
                    file_record(candidate_state_path, 'required_evidence')])
        if summary.get('status') == 'failed':
            write_json_atomic(session.artifact_run_dir/'summary.json', summary)
            return _action_result(session, summary, 'failed')
    if not needs_candidate:
        return _action_result(session, summary, 'success')
    if not candidate_state_path.is_file():
        write_json_atomic(candidate_state_path, dict(final_summary=summary))
    elif 'final_summary' in _read_json(candidate_state_path):
        pass
    else:
        candidate_state = _read_json(candidate_state_path)
        candidate_arguments = dict(candidate_state['candidate_arguments'])
        candidate = _run_store_child(context, artifact_store=artifact_store,
            script_name='run_native_candidate_chain.ps1', mode='native_candidate_end_to_end_chain',
            run_id=candidate_arguments['RunId'], arguments=candidate_arguments, policy=policy,
            retention=retention, limits=limits, committed_new_bytes=committed_new_bytes)
        candidate_summary = _read_json(Path(candidate['run_directory'])/'summary.json')
        if (candidate['status'] != 'success' or candidate_summary.get('status') != 'success'
                or not candidate_summary.get('workflow_outcome')):
            summary = dict(schema_version=1, role='mrtof_native_candidate_single_condition_summary',
                status='failed', failure_stage='native_candidate',
                reason=candidate_summary.get('reason', 'Native Candidate child did not publish a supported terminal outcome.'))
            write_json_atomic(session.artifact_run_dir/'summary.json', summary)
            return _action_result(session, summary, 'failed')
        candidate_state.update(candidate_manifest=candidate['manifest'], candidate_summary=candidate_summary)
        write_json_atomic(candidate_state_path, candidate_state)
    finalize = dict(arguments, Phase='finalize', ConditionCandidateStatePath=candidate_state_path)
    records = [*source_records, file_record(candidate_state_path, 'required_evidence')]
    if candidate_state_path.is_file() and 'candidate_manifest' in _read_json(candidate_state_path):
        records.append(_read_json(candidate_state_path)['candidate_manifest'])
    summary = _invoke_powershell(session, operation_id='condition_finalize', script=script,
        arguments=finalize, limits=limits, source_records=records)
    return _action_result(session, summary, 'failed' if summary.get('status') == 'failed' else 'success')


def run_native_condition(context: ExecutionContext, *, artifact_store: ArtifactStore,
                         condition_path: Path, context_path: Path, composition_plan_path: Path,
                         run_id: str, artifact_root: Path, local_scope_path: Path | None = None,
                         receipt_path: Path | None = None, **reuse: Any) -> dict:
    """Run one real MR condition; prism and candidate children share its Store scope."""
    stage, policy = read_stage_policy(context, 'mr_native_condition')
    primary = _unique_paths([condition_path, context_path, composition_plan_path,
                             *([local_scope_path] if local_scope_path is not None else [])])
    script = _resource('native_candidate_condition_action.ps1')
    context_values = _context_sources(Path(context_path).resolve(strict=True))
    reuse_paths = [Path(value) for value in reuse.values() if isinstance(value, (str, Path)) and value]
    protected = _unique_paths([*primary, *context_values, *reuse_paths])
    records = [file_record(path, 'required_evidence') for path in primary]
    budget = _condition_store_budget(Path(context_path).resolve(strict=True),
        stage['limits']['transient_run_directory_bytes'])
    scope = None
    try:
        with ExitStack() as guards:
            for record in records:
                guards.enter_context(guarded_file_identity(Path(record['path']), expected_bytes=record['bytes'],
                                                           expected_sha256=record['sha256']))
            with standalone_native_store(artifact_store, task_key='mr-native-condition:'+run_id,
                                         budget=budget) as scope:
                arguments = dict(ConditionPath=primary[0], ContextPath=primary[1], RunId=run_id,
                    WorkspaceRoot=context.workspace, ArtifactRoot=Path(artifact_root).absolute(),
                    CompositionPlanPath=primary[2], PythonExe=context.python_executable,
                    StoreRoot=artifact_store.root, SimionExe=context.tools.get('simion'),
                    LocalScopePath=primary[3] if len(primary) > 3 else None,
                    **{''.join(part.title() for part in name.split('_')): value
                       for name, value in reuse.items()})
                phased_prism = not (reuse.get('stripe_reuse_run_manifest')
                                    and reuse.get('continuation_reuse_run_manifest'))
                needs_candidate = not reuse.get('candidate_reuse_run_manifest')
                needs_workpoint = needs_candidate and not reuse.get('qualified_workpoint_run_path')
                operations = (['condition_prepare', 'condition_resume'] if phased_prism
                              else ['condition_action'])
                dependencies = {'condition_resume': ['condition_prepare']} if phased_prism else {}
                if needs_workpoint:
                    operations.append('condition_after_workpoint')
                    dependencies['condition_after_workpoint'] = [operations[-2]]
                if needs_candidate:
                    operations.append('condition_finalize')
                    dependencies['condition_finalize'] = [operations[-2]]
                result = run_managed_stage(context, descriptor=dict(project=_PROJECT,
                    mode='native_candidate_single_condition', software=_SOFTWARE), run_id=run_id,
                    payload=dict(store_managed=True, legacy_science_artifact_root=str(Path(artifact_root).absolute())),
                    committed_new_bytes=budget, commitment_inputs=[policy,
                        file_record(script, 'required_evidence'), *records], retention=stage['artifact_retention'],
                    expected_operation_ids=operations, operation_dependencies=dependencies,
                    action=partial(_condition_action, context=context, artifact_store=artifact_store,
                                   script=script, arguments=arguments, limits=stage['limits'],
                                   source_records=records, policy=policy, retention=stage['artifact_retention'],
                                   committed_new_bytes=budget, phased_prism=phased_prism),
                    action_record=file_record(Path(__file__).resolve(), 'required_evidence'),
                    protected_paths=protected, use_short_execution_path=True,
                    completion_api=no_particle_batch_completion_api, artifact_store=artifact_store)
                scope['reported_status'] = result['status']
                _write_receipt(receipt_path, artifact_store, scope, run_id, result)
            return _receipt(artifact_store, scope, run_id, result)
    except BaseException:
        _write_receipt(receipt_path, artifact_store, scope, run_id, None)
        raise


def _campaign_action(session, *, script: Path, arguments: Mapping[str, Any],
                     limits: Mapping[str, Any], source_records: list[dict], checkpoint: Path) -> dict:
    package = session.declare_file(session.input_dir/'campaign_package.json', 'required_evidence')
    write_json_atomic(package, dict(run_dir=str(session.run_dir), artifact_run_dir=str(session.artifact_run_dir),
        input_dir=str(session.input_dir), result_dir=str(session.result_dir), log_dir=str(session.log_dir),
        run_config=str(session.run_config), summary=str(session.run_dir/'summary.json')))
    session.add_input('campaign_package', file_record(package, 'required_evidence'))
    argv = ['-NoProfile', '-NonInteractive', '-File', str(script), '-PackagePath', str(package)]
    for name, value in arguments.items():
        if value is None or value == '':
            continue
        argv.extend(['-'+name, str(value)])
    failed = None
    try:
        session.run_process('campaign_action', executable=session.context.powershell_executable,
            arguments=argv, role='GATE', stage='mr_native_campaign', limits=limits,
            immutable_input_records=_unique_records([file_record(script, 'required_evidence'),
                file_record(package, 'required_evidence'), *source_records]))
    except ProcessExecutionError as failure:
        failed = failure
    if not checkpoint.is_file():
        if failed is not None:
            stderr = session.artifact_run_dir/'logs/operation_0001.stderr.log'
            if stderr.is_file():
                failed.add_note(stderr.read_text(encoding='utf-8', errors='replace')[-4000:])
            raise failed
        raise FileNotFoundError('campaign did not publish its checkpoint: '+str(checkpoint))
    state = _read_json(checkpoint)
    outputs = []
    for name, source in (('campaign_checkpoint.json', checkpoint),
                         ('campaign_comparison.json', Path(state.get('comparison_path', '')))):
        if source.is_file():
            target = session.declare_file(session.result_dir/name, 'required_evidence')
            target.write_bytes(source.read_bytes())
            outputs.append(target)
    summary_path = session.declare_file(session.artifact_run_dir/'summary.json', 'required_evidence')
    status = 'failed' if failed is not None else 'success'
    summary = dict(schema_version=1, role='mrtof_native_candidate_campaign_summary', status=status,
        campaign_status=state.get('status'), condition_count=len(state.get('conditions', [])),
        conditions=[dict(ordinal=row.get('ordinal'), terminal_state=row.get('terminal_state'),
            attempt_count=row.get('attempt_count'), run_manifest=row.get('run_manifest'),
            workflow_outcome=row.get('workflow_outcome')) for row in state.get('conditions', [])])
    if failed is not None:
        summary['failure_reason'] = str(failed)
    write_json_atomic(summary_path, summary)
    outputs.append(summary_path)
    return dict(status=status, summary=summary, output_paths=outputs, required_output_paths=outputs,
        retention_preserve_paths=[], manifest_extra_fields={})


def run_native_campaign(context: ExecutionContext, *, artifact_store: ArtifactStore, campaign_path: Path,
                        checkpoint_path: Path, condition_context_path: Path, composition_plan_path: Path,
                        artifact_root: Path, local_scope_path: Path | None = None,
                        condition_runner_path: Path | None = None, initial_provider_reuse_map_path: Path | None = None,
                        condition_reuse_map_path: Path | None = None, campaign_stamp: str | None = None,
                        simion_exe: Path | None = None, receipt_path: Path | None = None) -> dict:
    """Run or resume the ordered campaign; the first failed condition stops dispatch."""
    stage, policy = read_stage_policy(context, 'mr_native_campaign')
    script = _resource('native_candidate_campaign_action.ps1')
    runner = Path(condition_runner_path).resolve(strict=True) if condition_runner_path else Path(__file__).resolve()
    primary = [campaign_path, condition_context_path, composition_plan_path, script, runner]
    optional = [local_scope_path, initial_provider_reuse_map_path, condition_reuse_map_path]
    primary.extend(value for value in optional if value is not None)
    sources = _unique_paths(primary)
    records = [file_record(path, 'required_evidence') for path in sources]
    checkpoint = Path(checkpoint_path).absolute()
    budget = stage['limits']['transient_run_directory_bytes']
    campaign_run_id = _campaign_run_id(checkpoint, campaign_stamp)
    scope = None
    try:
        with ExitStack() as guards:
            for record in records:
                guards.enter_context(guarded_file_identity(Path(record['path']), expected_bytes=record['bytes'],
                                                           expected_sha256=record['sha256']))
            with standalone_native_store(artifact_store, task_key='mr-native-campaign:'+campaign_run_id,
                                         budget=budget) as scope:
                arguments = dict(CampaignPath=Path(campaign_path).resolve(), CheckpointPath=checkpoint,
                    WorkspaceRoot=context.workspace, ArtifactRoot=_legacy_artifact_root(Path(condition_context_path).resolve()),
                    ConditionRunnerPath=Path(condition_runner_path).resolve() if condition_runner_path else None,
                    ConditionContextPath=Path(condition_context_path).resolve(),
                    CompositionPlanPath=Path(composition_plan_path).resolve(), LocalScopePath=local_scope_path,
                    InitialProviderReuseMapPath=initial_provider_reuse_map_path,
                    ConditionReuseMapPath=condition_reuse_map_path, CampaignStamp=campaign_stamp,
                    PythonExe=context.python_executable, StoreRoot=artifact_store.root, SimionExe=simion_exe,
                    StagePolicyPath=context.stage_policy_path)
                result = run_managed_stage(context, descriptor=dict(project=_PROJECT,
                    mode='native_candidate_campaign', software=_SOFTWARE),
                    run_id=campaign_run_id, payload=dict(store_managed=True),
                    committed_new_bytes=budget, commitment_inputs=[policy, *records],
                    retention=stage['artifact_retention'], expected_operation_ids=['campaign_action'],
                    operation_dependencies={}, action=partial(_campaign_action, script=script, arguments=arguments,
                        limits=stage['limits'], source_records=records, checkpoint=checkpoint),
                    action_record=file_record(Path(__file__).resolve(), 'required_evidence'),
                    protected_paths=sources, use_short_execution_path=True,
                    completion_api=no_particle_batch_completion_api, artifact_store=artifact_store)
                scope['reported_status'] = result['status']
                _write_receipt(receipt_path, artifact_store, scope, campaign_run_id, result)
            return _receipt(artifact_store, scope, campaign_run_id, result)
    except BaseException:
        _write_receipt(receipt_path, artifact_store, scope, campaign_run_id, None)
        raise


def _campaign_run_id(checkpoint: Path, stamp: str | None) -> str:
    from datetime import datetime
    from uuid import uuid4
    selected = datetime.now().astimezone().strftime('%Y%m%d_%H%M%S')
    return selected+'__analysis__python__mrtof-native-campaign__'+uuid4().hex[:12]


def recover_native_condition_publication(*, store: ArtifactStore, store_run_id: str,
                                         context: ExecutionContext, stage_asset_id: str | None = None) -> dict:
    """Use the common stopped-stage and Store publication recovery only."""
    stage = (recover_managed_native_store_stage(store, stage_asset_id, context=context)
             if stage_asset_id is not None else False)
    run = store.recover_run_publication(store_run_id)
    return dict(stage_recovered=stage, run_recovered=run, run_status=store.run_status(store_run_id))


def _context(arguments) -> ExecutionContext:
    powershell = arguments.powershell_exe
    policy = arguments.stage_policy
    if policy is None:
        policy = Path(str(files('msplatform.components.multi_reflection_tof')
                        .joinpath('config/native_candidate_store_policy.json')))
    simion = Path(arguments.simion_exe).absolute() if arguments.simion_exe else Path(os.environ.get('ProgramFiles', 'C:/Program Files'))/'SIMION-2020/simion.exe'
    workspace = Path(arguments.workspace_root).absolute()
    return ExecutionContext(workspace=workspace, python_executable=Path(sys.executable).resolve(),
        powershell_executable=Path(powershell).resolve(), tools={'simion': simion.absolute()},
        host_state_path=workspace/'artifacts/platform/host_resources.sqlite3', policy_path=resource_path('host_resource_policy.json'),
        stage_policy_path=policy.absolute())


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest='action', required=True)
    condition = subparsers.add_parser('condition')
    condition.add_argument('--condition-path', type=Path, required=True)
    condition.add_argument('--context-path', type=Path, required=True)
    condition.add_argument('--composition-plan-path', type=Path, required=True)
    condition.add_argument('--local-scope-path', type=Path)
    condition.add_argument('--run-id', required=True)
    condition.add_argument('--receipt-path', type=Path)
    condition.add_argument('--provider-reuse-path', type=Path)
    condition.add_argument('--stripe-reuse-run-manifest', type=Path)
    condition.add_argument('--continuation-reuse-run-manifest', type=Path)
    condition.add_argument('--candidate-reuse-run-manifest', type=Path)
    condition.add_argument('--qualified-workpoint-run-path', type=Path)
    condition.add_argument('--accelerator-runtime-checkpoint', type=Path)
    condition.add_argument('--workpoint-resume-initial-manifest', type=Path)
    condition.add_argument('--workpoint-resume-parent-checkpoint', type=Path)
    condition.add_argument('--workpoint-resume-successful-child-manifest', type=Path)
    condition.add_argument('--artifact-root', type=Path)
    campaign = subparsers.add_parser('campaign')
    campaign.add_argument('--campaign-path', type=Path, required=True)
    campaign.add_argument('--checkpoint-path', type=Path, required=True)
    campaign.add_argument('--condition-context-path', type=Path, required=True)
    campaign.add_argument('--composition-plan-path', type=Path, required=True)
    campaign.add_argument('--local-scope-path', type=Path)
    campaign.add_argument('--condition-runner-path', type=Path)
    campaign.add_argument('--initial-provider-reuse-map-path', type=Path)
    campaign.add_argument('--condition-reuse-map-path', type=Path)
    campaign.add_argument('--campaign-stamp')
    campaign.add_argument('--receipt-path', type=Path)
    campaign.add_argument('--artifact-root', type=Path)
    for sub in (condition, campaign):
        sub.add_argument('--workspace-root', type=Path, required=True)
        sub.add_argument('--store-root', type=Path, required=True)
        sub.add_argument('--powershell-exe', required=True)
        sub.add_argument('--stage-policy', type=Path)
        sub.add_argument('--simion-exe')
    return parser


def main(argv=None) -> int:
    args = _parser().parse_args(argv)
    context = _context(args)
    store = ArtifactStore(args.store_root.absolute())
    common = dict(context=context, artifact_store=store, artifact_root=args.artifact_root,
        local_scope_path=args.local_scope_path, receipt_path=args.receipt_path)
    if args.action == 'condition':
        common['artifact_root'] = _legacy_artifact_root(args.context_path)
        names = ('provider_reuse_path', 'stripe_reuse_run_manifest', 'continuation_reuse_run_manifest',
            'candidate_reuse_run_manifest', 'qualified_workpoint_run_path', 'accelerator_runtime_checkpoint',
            'workpoint_resume_initial_manifest', 'workpoint_resume_parent_checkpoint',
            'workpoint_resume_successful_child_manifest')
        reuse = {name: getattr(args, name) for name in names if getattr(args, name) is not None}
        result = run_native_condition(condition_path=args.condition_path, context_path=args.context_path,
            composition_plan_path=args.composition_plan_path, run_id=args.run_id, **common, **reuse)
    else:
        result = run_native_campaign(campaign_path=args.campaign_path, checkpoint_path=args.checkpoint_path,
            condition_context_path=args.condition_context_path, composition_plan_path=args.composition_plan_path,
            condition_runner_path=args.condition_runner_path,
            initial_provider_reuse_map_path=args.initial_provider_reuse_map_path,
            condition_reuse_map_path=args.condition_reuse_map_path, campaign_stamp=args.campaign_stamp,
            simion_exe=Path(args.simion_exe).absolute() if args.simion_exe else None, **common)
    print(json.dumps(result, default=str, allow_nan=False))
    return 0 if result.get('status') == 'success' else 1


if __name__ == '__main__':
    raise SystemExit(main())
