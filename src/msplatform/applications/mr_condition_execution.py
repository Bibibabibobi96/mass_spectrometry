"""Execute one explicit MR condition in the selected native Store."""
from __future__ import annotations

from contextlib import ExitStack, nullcontext
from contextvars import copy_context
from functools import partial
from importlib.resources import files
import json
from pathlib import Path
from threading import Event, Thread
from typing import Any, Iterable, Mapping

from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.execution.context import ExecutionContext
from msplatform.execution.owner import (
    current_managed_native_store,
    run_managed_stage,
    standalone_native_store,
)
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.execution import powershell_action as _powershell
from msplatform.execution.processes import ProcessExecutionError
from msplatform.execution.stage_policy import read_stage_policy
from msplatform.inputs.mr_condition_grid import load_condition_context
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import file_record
from msplatform.io.strict_json import load_json_object
from msplatform.storage import ArtifactStore

_PROJECT = 'multi_reflection_tof'
_SOFTWARE = ['SIMION 2020', 'Python 3.11']


def _resource(name: str) -> Path:
    return Path(str(files('msplatform.applications').joinpath('resources', name))).resolve(strict=True)


def _condition_resource() -> Path:
    return Path(__file__).with_name("resources").joinpath("mr_condition.ps1").resolve(strict=True)


def _unique_paths(paths: Iterable[Path]) -> list[Path]:
    return list(dict.fromkeys(Path(path).resolve(strict=True) for path in paths))


def _context_sources(context_path: Path) -> list[Path]:
    """Resolve only the explicit paths in the existing condition context."""
    document = load_condition_context(context_path)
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
    value = load_json_object(context_path).get('native_store_budget_bytes', default)
    if type(value) is not int or value < default:
        raise ValueError('native_store_budget_bytes must be an integer no smaller than the stage-policy reservation')
    return value


def _hold_condition_native_family(guards: ExitStack, store: ArtifactStore, context_path: Path):
    from msplatform.applications.mr_native_family import hold_native_family, hold_native_response_bank

    document = load_condition_context(context_path)
    bank_run = (context_path.parent / document['native_corridor_bank_run_path']).resolve(strict=True)
    _, bank_records, bank = guards.enter_context(hold_native_response_bank(
        store, file_record(bank_run/'run_manifest.json', 'required_evidence')))
    binding = guards.enter_context(hold_native_family(store, document['native_family_manifest'],
        cache_key=bank['cache_key'], generation_sha256=bank['generation_sha256']))
    return binding, [*bank_records, binding['producer_manifest'], binding['family_receipt']]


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


