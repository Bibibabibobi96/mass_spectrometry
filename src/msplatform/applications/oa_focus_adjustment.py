"""Bounded measured-response OA adjustment using independent same-Store flights."""
from __future__ import annotations

from contextlib import ExitStack
import time
from typing import Any
import json
from pathlib import Path

from msplatform.applications.oa_focus_flight import _admit, _flight_analysis, flight_context_before_deadline
from msplatform.inputs.oa_focus import hold_focus_source
from msplatform.components.orthogonal_accelerator.focus_campaign import ComponentFocusError, validate_campaign, geometry_profile_identity
from msplatform.components.orthogonal_accelerator.focus_voltage_adjustment import (
    ComponentFocusFastAdjustError, _parameters, _candidate_campaign, advance_adjustment_state,
    legacy_adjustment_record,
)
from msplatform.applications.oa_focus_results import guard_focus_original_birth
from msplatform.components.orthogonal_accelerator.focus_voltage_adjustment import (
    initialize_recorded_focus_adjustment,validate_recorded_focus_state,advance_recorded_focus_adjustment,validate_recorded_trial_limit,
)
from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.io.manifest_records import freeze_file
from msplatform.execution.native_source_guard import guard_store_manifests
from msplatform.execution.owner import run_managed_stage,store_growth_accountant
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.execution.stage_policy import read_stage_policy
from msplatform.io.file_identity import file_sha256,guarded_file_identity
from msplatform.io.manifest_records import file_record, record_path

_ROLE = "orthogonal_accelerator_component_focus_fast_adjust_controller"
_STATE_KEYS = {"schema_version", "role", "status", "campaign_sha256", "maximum_trials",
    "records", "next_parameters", "phase", "geometry_profile_sha256", "base_record_index",
    "probe_relative_step", "best_record_index"}


def _read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def _load_campaign(path, *, geometry_profile):
    try:
        value = _read(path)
    except (OSError, json.JSONDecodeError) as error:
        raise ComponentFocusError('component-focus campaign is unreadable') from error
    return validate_campaign(value, geometry_profile=geometry_profile)


def _load_analysis(path, *, geometry_profile):
    try:
        value = _read(path)
    except (OSError, json.JSONDecodeError) as error:
        raise ComponentFocusFastAdjustError('component-focus analysis is unreadable') from error
    return dict(analysis_sha256=file_sha256(path).lower(), **legacy_adjustment_record(value, geometry_profile=geometry_profile))


def initialize(campaign_path: Path, maximum_trials: int, *, geometry_profile: dict[str, Any]) -> dict[str, Any]:
    campaign = _load_campaign(campaign_path, geometry_profile=geometry_profile)
    if maximum_trials < 4 or maximum_trials > 20:
        raise ComponentFocusFastAdjustError("maximum trials must be between 4 and 20")
    return {
        "schema_version": 2, "role": _ROLE, "status": "running",
        "campaign_sha256": file_sha256(campaign_path).lower(), "maximum_trials": maximum_trials,
        "geometry_profile_sha256": geometry_profile_identity(geometry_profile),
        "records": [], "next_parameters": _parameters(campaign), "phase": "base",
        "base_record_index": None, "probe_relative_step": None, "best_record_index": None,
    }


def record_analysis(state: dict[str, Any], analysis_path: Path, campaign: dict[str, Any], *, geometry_profile: dict[str, Any]) -> dict[str, Any]:
    if set(state) != _STATE_KEYS or state.get("schema_version") != 2 or state.get("role") != _ROLE:
        raise ComponentFocusFastAdjustError("controller state is invalid")
    if state["geometry_profile_sha256"] != geometry_profile_identity(geometry_profile):
        raise ComponentFocusFastAdjustError("controller state belongs to a different geometry profile")
    if state["status"] != "running" or not isinstance(state["next_parameters"], dict):
        raise ComponentFocusFastAdjustError("controller has no pending candidate")
    record = {"kind": state["phase"], "parameters": state["next_parameters"], **_load_analysis(analysis_path, geometry_profile=geometry_profile)}
    return advance_adjustment_state(state, record, campaign, geometry_profile=geometry_profile)