def _serve_oa_mr_requests(context: ExecutionContext, artifact_store: ArtifactStore,
                          session, directory: Path, stop: Event,
                          workpoint_options: Mapping[str, Any] | None = None) -> None:
    from msplatform.applications.oa_mr import execute
    from msplatform.inputs.oa_mr import OaMrContinuousFlightRequest

    while True:
        pending = [path for path in sorted(directory.glob('*.request.json'))
                   if not Path(str(path)+'.complete').is_file()]
        for request in pending:
            envelope = load_json_object(request)
            source = Path(envelope['request_path']).resolve(strict=True)
            output = Path(envelope['output_path']).resolve()
            if (not source.is_relative_to(session.artifact_run_dir)
                    or not output.is_relative_to(session.artifact_run_dir)):
                raise ValueError('OA鈥揗R broker request escapes its workpoint run')
            session.declare_file(request, 'required_evidence')
            session.declare_file(source, 'required_evidence')
            session.declare_file(output, 'required_evidence')
            completion = session.declare_file(Path(str(request)+'.complete'), 'required_evidence')
            try:
                child_kind = envelope.get('kind')
                if child_kind is None:
                    result = execute(OaMrContinuousFlightRequest(file_record(source, "required_evidence")),
                                       context=context, artifact_store=artifact_store)
                else:
                    if workpoint_options is None:
                        raise ValueError('Scientific child broker is not configured')
                    child_arguments = load_json_object(source)
                    if child_kind in {'field_comsol', 'field_simion'}:
                        from msplatform.applications.mr_field_execution import run_provider
                        result = run_provider(context, artifact_store=artifact_store, kind=child_kind,
                            arguments=child_arguments, policy=workpoint_options['policy'],
                            limits=workpoint_options['limits'])
                        result = dict(result, run_id=child_arguments['RunId'])
                    elif child_kind == 'source_publication':
                        from msplatform.applications.mr_bunch_source import execute_source
                        result = execute_source(context, artifact_store=artifact_store,
                            run_id=child_arguments['RunId'], arguments=child_arguments, **workpoint_options)
                        result = dict(result, run_id=child_arguments['RunId'])
                    elif child_kind == 'fixed_grid':
                        from msplatform.applications.mr_workpoint_audit import execute_fixed_grid
                        result = execute_fixed_grid(context, artifact_store=artifact_store,
                            run_id=child_arguments['RunId'], arguments=child_arguments, **workpoint_options)
                        result = dict(result, run_id=child_arguments['RunId'])
                    elif child_kind == 'prism_model':
                        from msplatform.applications.mr_prism_model import execute_model
                        result = execute_model(context, artifact_store=artifact_store,
                            run_id=child_arguments['RunId'], arguments=child_arguments, **workpoint_options)
                        result = dict(result, run_id=child_arguments['RunId'])
                    elif child_kind == 'screening':
                        from msplatform.applications.mr_bunch_screening import execute_screening
                        result = execute_screening(context, artifact_store=artifact_store,
                            run_id=child_arguments['RunId'], arguments=child_arguments, **workpoint_options)
                        result = dict(result, run_id=child_arguments['RunId'])
                    else:
                        child_options = workpoint_options
                        if child_kind == 'workpoint':
                            script_name, mode = 'mr_workpoint_iteration.ps1', 'downstream_fixed_grid_workpoint_iteration'
                        else:
                            raise ValueError('Unknown scientific child broker kind')
                        result = _run_store_child(context, artifact_store=artifact_store,
                            script_name=script_name, mode=mode, run_id=child_arguments['RunId'],
                            arguments=child_arguments, **child_options)
                        result = dict(result, run_id=child_arguments['RunId'])
            except Exception as failure:
                result = dict(status='failed', error=dict(type=type(failure).__name__,
                    message=str(failure), notes=list(getattr(failure, '__notes__', ()))))
            write_json_atomic(output, result)
            write_json_atomic(completion, dict(output=str(output)))
        stop.wait(0.05)
        if stop.is_set() and not pending:
            break


def _invoke_powershell(session, *, operation_id: str, script: Path, arguments: Mapping[str, Any],
                       limits: Mapping[str, Any], source_records: list[dict],
                       oa_mr_broker: bool = False,
                       workpoint_broker: Mapping[str, Any] | None = None) -> dict:
    stop = Event()
    broker = None
    broker_errors: list[BaseException] = []
    broker_directory = session.log_dir/'oa_mr_broker'
    environment = {}

    def serve() -> None:
        try:
            _serve_oa_mr_requests(session.context, store, session, broker_directory, stop, workpoint_broker)
        except BaseException as failure:
            # The result destination can be exactly what failed. Use the broker's
            # fixed owner-controlled signal, never the untrusted envelope path.
            broker_errors.append(failure)
            try:
                write_json_atomic(failure_signal, dict(status='failed', error_type=type(failure).__name__))
            except Exception as signal_failure:
                failure.add_note(f'Broker failure signal could not be written: {signal_failure!r}')

    if oa_mr_broker or workpoint_broker is not None:
        broker_directory.mkdir(parents=True, exist_ok=True)
        environment['MASS_SPECTROMETRY_OA_MR_BROKER_DIRECTORY'] = str(broker_directory)
        store = current_managed_native_store()['store']
        failure_signal = session.declare_file(broker_directory/'broker_failed.json', 'required_evidence')
        if failure_signal.exists():
            raise ValueError('Current broker failure signal already exists')
        invocation = copy_context()
        broker = Thread(target=lambda: invocation.run(serve),
            name='mr-oa-mr-scientific-actions', daemon=True)
        broker.start()
    def drain_broker():
        stop.set()
        if broker is not None:
            broker.join(30)
            if broker.is_alive():
                raise RuntimeError('OA鈥揗R scientific-action broker did not drain')
            if broker_errors:
                # The process and its descendants still stop through RunSession.
                # Preserve the originating error even if PowerShell observes the
                # signal and then reports its expected secondary process failure.
                failure = broker_errors[0]
                try:
                    failure.failure_output_paths = _powershell.declare_files(session)
                except Exception as evidence_failure:
                    failure.add_note(f'Broker evidence collection failed: {evidence_failure!r}')
                raise failure

    return _powershell.invoke(session, operation_id=operation_id, script=script, arguments=arguments,
        limits=limits, source_records=[*source_records,
            file_record(Path(_powershell.__file__), 'required_evidence')],
        stage='mr_native_condition', environment=environment, after_process=drain_broker)