def _write(session, path, value):
    session.declare_file(path, 'required_evidence')
    write_json_atomic(path, value)
    return path


def _execute_adjustment(session, *, request, campaign_path, release_path, parent_path, controller,
        initial_manifest, initial_analysis, plan_record, geometry_profile, trial_run_prefix, evaluate, artifact_store,
        wall_clock_seconds, implementation_records):
    outputs = []
    state_path = session.result_dir/'fast_adjust_controller_state.json'
    receipt_path = session.result_dir/'component_focus_fast_adjust_receipt.json'
    trials = []
    state = None
    deadline = time.monotonic()+wall_clock_seconds
    try:
        # Freeze the exact source identities and source bodies actually invoked by this controller.
        for name, source in (('campaign.json', campaign_path), ('release_spec.json', release_path),
                ('initial_flight_manifest.json', initial_manifest)):
            target = session.declare_file(session.input_dir/name, 'required_evidence')
            record = freeze_file(source, target, retention_role='required_evidence')
            session.add_input('adjustment_'+name.replace('/', '__'), record)
        request_path = _write(session, session.input_dir/'focus_adjustment_request.json', dict(
            pa_build_manifest=request.pa_build_manifest, runtime_controller=str(controller),
            campaign=request.campaign, release_spec=request.release_spec,
            initial_flight_manifest=request.initial_flight_manifest, maximum_trials=request.maximum_trials))
        session.add_input('focus_adjustment_request', file_record(request_path))
        for record in implementation_records:
            target = session.declare_file(session.input_dir/'code'/Path(record['path']).name, 'required_evidence')
            frozen = freeze_file(Path(record['path']), target, retention_role='required_evidence')
            if any(frozen[key] != record[key] for key in ('bytes', 'sha256')):
                raise ValueError('Frozen focus adjustment implementation differs from admitted source')
            session.add_input('adjustment_code_'+target.name, frozen)
        campaign = _load_campaign(campaign_path, geometry_profile=geometry_profile)
        state = initialize(campaign_path, request.maximum_trials, geometry_profile=geometry_profile)
        state = record_analysis(state, initial_analysis, campaign, geometry_profile=geometry_profile)
        outputs.append(_write(session, state_path, state))
        from msplatform.inputs.oa_focus_request import FocusFlightRequest
        for index in range(request.maximum_trials):
            if state['status'] != 'running' or not isinstance(state['next_parameters'], dict):
                break
            candidate = _write(session, session.result_dir/f'candidate_campaign_{index}.json',
                _candidate_campaign(campaign, state['next_parameters'], geometry_profile=geometry_profile))
            outputs.append(candidate)
            child_id = f'{trial_run_prefix}__fast-adjust-trial{index}__r{index+2:02d}'
            child_context = flight_context_before_deadline(session, index=index, deadline=deadline)
            result = evaluate(FocusFlightRequest(request.pa_build_manifest, controller,
                file_record(candidate, 'required_evidence'), file_record(release_path, 'required_evidence')),
                context=child_context, artifact_store=artifact_store, run_id=child_id)
            manifest_record = result['manifest']
            with guard_store_manifests(artifact_store, [manifest_record]), ExitStack() as stack:
                manifest, analysis = _flight_analysis(stack, manifest_record,
                    campaign_record=file_record(candidate), release_record=file_record(release_path), plan_record=plan_record, pa_manifest_record=request.pa_build_manifest)
                state = record_analysis(state, analysis, campaign, geometry_profile=geometry_profile)
                record = state['records'][-1]
                measured = _read(analysis)
                trials.append(dict(index=index, run_id=child_id, run_directory=str(manifest.parent),
                    kind=record['kind'], parameters=record['parameters'],
                    maximum_normalized_residual=record['maximum_normalized_residual'], score=record['score'],
                    candidate_campaign_sha256=file_sha256(candidate), manifest_sha256=file_sha256(manifest),
                    analysis_sha256=file_sha256(analysis),
                    peak_to_peak_t_ns=measured['focus_metrics']['peak_to_peak_t_ns'], status=measured['status']))
                session.add_input('trial_manifest_'+str(index), manifest_record)
            _write(session, state_path, state)
        if state['status'] not in ('accepted', 'exhausted'):
            raise ValueError('Fast-Adjust controller did not reach a terminal bounded state')
        best = state.get('best_record_index')
        if not isinstance(best, int):
            raise ComponentFocusFastAdjustError('controller has no evaluated campaign')
        best_campaign = _write(session, session.result_dir/'best_campaign.json',
            _candidate_campaign(campaign, state['records'][best]['parameters'], geometry_profile=geometry_profile))
        outputs.append(best_campaign)
        accepted_trial = None
        selected = None
        if state['status'] == 'accepted':
            accepted = [r for r in state['records'] if r['accepted']]
            if len(accepted) != 1:
                raise ValueError('Fast-Adjust accepted state must identify exactly one trial')
            matches = [r for r in trials if r['analysis_sha256'].lower() == accepted[0]['analysis_sha256'].lower()]
            if len(matches) != 1:
                raise ValueError('Fast-Adjust accepted trial identity is unavailable')
            accepted_trial = matches[0]
            selected = _write(session, session.result_dir/'accepted_campaign.json',
                _candidate_campaign(campaign, accepted[0]['parameters'], geometry_profile=geometry_profile))
            outputs.append(selected)
        receipt = dict(schema_version=1, role='orthogonal_accelerator_component_focus_fast_adjust_receipt',
            status=state['status'], qualification='candidate_prototype_numeric_component_focus_only',
            controller_state_sha256=file_sha256(state_path), pa_build_run_manifest_sha256=file_sha256(parent_path),
            pa_policy='published_read_only_native_fast_adjust_family__no_build_copy_or_refine',
            best_campaign_sha256=file_sha256(best_campaign), best_record=state['records'][best],
            accepted_campaign_sha256=None if selected is None else file_sha256(selected),
            accepted_trial=accepted_trial, trial_count=len(trials), trials=trials)
        outputs.append(_write(session, receipt_path, receipt))
        summary = dict(schema_version=1, role='orthogonal_accelerator_component_focus_fast_adjust',
            status=state['status'], qualification='candidate_prototype_numeric_component_focus_only',
            trial_count=len(trials), receipt_sha256=file_sha256(receipt_path))
        outputs.append(_write(session, session.artifact_run_dir/'summary.json', summary))
        return dict(status='success', summary=summary, output_paths=outputs, required_output_paths=outputs,
            retention_preserve_paths=[], manifest_extra_fields={})
    except BaseException as failure:
        try:
            if state is not None:
                outputs.append(_write(session, state_path, state))
            partial = dict(schema_version=1, role='orthogonal_accelerator_component_focus_fast_adjust_receipt',
                status='failed', qualification='candidate_prototype_numeric_component_focus_only',
                trial_count=len(trials), trials=trials, error=str(failure))
            outputs.append(_write(session, receipt_path, partial))
            outputs.append(_write(session, session.artifact_run_dir/'summary.json', dict(
                schema_version=1, role='orthogonal_accelerator_component_focus_fast_adjust', status='failed',
                trial_count=len(trials), error=str(failure))))
        except BaseException as publication_failure:
            failure.add_note('Focus adjustment partial-evidence publication failed: '+str(publication_failure))
        failure.failure_output_paths = list(dict.fromkeys(outputs))
        raise