def _powershell_action(session, *, operation_id: str, script: Path, arguments: Mapping[str, Any],
                       limits: Mapping[str, Any], source_records: list[dict],
                       oa_mr_broker: bool = False,
                       workpoint_broker: Mapping[str, Any] | None = None) -> dict:
    from msplatform.execution.owner import _writer_completion

    owned_workpoint = (operation_id == 'workpoint_action'
        and Path(script).resolve() == _resource('mr_workpoint_iteration.ps1').resolve())
    process_failure = None
    try:
        summary = _invoke_powershell(session, operation_id=operation_id, script=script,
            arguments=arguments, limits=limits, source_records=source_records, oa_mr_broker=oa_mr_broker,
            workpoint_broker=workpoint_broker)
    except ProcessExecutionError as failure:
        summary_path = session.artifact_run_dir/'summary.json'
        if not owned_workpoint or not summary_path.is_file():
            raise
        try:
            summary = load_json_object(summary_path)
        except (ValueError, OSError) as malformed:
            failure.add_note('Workpoint scientific summary is unreadable: '+str(malformed))
            raise failure
        if (summary.get('role') != 'mrtof_downstream_workpoint_iteration_summary'
                or summary.get('status') != 'checkpoint'):
            raise
        # Keep the actual scientific bytes when the generic owner publishes a
        # failed/interrupted execution summary. This is failure evidence only.
        original = session.declare_file(session.result_dir/'workpoint_scientific_checkpoint.json', 'required_evidence')
        original.write_bytes(summary_path.read_bytes())
        failure.failure_output_paths = _powershell.declare_files(session)
        if summary.get('external_interruption') is not True:
            raise
        process_failure = failure
    if summary.get('role') == 'mrtof_downstream_workpoint_iteration_summary' and summary.get('status') == 'checkpoint':
        if not owned_workpoint or type(summary.get('external_interruption')) is not bool:
            raise ValueError('Workpoint scientific checkpoint has a different owner or interruption identity')
        summary = dict(summary, scientific_status='checkpoint')
        if summary['external_interruption']:
            try:
                _writer_completion(session)
                observed = [row for row in session.operations if row['operation_id'] == operation_id]
                if len(observed) != 1 or (process_failure is not None and (
                        process_failure.observed_process_exit_confirmed is not True
                        or observed[0]['observation']['returncode'] != process_failure.observed_process_returncode)):
                    raise ValueError('Workpoint interruption lacks its exact observed stopped operation')
            except (ValueError, KeyError) as unknown:
                if process_failure is not None:
                    process_failure.add_note('Workpoint interruption stop proof rejected: '+str(unknown))
                    raise process_failure
                raise
            if process_failure is not None:
                summary['process_failure'] = dict(type=type(process_failure).__name__, message=str(process_failure),
                    observed_returncode=process_failure.observed_process_returncode)
            return _powershell.result(session, summary, 'interrupted')
        if summary.get('workflow_outcome') != 'workpoint_incomplete_downstream_blocked':
            raise ValueError('Workpoint checkpoint is not a scientific nonqualification')
    elif owned_workpoint:
        summary = dict(summary, scientific_status=summary.get('status'))
    return _powershell.result(session, summary, 'failed' if summary.get('status') == 'failed' else 'success')


def _run_store_child(context: ExecutionContext, *, artifact_store: ArtifactStore, script_name: str,
                     mode: str, run_id: str, arguments: Mapping[str, Any], policy: Mapping[str, Any],
                     retention: Mapping[str, Any], limits: Mapping[str, Any], committed_new_bytes: int) -> dict:
    scope = current_managed_native_store()
    if scope is None or scope['store'] is not artifact_store:
        raise ValueError('MR scientific children require the active condition Store scope')
    if mode in {'same_mesh_ps_field_provider', 'native_static_field_provider'}:
        raise ValueError('MR field children require their typed application owner')
    if mode in {'two_prism_segmented_voltage_branch_coverage', 'two_prism_segmented_voltage_branch_continuation'}:
        raise ValueError('MR prism children require their fixed application owner')
    if mode == 'deterministic_bunch_source_materialization':
        raise ValueError('MR bunch source requires its application owner')
    if mode == 'downstream_fixed_grid_workpoint':
        raise ValueError('Fixed-grid audit requires its application owner')
    if mode == 'mr_bunch_screening':
        raise ValueError('Bunch screening requires its application owner')
    children = {
        'mr_workpoint_assessment': ('mr_workpoint_assessment.ps1', 'workpoint_assessment_action', ['SIMION 2020', 'Python 3.11', 'NumPy']),
        'downstream_fixed_grid_workpoint_iteration': ('mr_workpoint_iteration.ps1', 'workpoint_action', ['SIMION 2020', 'Python 3.11', 'NumPy']),
    }
    if mode not in children or script_name != children[mode][0]:
        raise ValueError('MR scientific child resource owner differs from its declared mode')
    _, operation, software = children[mode]
    script = _resource(script_name)
    arguments = dict(arguments)
    if 'NativeFamilyManifest' in arguments:
        arguments['NativeFamilyManifestJson'] = json.dumps(arguments.pop('NativeFamilyManifest'), allow_nan=False)
    records = [*_powershell.argument_file_records(arguments), file_record(Path(_powershell.__file__), 'required_evidence')]
    if operation == 'workpoint_action':
        from msplatform.applications import mr_prism_model, mr_workpoint_trial
        from msplatform.results import mr_prism_model as prism_model_records

        records.extend(file_record(Path(module.__file__), 'required_evidence')
                       for module in (mr_prism_model, mr_workpoint_trial, prism_model_records))
    return run_managed_stage(context, descriptor=dict(project=_PROJECT, mode=mode,
        software=software), run_id=run_id,
        payload=dict(store_managed=True, scientific_child=mode), committed_new_bytes=committed_new_bytes,
        commitment_inputs=[policy, file_record(script, 'required_evidence'), *records], retention=retention,
        expected_operation_ids=[operation], operation_dependencies={},
        action=partial(_powershell_action, operation_id=operation, script=script, arguments=arguments,
                       limits=limits, source_records=records,
                       oa_mr_broker=(operation in {'workpoint_assessment_action', 'workpoint_action'}),
                       workpoint_broker=(dict(policy=policy, retention=retention, limits=limits,
                           committed_new_bytes=committed_new_bytes)
                           if operation in {'workpoint_assessment_action', 'workpoint_action'} else None)),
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
                        committed_new_bytes: int, state_path: Path, assessment_state_path: Path,
                        workpoint_state_path: Path) -> dict:
    prepare = dict(arguments, Phase='prepare', ConditionStatePath=state_path,
                   ConditionAssessmentStatePath=assessment_state_path,
                   ConditionWorkpointStatePath=workpoint_state_path)
    summary = _invoke_powershell(session, operation_id='condition_prepare', script=script,
        arguments=prepare, limits=limits, source_records=source_records, oa_mr_broker=True)
    if summary.get('status') == 'failed':
        return summary
    state = load_json_object(state_path)
    condition_document = load_json_object(Path(arguments['ContextPath']))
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
    from msplatform.applications.mr_prism_coverage import execute_coverage
    coverage = execute_coverage(context, artifact_store=artifact_store,
        run_id=coverage_arguments['RunId'],
        arguments=coverage_arguments, policy=policy, retention=retention, limits=limits,
        committed_new_bytes=committed_new_bytes)
    if coverage['status'] != 'success':
        return dict(schema_version=1, role='mr_condition_summary',
            status='failed', failure_stage='pair_specific_coverage',
            reason=load_json_object(Path(coverage['run_directory'])/'summary.json').get('reason', 'Coverage child failed'))
    continuation_arguments = dict(condition_document['continuation_arguments'])
    _forbidden_context_arguments(continuation_arguments, {
        'CoverageRunManifest', 'ExpectedTopologySignatureSha256', 'SolveMode', 'InitialP1V',
        'InitialP2LowerV', 'InitialP2UpperV', 'P1MinimumV', 'P1MaximumV', 'P2MinimumV',
        'P2MaximumV', 'RunId', 'WorkspaceRoot', 'ArtifactRoot', 'PythonExe'})
    continuation_arguments.update(CoverageRunManifest=coverage['manifest']['path'],
        RunId=stamp+'__analysis__python__mrtof-condition-prism-continuation', PythonExe=context.python_executable)
    from msplatform.applications.mr_prism_continuation import execute_continuation
    continuation = execute_continuation(context, artifact_store=artifact_store,
        run_id=continuation_arguments['RunId'],
        arguments=continuation_arguments, policy=policy, retention=retention, limits=limits,
        committed_new_bytes=committed_new_bytes)
    if continuation['status'] != 'success':
        return dict(schema_version=1, role='mr_condition_summary',
            status='failed', failure_stage='pair_specific_continuation',
            reason=load_json_object(Path(continuation['run_directory'])/'summary.json').get('reason', 'Continuation child failed'))
    resume = dict(arguments, Phase='resume', ConditionStatePath=state_path,
        ConditionAssessmentStatePath=assessment_state_path, ConditionWorkpointStatePath=workpoint_state_path,
        CoverageRunManifest=coverage['manifest']['path'], ContinuationRunManifest=continuation['manifest']['path'])
    return _invoke_powershell(session, operation_id='condition_resume', script=script,
        arguments=resume, limits=limits, source_records=[*source_records,
            file_record(state_path, 'required_evidence'), coverage['manifest'], continuation['manifest']])