def adjust_focus(request, *, context, artifact_store, run_id, trial_run_prefix=None):
    if type(request.maximum_trials) is not int or not 4 <= request.maximum_trials <= 20:
        raise ComponentFocusFastAdjustError('maximum trials must be between 4 and 20')
    stage, policy = read_stage_policy(context, 'oa_focus_fast_adjust')
    manifests = [request.pa_build_manifest, request.initial_flight_manifest]
    with guard_store_manifests(artifact_store, manifests), ExitStack() as stack:
        parent, controller, campaign, release, records = _admit(stack, request)
        source = _read(parent)
        plan_record = next(r for r in records if Path(r['path']).name == 'component_focus_pa_plan.json')
        initial_manifest, analysis = _flight_analysis(stack, request.initial_flight_manifest,
            campaign_record=request.campaign, release_record=request.release_spec, plan_record=plan_record,
            pa_manifest_record=request.pa_build_manifest)
        contract_record = source['inputs']['component_contract']
        contract = _read(record_path(contract_record, base_dir=parent.parent))
        profile = contract['geometry_profiles'][_read(campaign)['geometry_profile_id']]
        from msplatform.components.orthogonal_accelerator import focus_voltage_adjustment
        from msplatform.applications import oa_focus_flight
        from msplatform.inputs import oa_focus_request
        implementation_records = [
            file_record(Path(owner).resolve()) for owner in
            (__file__, focus_voltage_adjustment.__file__, oa_focus_flight.__file__, oa_focus_request.__file__, hold_focus_source.__code__.co_filename)
        ]
        for record in implementation_records:
            hold_focus_source(stack, record)
        records += [file_record(initial_manifest), file_record(analysis), *implementation_records]
        def action(session):
            return _execute_adjustment(session, request=request, campaign_path=campaign, release_path=release,
                parent_path=parent, controller=controller, initial_manifest=initial_manifest, initial_analysis=analysis,
                plan_record=plan_record, geometry_profile=profile, trial_run_prefix=trial_run_prefix or run_id,
                evaluate=oa_focus_flight.fly_focus, artifact_store=artifact_store,
                wall_clock_seconds=stage['limits']['wall_clock_seconds'], implementation_records=implementation_records)
        result = run_managed_stage(context, descriptor=dict(project='orthogonal_accelerator',
            mode='component_focus_fast_adjust', software=['SIMION 2020', 'Python 3.11']), run_id=run_id,
            payload=dict(store_managed=True, maximum_trials=request.maximum_trials),
            committed_new_bytes=stage['limits']['transient_run_directory_bytes'], commitment_inputs=[policy, *records],
            retention=stage['artifact_retention'], expected_operation_ids=[], operation_dependencies={}, action=action,
            action_record=file_record(Path(__file__).resolve()), use_short_execution_path=True,
            completion_api=no_particle_batch_completion_api, artifact_store=artifact_store)

        manifest = result.get('manifest')
        return dict(result, run_directory=str(Path(manifest['path']).parent)) if manifest else result





def initialize_focus_adjustment(*,store,base_analysis_run_id,maximum_trials):
    validate_recorded_trial_limit(maximum_trials)
    with guard_focus_original_birth(store=store,analysis_run_id=base_analysis_run_id) as source:
        return initialize_recorded_focus_adjustment(source['campaign'],base_analysis_run_id=base_analysis_run_id,
            campaign_sha256=source['model_facts']['campaign_sha256'],model_profile_sha256=source['model_facts']['model_sha256'],
            maximum_trials=maximum_trials)


def advance_focus_adjustment(*,store,state,analysis_run_id):
    validate_recorded_focus_state(state)
    with ExitStack() as stack:
        base=stack.enter_context(guard_focus_original_birth(store=store,analysis_run_id=state['base_analysis_run_id']))
        trial=stack.enter_context(guard_focus_original_birth(store=store,analysis_run_id=analysis_run_id))
        if (base['model_facts']['campaign_sha256']!=state.get('campaign_sha256')
                or base['model_facts']['model_sha256']!=state.get('model_profile_sha256') or trial['packet']!=base['packet']):
            raise ValueError('focus adjustment base or original birth identity differs')
        source=store.inspect_run(base['provenance']['source_run_id'])
        manifest=_read(source/'run_manifest.json');record=manifest['files']['oa_focus_authority.json']
        stack.enter_context(guarded_file_identity(source/'oa_focus_authority.json',expected_bytes=record['bytes'],expected_sha256=record['sha256']))
        profile=_read(source/'oa_focus_authority.json')['geometry_profile']
        return advance_recorded_focus_adjustment(state,base_campaign=base['campaign'],trial_campaign=trial['campaign'],
            trial_analysis=trial['analysis'],geometry_profile=profile,analysis_run_id=analysis_run_id)