def _condition_action(session, *, context: ExecutionContext, artifact_store: ArtifactStore,
                      script: Path, arguments: Mapping[str, Any], limits: Mapping[str, Any],
                      source_records: list[dict], policy: Mapping[str, Any], retention: Mapping[str, Any],
                      committed_new_bytes: int, phased_prism: bool) -> dict:
    needs_assessment = not arguments.get('AssessmentReuseRunManifest')
    needs_workpoint = needs_assessment and not arguments.get('QualifiedWorkpointRunPath')
    # Later handoffs are outputs only if their phase actually produces them.
    # The existing result selector declares actual files, including early failures.
    assessment_state_path = session.canonical_path(session.input_dir/'condition_assessment_handoff.json')
    workpoint_state_path = session.canonical_path(session.input_dir/'condition_workpoint_handoff.json')
    if phased_prism:
        state_path = session.canonical_path(session.input_dir/'condition_prism_handoff.json')
        summary = _run_prism_sequence(session, context=context, artifact_store=artifact_store,
            script=script, arguments=arguments, limits=limits, source_records=source_records,
            policy=policy, retention=retention, committed_new_bytes=committed_new_bytes,
            state_path=state_path, assessment_state_path=assessment_state_path,
            workpoint_state_path=workpoint_state_path)
    else:
        complete = dict(arguments, Phase='complete', ConditionAssessmentStatePath=assessment_state_path,
                        ConditionWorkpointStatePath=workpoint_state_path)
        summary = _invoke_powershell(session, operation_id='condition_action', script=script,
            arguments=complete, limits=limits, source_records=source_records)
    if summary.get('status') == 'failed':
        write_json_atomic(session.artifact_run_dir/'summary.json', summary)
        return _powershell.result(session, summary, 'failed')
    if needs_workpoint:
        if workpoint_state_path.is_file():
            workpoint_state = load_json_object(workpoint_state_path)
            workpoint_arguments = dict(workpoint_state['workpoint_arguments'])
            workpoint = _run_store_child(context, artifact_store=artifact_store,
                script_name='mr_workpoint_iteration.ps1',
                mode='downstream_fixed_grid_workpoint_iteration', run_id=workpoint_arguments['RunId'],
                arguments=workpoint_arguments, policy=policy, retention=retention, limits=limits,
                committed_new_bytes=committed_new_bytes)
            workpoint_state['workpoint_manifest'] = workpoint['manifest']
            workpoint_state['workpoint_run_directory'] = workpoint['run_directory']
            write_json_atomic(workpoint_state_path, workpoint_state)
            # PS already declares this one input as a string; the normal manifest
            # publisher converts that exact path to its terminal FileRecord.
            declared = load_json_object(session.run_config)['inputs'].get('condition_workpoint_handoff')
            if not isinstance(declared, str) or session.canonical_path(declared) != workpoint_state_path:
                raise ValueError('Condition workpoint handoff is not its existing declared input')
            if workpoint['status'] in {'success', 'interrupted'}:
                from msplatform.execution.native_source_guard import guard_ready_store_evidence, guard_stopped_store_evidence
                guard = guard_ready_store_evidence if workpoint['status'] == 'success' else guard_stopped_store_evidence
                with guard(artifact_store, workpoint['manifest']) as (manifest, hold_records):
                    root = Path(workpoint['run_directory']).resolve(strict=True)
                    if (Path(workpoint['manifest']['path']).resolve() != root/'run_manifest.json'
                            or manifest.get('project') != _PROJECT
                            or manifest.get('mode') != 'downstream_fixed_grid_workpoint_iteration'
                            or manifest.get('run_id') != workpoint_arguments['RunId']):
                        raise ValueError('Workpoint child has a different bound source identity')
                    selected = [record for record in manifest['outputs']
                                if Path(record['path']).resolve() == root/'summary.json']
                    if len(selected) != 1:
                        raise ValueError('Workpoint child lacks its uniquely bound scientific summary')
                    hold_records(selected, outputs_only=True)
                    science = load_json_object(root/'summary.json')
                    if (science.get('role') != 'mrtof_downstream_workpoint_iteration_summary'
                            or science.get('run_id') != workpoint_arguments['RunId']
                            or science.get('scientific_status') not in {'success', 'checkpoint'}):
                        raise ValueError('Workpoint scientific status or source differs')
                    if workpoint['status'] == 'interrupted':
                        if (science['scientific_status'] != 'checkpoint'
                                or science.get('external_interruption') is not True
                                or manifest.get('status') != 'interrupted'):
                            raise ValueError('Workpoint is not an authenticated external scientific interruption')
                        summary = dict(schema_version=1, role='mr_condition_summary',
                            status='interrupted', scientific_status='interrupted', failure_stage='n1_workpoint',
                            workflow_outcome=science.get('workflow_outcome'), reason=science.get('reason'),
                            workpoint_manifest=workpoint['manifest'])
                        write_json_atomic(session.artifact_run_dir/'summary.json', summary)
                        return _powershell.result(session, summary, 'interrupted')
                    if science['scientific_status'] == 'checkpoint' and (
                            science.get('external_interruption') is not False
                            or science.get('workflow_outcome') != 'workpoint_incomplete_downstream_blocked'):
                        raise ValueError('Only scientific nonqualification can be a successful workpoint checkpoint')
            if workpoint['status'] != 'success':
                summary = dict(schema_version=1, role='mr_condition_summary',
                    status='failed', failure_stage='n1_workpoint', reason='Workpoint child failed')
                write_json_atomic(session.artifact_run_dir/'summary.json', summary)
                return _powershell.result(session, summary, 'failed')
            after = dict(arguments, Phase='resume', ConditionStatePath=workpoint_state_path,
                ConditionAssessmentStatePath=assessment_state_path, ConditionWorkpointStatePath=workpoint_state_path,
                QualifiedWorkpointRunPath=workpoint['run_directory'], WorkpointStoreHandoff=True,
                CoverageRunManifest=workpoint_state['coverageManifest'],
                ContinuationRunManifest=workpoint_state['continuationManifest'])
            summary = _invoke_powershell(session, operation_id='condition_after_workpoint', script=script,
                arguments=after, limits=limits, source_records=[*source_records,
                    file_record(workpoint_state_path, 'required_evidence'), workpoint['manifest']])
        else:
            write_json_atomic(assessment_state_path, dict(final_summary=summary))
            after = dict(arguments, Phase='finalize', ConditionAssessmentStatePath=assessment_state_path)
            summary = _invoke_powershell(session, operation_id='condition_after_workpoint', script=script,
                arguments=after, limits=limits, source_records=[*source_records,
                    file_record(assessment_state_path, 'required_evidence')])
        if summary.get('status') == 'failed':
            write_json_atomic(session.artifact_run_dir/'summary.json', summary)
            return _powershell.result(session, summary, 'failed')
    if not needs_assessment:
        return _powershell.result(session, summary, 'success')
    if not assessment_state_path.is_file():
        write_json_atomic(assessment_state_path, dict(final_summary=summary))
    elif 'final_summary' in load_json_object(assessment_state_path):
        pass
    else:
        assessment_state = load_json_object(assessment_state_path)
        assessment_arguments = dict(assessment_state['assessment_arguments'])
        assessment = _run_store_child(context, artifact_store=artifact_store,
            script_name='mr_workpoint_assessment.ps1', mode='mr_workpoint_assessment',
            run_id=assessment_arguments['RunId'], arguments=assessment_arguments, policy=policy,
            retention=retention, limits=limits, committed_new_bytes=committed_new_bytes)
        assessment_summary = load_json_object(Path(assessment['run_directory'])/'summary.json')
        if (assessment['status'] != 'success' or assessment_summary.get('status') != 'success'
                or not assessment_summary.get('workflow_outcome')):
            summary = dict(schema_version=1, role='mr_condition_summary',
                status='failed', failure_stage='workpoint_assessment',
                reason=assessment_summary.get('reason', 'Workpoint assessment did not publish a supported terminal outcome.'))
            write_json_atomic(session.artifact_run_dir/'summary.json', summary)
            return _powershell.result(session, summary, 'failed')
        assessment_state.update(assessment_manifest=assessment['manifest'], assessment_summary=assessment_summary)
        write_json_atomic(assessment_state_path, assessment_state)
    finalize = dict(arguments, Phase='finalize', ConditionAssessmentStatePath=assessment_state_path)
    records = [*source_records, file_record(assessment_state_path, 'required_evidence')]
    if assessment_state_path.is_file() and 'assessment_manifest' in load_json_object(assessment_state_path):
        records.append(load_json_object(assessment_state_path)['assessment_manifest'])
    summary = _invoke_powershell(session, operation_id='condition_finalize', script=script,
        arguments=finalize, limits=limits, source_records=records)
    return _powershell.result(session, summary, 'failed' if summary.get('status') == 'failed' else 'success')