def publish_focus_adjustment_step(*, store, base_analysis_run_id: str, analysis_run_id: str,
                                  budget_bytes: int, maximum_trials: int | None = None,
                                  previous_run_id: str | None = None) -> dict:
    """Publish one bounded decision with its prior Store decision as input."""
    if type(budget_bytes) is not int or budget_bytes<=0:
        raise ValueError('budget_bytes must be a positive integer')
    with ExitStack() as stack:
        if previous_run_id is None:
            state=initialize_focus_adjustment(store=store,base_analysis_run_id=base_analysis_run_id,
                                              maximum_trials=maximum_trials)
        else:
            if maximum_trials is not None:
                raise ValueError('maximum_trials belongs only to the initial decision')
            previous=store.inspect_run(previous_run_id)
            manifest_path=previous/'run_manifest.json'
            stack.enter_context(guarded_file_identity(manifest_path))
            manifest=json.loads(manifest_path.read_text(encoding='utf8'))
            if manifest.get('execution_status')!='succeeded':
                raise ValueError('previous focus adjustment is not successful')
            for name in ('state.json','provenance.json'):
                record=manifest['files'].get(name)
                if record is None:
                    raise ValueError('previous focus adjustment evidence is incomplete')
                stack.enter_context(guarded_file_identity(previous/name,expected_bytes=record['bytes'],
                                                          expected_sha256=record['sha256']))
            if store.inspect_run(previous_run_id)!=previous:
                raise ValueError('previous focus adjustment identity changed')
            state=json.loads((previous/'state.json').read_text(encoding='utf8'))
            provenance=json.loads((previous/'provenance.json').read_text(encoding='utf8'))
            if (state.get('base_analysis_run_id')!=base_analysis_run_id
                    or provenance.get('role')!='oa_focus_adjustment_provenance'
                    or provenance.get('base_analysis_run_id')!=base_analysis_run_id):
                raise ValueError('previous focus adjustment belongs to another source')
        decision=advance_focus_adjustment(store=store,state=state,analysis_run_id=analysis_run_id)
        run_id,work=store.begin_run(scope="orthogonal-accelerator-single-reflection-tof", operation="focus-adjustment")
        with store.run_writer(run_id):
            try:
                with store.reserve(budget_bytes) as reservation:
                    store.mark_running(run_id)
                    for name,payload in (('state.json',decision['state']),('next_campaign.json',decision['next_campaign']),
                        ('provenance.json',dict(schema_version=1,role='oa_focus_adjustment_provenance',
                            base_analysis_run_id=base_analysis_run_id,analysis_run_id=analysis_run_id,
                            previous_run_id=previous_run_id))):
                        (work/name).write_text(json.dumps(payload,ensure_ascii=False,allow_nan=False,
                            indent=2,sort_keys=True)+'\n',encoding='utf8')
                    store_growth_accountant(store,reservation,budget_bytes,work)(work)
                    _,published=store.publish_run(work,run_id=run_id)
                return dict(run_id=run_id,path=str(published),**decision)
            except BaseException as failure:
                status=store.run_status(run_id)
                if status['execution_status']=='running' and status['publication_status']!='publishing':
                    store.finish_run(run_id,'failed',reason=str(failure))
                elif status['execution_status']=='queued':
                    store.set_queued_reason(run_id,str(failure))
                failure.add_note('Store run_id: '+run_id)
                raise