def run_condition(context: ExecutionContext, *, artifact_store: ArtifactStore,
                         condition_path: Path, context_path: Path, composition_plan_path: Path,
                         run_id: str, local_scope_path: Path | None = None,
                         receipt_path: Path | None = None, **reuse: Any) -> dict:
    """Run one MR condition; prism and workpoint assessment share its Store scope."""
    stage, policy = read_stage_policy(context, 'mr_native_condition')
    primary = _unique_paths([condition_path, context_path, composition_plan_path,
                             *([local_scope_path] if local_scope_path is not None else [])])
    script = _condition_resource()
    context_values = _context_sources(Path(context_path).resolve(strict=True))
    reuse_paths = [Path(value) for value in reuse.values() if isinstance(value, (str, Path)) and value]
    protected = _unique_paths([*primary, *context_values, *reuse_paths])
    records = [file_record(path, 'required_evidence') for path in primary]
    budget = _condition_store_budget(Path(context_path).resolve(strict=True),
        stage['limits']['transient_run_directory_bytes'])
    enclosing_scope = current_managed_native_store()
    if enclosing_scope is not None and enclosing_scope['store'] is not artifact_store:
        raise ValueError('MR condition requires the enclosing ArtifactStore')
    scope = None
    lifetime = (nullcontext(enclosing_scope) if enclosing_scope is not None else
        standalone_native_store(artifact_store, task_key='mr-native-condition:'+run_id, budget=budget))
    try:
        with ExitStack() as guards:
            for record in records:
                guards.enter_context(guarded_file_identity(Path(record['path']), expected_bytes=record['bytes'],
                                                           expected_sha256=record['sha256']))
            with lifetime as scope:
                family, family_records = _hold_condition_native_family(guards, artifact_store, primary[1])
                records.extend(family_records)
                arguments = dict(ConditionPath=primary[0], ContextPath=primary[1], RunId=run_id,
                    WorkspaceRoot=context.workspace, ArtifactRoot=artifact_store.root,
                    CompositionPlanPath=primary[2], PythonExe=context.python_executable,
                    NativeFamilyManifestJson=json.dumps(family['producer_manifest'], allow_nan=False),
                    NativeFamilyReceiptPath=family['family_receipt']['path'],
                    StoreRoot=artifact_store.root, SimionExe=context.tools.get('simion'),
                    LocalScopePath=primary[3] if len(primary) > 3 else None,
                    **{''.join(part.title() for part in name.split('_')): value
                       for name, value in reuse.items()})
                phased_prism = not (reuse.get('stripe_reuse_run_manifest')
                                    and reuse.get('continuation_reuse_run_manifest'))
                needs_assessment = not reuse.get('assessment_reuse_run_manifest')
                needs_workpoint = needs_assessment and not reuse.get('qualified_workpoint_run_path')
                operations = (['condition_prepare', 'condition_resume'] if phased_prism
                              else ['condition_action'])
                dependencies = {'condition_resume': ['condition_prepare']} if phased_prism else {}
                if needs_workpoint:
                    operations.append('condition_after_workpoint')
                    dependencies['condition_after_workpoint'] = [operations[-2]]
                if needs_assessment:
                    operations.append('condition_finalize')
                    dependencies['condition_finalize'] = [operations[-2]]
                result = run_managed_stage(context, descriptor=dict(project=_PROJECT,
                    mode='mr_condition', software=_SOFTWARE), run_id=run_id,
                    payload=dict(store_managed=True),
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
                if enclosing_scope is None:
                    scope['reported_status'] = result['status']
                _write_receipt(receipt_path, artifact_store, scope, run_id, result)
            return _receipt(artifact_store, scope, run_id, result)
    except BaseException:
        _write_receipt(receipt_path, artifact_store, scope, run_id, None)
        raise
