"""Select and measure one admitted MR bunch in the active condition Store.

The continuous-flight application owns flight recovery and native field custody.
This application only selects the physical request and reads its gate.
"""
from __future__ import annotations

from contextlib import ExitStack
from functools import partial
import math
from pathlib import Path
import re

from msplatform.applications import mr_screening_admission as admission
from msplatform.applications.mr_screening_cohort import validate_recorded_cohort
from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.execution.owner import current_managed_native_store, run_managed_stage
from msplatform.execution.powershell_action import result
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.io.file_identity import file_sha256
from msplatform.io.manifest_records import file_record, guarded_input_records
from msplatform.io.strict_json import load_json_object, require_number
from msplatform.results.mr_workpoint_checkpoint import manifest_output


def cohort_run_id(run_id: str, count: int) -> str:
    match = re.fullmatch(r'(\d{8}_\d{6})__(?:sim|analysis)__(?:simion|python)__'
        r'([a-z0-9]+(?:-[a-z0-9]+)*)(?:__[a-z0-9]+(?:-[a-z0-9]+)*)?(?:__r(\d{2}))?', run_id)
    if match is None:
        raise ValueError('Screening run_id cannot derive a cohort identity.')
    stamp, subject, _ = match.groups()
    retry = re.search(r'__r(\d{2})$', run_id)
    revision = retry.group(1) if retry else None
    return f'{stamp}__sim__simion__{subject}-n{count}-static' + (f'__r{revision}' if revision else '')


def _options(arguments):
    for name in ('FocusDiagnosticOnly',):
        if name in arguments and type(arguments[name]) is not bool:
            raise ValueError(name+' must be boolean')
    purpose = arguments.get('DiagnosticPurpose', '')
    if arguments.get('FocusDiagnosticOnly'):
        if purpose and purpose != 'focus_z':
            raise ValueError('FocusDiagnosticOnly cannot be combined with a different DiagnosticPurpose.')
        purpose = 'focus_z'
    if purpose not in {'', 'focus_z', 'slow_energy', 'controlled_aberration'}:
        raise ValueError('Unknown screening diagnostic purpose')
    count = arguments.get('CohortParticleCount', 1000)
    required = 13 if purpose == 'controlled_aberration' else 3 if purpose else 0
    if type(count) is not int or (count != required if required else count not in {100, 1000}):
        raise ValueError('DiagnosticPurpose requires its controlled cohort size: focus_z/slow_energy use N=3 and controlled_aberration uses N=13.')
    step = arguments.get('TrajectoryStepScaleOverride')
    if step is not None:
        step = require_number(step, 'TrajectoryStepScaleOverride')
        if not math.isfinite(step) or step <= 0:
            raise ValueError('TrajectoryStepScaleOverride must be finite and positive.')
    return purpose, count, step


def _verify(manifest, status, mode, *, outputs=(), inputs=(), historical=False):
    owner = 'multi_reflection_tof'
    if historical:
        identity = load_json_object(manifest)
        owner, mode = identity['project'], identity['mode']
        if (owner, mode) not in {('instrument_assembly', 'oa_mr'),
                ('multi_reflection_tof', 'finite_3d_two_prism_voltage_trial')}:
            raise ValueError('Read-only flight evidence has an unsupported owner/mode pair.')
    elif mode == 'oa_mr':
        owner = 'instrument_assembly'
    projection = ('mrtof_native_bunch_workpoint_consumer_v1' if mode == 'downstream_fixed_grid_workpoint_iteration'
        else 'mrtof_native_bunch_bank_consumer_v1' if mode == 'native_corridor_detached_response_bank'
        else 'mrtof_static_screening_center_v1')
    admission.verify_run_manifest(manifest, require_status=status, require_project=owner,
        require_mode=mode, **(dict(consumer_projection_id=projection, consumed_outputs=outputs, consumed_inputs=inputs)
                             if outputs or inputs else {}),
        retention_api=admission.retention_api)


def _path(arguments, name):
    value = arguments.get(name)
    return Path(value).resolve(strict=True) if value else None


def _declared_output(manifest, name):
    records = [row for row in load_json_object(manifest)['outputs'] if Path(row['path']).name == name]
    if len(records) != 1:
        raise ValueError('Manifest must declare exactly one '+name)
    path = Path(records[0]['path'])
    return path if path.is_absolute() else manifest.parent/path


def _admit(arguments, session, *, source_stack=None):
    """Keep the old scientific selection, using the existing read-only owners."""
    purpose, count, step = _options(arguments)
    workpoint = _path(arguments, 'WorkpointRunPath')
    manifest = workpoint/'run_manifest.json'
    config = load_json_object(workpoint/'run_config.json')
    static = config['parameters'].get('corridor_field') in {'comsol_static_scalar_v', 'native_static_pa'}
    bank = _path(arguments, 'NativeCorridorBankRunPath')
    binding = _path(arguments, 'FieldBindingPath')
    source = _path(arguments, 'BunchSourceReceiptPath')
    initial = _path(arguments, 'InitialCohortRunPath')
    variation = _path(arguments, 'MirrorVoltageVariationPath')
    if static and (bank or arguments.get('NativeFamilyManifest') is not None):
        raise ValueError('Static screening cannot consume a native field bank or family.')
    if not static and binding:
        raise ValueError('Native workpoint cannot be rebound to a static field.')
    if not static and initial and variation:
        raise ValueError('An existing static cohort cannot be rebound to a new mirror-voltage variation.')
    handoff_path = _declared_output(manifest, 'best_physical_workpoint_handoff.json')
    family_manifest = None
    if not static:
        if bank is None:
            raise ValueError('Native screening requires its bound field bank')
        family_manifest = admission.bound_native_family(manifest, arguments.get('NativeFamilyManifest'))
        family_path = Path(family_manifest['path'])
        _verify(manifest, 'success', 'downstream_fixed_grid_workpoint_iteration',
                outputs=(handoff_path,), inputs=(('native_family_manifest', family_path),))
        _verify(bank/'run_manifest.json', 'success', 'native_corridor_detached_response_bank',
            outputs=(bank/'results/pa_family_cache_publication.json',))
    else:
        _verify(manifest, 'success', 'downstream_fixed_grid_workpoint_iteration')
    source_manifest = source.parent.parent/'run_manifest.json'
    _verify(source_manifest, 'success', 'deterministic_bunch_source_materialization')
    handoff_path = manifest_output(manifest, 'best_physical_workpoint_handoff.json')
    handoff = load_json_object(handoff_path)
    if handoff['status'] != 'within_tolerance':
        from msplatform.applications.mr_workpoint_observation import select_best_physical_workpoint
        history = load_json_object(manifest_output(manifest, 'iteration_history.json'))
        handoff = select_best_physical_workpoint(history['decisions'])
        handoff_path = session.declare_file(session.input_dir/'qualified_workpoint_handoff.json', 'required_evidence')
        write_json_atomic(handoff_path, handoff)
    if (handoff['role'] != 'mrtof_best_physical_workpoint_handoff' or handoff['status'] != 'within_tolerance'
            or handoff['qualification'] != 'workpoint_bunch_screening_authorized'):
        raise ValueError('Workpoint handoff does not authorize bunch screening.')
    voltages = [require_number(v, 'handoff voltage') for v in handoff['selected_workpoint']['voltages_v']]
    if len(voltages) != 4:
        raise ValueError('Handoff voltage vector is invalid.')
    selected = None
    if static:
        selected = admission.selected_static_center(workpoint, handoff)
        if source_stack is not None:
            from msplatform.applications.mr_workpoint_audit import _hold_trial_sources
            _hold_trial_sources(source_stack, [Path(selected['manifest'])])
        problem = admission.static_center_problem(selected, Path(config['inputs']['contract']), source,
            _path(arguments, 'GeometryReviewRunPath'))
        if binding is None:
            binding = Path(selected['materialization']['field_binding']['path']).resolve(strict=True)
        if source_stack is not None:
            source_stack.enter_context(guarded_input_records([file_record(binding, 'required_evidence')]))
        mirror_inputs = selected['config']['inputs']
    else:
        problem = config['parameters']['native_recovery_problem']
        mirror_inputs = config['inputs']
    if variation is None and mirror_inputs.get('terminal_time_mirror_voltage_variation'):
        variation = Path(mirror_inputs['terminal_time_mirror_voltage_variation']).resolve(strict=True)
    if static:
        admission.validate_static_field(selected, binding, str(variation) if variation else '',
            Path(config['inputs']['contract']), voltages)
    provider = Path(problem['accelerator_provider_receipt']).resolve(strict=True)
    bundle = None if static else Path(problem['native_system_runtime_bundle']).resolve(strict=True)
    contract = (workpoint/'inputs/contract.json').resolve(strict=True)
    if file_sha256(contract).lower() != problem['contract_sha256'].lower():
        raise ValueError('Workpoint frozen contract identity differs from its physical-problem identity.')
    source_data = load_json_object(source)
    if source_data['particle_count'] < count:
        raise ValueError('Screening source is smaller than the requested cohort.')
    if source_data['cohort_role'] != ('controlled_diagnostic' if purpose else 'formal_volume'):
        raise ValueError('Screening requires the requested source cohort role.')
    expected_y = load_json_object(contract)['accelerator']['focus_y_anchor']['project_y_mm'] + source_data['source_y_offset_mm']
    if abs(source_data['nominal_center_state']['position_workbench_mm'][1] - expected_y) > 1e-9:
        raise ValueError('Screening source centre does not match the workpoint accelerator y pose.')
    if manifest_output(source_manifest, 'bunch_source_receipt.json') != source:
        raise ValueError('Requested source receipt is not the source manifest receipt.')
    child = dict(run_id=cohort_run_id(arguments['RunId'], count), repository_root=str(session.context.workspace),
        mirror_run_path=problem['mirror'], stripe_run_path=problem['stripe'],
        bunch_source_receipt_path=str(source), bunch_particle_id_min=1, bunch_particle_id_max=count,
        contract_path=str(contract), retain_gui_workbench=True,
        stripe1_voltage_v=voltages[0], stripe2_voltage_v=voltages[1], prism1_voltage_v=voltages[2], prism2_voltage_v=voltages[3],
        trajectory_profile_id=problem['trajectory_profile'],
        trajectory_step_scale=problem['trajectory_step_scale'] if step is None else step,
        accelerator_source_y_offset_mm=problem['source_y_offset_mm'], accelerator_provider_receipt_path=str(provider),
        composition_plan_path=str(_path(arguments, 'CompositionPlanPath')))
    if static:
        child['field_binding_path'] = str(binding)
    else:
        child.update(native_corridor_bank_run_path=str(bank), native_system_runtime_bundle_path=str(bundle),
            native_family_manifest=family_manifest)
    for source_name, target_name in (('LocalScopePath', 'local_scope_path'),
            ('CohortBatchContinuationRunPath', 'batch_continuation_run_path')):
        path = _path(arguments, source_name)
        if path:
            child[target_name] = str(path)
    if variation:
        child['mirror_voltage_variation_path'] = str(variation)
    geometry_config = selected['config'] if static else config
    if initial is None:
        try:
            oa_contract = Path(geometry_config['inputs']['accelerator_component_contract']).resolve(strict=True)
            profile = geometry_config['parameters']['accelerator_geometry_profile_id']
        except KeyError as error:
            raise ValueError('New cohort construction requires complete frozen OA authority from the selected workpoint; legacy fixed evidence remains read-only.') from error
        if not isinstance(profile, str) or not profile.strip():
            raise ValueError('Selected workpoint lacks its OA geometry profile ID.')
        authority = Path(selected['manifest']) if static else manifest
        identity = load_json_object(authority)
        admission.verify_run_manifest(authority, require_status=identity['status'], require_project=identity['project'],
            require_mode=identity['mode'], consumer_projection_id='mrtof_oa_geometry_authority_v1',
            consumed_inputs=(('accelerator_component_contract', oa_contract),), retention_api=admission.retention_api)
        child.update(accelerator_component_contract_path=str(oa_contract), accelerator_geometry_profile_id=profile)
    inputs = dict(workpoint_manifest=manifest, workpoint_handoff=handoff_path, contract=contract,
        source_receipt=source, source_manifest=source_manifest, accelerator_provider_receipt=provider)
    if static:
        inputs.update(selected_center_manifest=Path(selected['manifest']),
            selected_center_materialization=Path(selected['materialization_path']),
            selected_center_config=Path(selected['manifest']).parent/'run_config.json', static_field_binding=binding)
    else:
        inputs.update(native_bank_manifest=bank/'run_manifest.json', native_family_manifest=family_path,
            native_system_runtime_bundle=bundle)
    if variation:
        inputs['mirror_voltage_variation'] = variation
    return dict(purpose=purpose, count=count, voltages=voltages, static=static, selected=selected,
        binding=binding, source=source, initial=initial, child=child, inputs=inputs)


def _measure(session, *, arguments, context, artifact_store):
    from msplatform.applications.oa_mr import execute
    from msplatform.inputs.oa_mr import OaMrContinuousFlightRequest
    from msplatform.applications.mr_workpoint_audit import _hold_trial_sources

    with ExitStack() as held:
        manifests = [Path(arguments['WorkpointRunPath'])/'run_manifest.json',
            Path(arguments['BunchSourceReceiptPath']).parent.parent/'run_manifest.json']
        if arguments.get('NativeCorridorBankRunPath'):
            manifests.append(Path(arguments['NativeCorridorBankRunPath'])/'run_manifest.json')
        if arguments.get('GeometryReviewRunPath'):
            manifests.append(Path(arguments['GeometryReviewRunPath'])/'run_manifest.json')
        _hold_trial_sources(held, manifests)
        admitted = _admit(arguments, session, source_stack=held)
        extra_manifests = []
        if admitted['initial']:
            extra_manifests.append(admitted['initial']/'run_manifest.json')
        _hold_trial_sources(held, list(dict.fromkeys(extra_manifests)))
        selected_records = [file_record(Path(v), 'required_evidence') for k, v in admitted['child'].items()
            if isinstance(v, str) and k.endswith('_path') and Path(v).is_file()]
        named_records = [(name, file_record(path, 'required_evidence')) for name, path in admitted.get('inputs', {}).items()]
        named_paths = {Path(record['path']).resolve() for _, record in named_records}
        selected_records = [record for record in selected_records if Path(record['path']).resolve() not in named_paths]
        with guarded_input_records([*selected_records, *(record for _, record in named_records)]):
            for index, record in enumerate(selected_records):
                session.add_input(f'cohort_input_{index}', record)
            for name, record in named_records:
                session.add_input(name, record)
            if admitted['initial'] is None:
                request = session.declare_file(session.input_dir/'cohort_request.json', 'required_evidence')
                write_json_atomic(request, admitted['child'])
                receipt = execute(OaMrContinuousFlightRequest(file_record(request, 'required_evidence')),
                    context=context, artifact_store=artifact_store)
                if receipt['status'] == 'failed':
                    raise ValueError('OA-MR scientific cohort failed: '+admitted['child']['run_id'])
                cohort_manifest = Path(receipt['manifest']['path'])
            else:
                cohort_manifest = admitted['initial']/'run_manifest.json'
            _verify(cohort_manifest, 'success', 'oa_mr', historical=admitted['initial'] is not None)
            gate_path = manifest_output(cohort_manifest, 'bunch_collection_gate.json')
            gate = load_json_object(gate_path)
            validate_recorded_cohort(cohort_manifest.parent/'summary.json', admitted['source'],
                particle_count=admitted['count'], voltages_v=admitted['voltages'],
                config_path=cohort_manifest.parent/'run_config.json',
                field_binding_path=admitted['binding'] if admitted['static'] else None)
            reuse = ('one_checkpointed_native_fast_adjust_family__no_pa_copy_or_refine' if not admitted['static']
                else 'published_native_static_pa__four_read_only_collision_instances'
                if admitted['selected']['materialization']['field_binding']['mode'] == 'native_static_pa'
                else 'published_comsol_scalar_v__four_read_only_collision_instances')
            purpose = admitted['purpose'] or 'candidate_bunch_metrics'
            output = dict(schema_version=1, role='mrtof_native_corridor_bunch_screening',
                status='hard_stop' if gate['hard_stop'] else 'complete', purpose=purpose, pa_reuse=reuse,
                accelerator_field_mode='static', cohort_run_manifest=str(cohort_manifest), cohort_collection_gate=str(gate_path),
                next_action=f"analyze_controlled_{admitted['purpose']}_response_only" if admitted['purpose']
                    else 'stop_below_collection_hard_minimum' if gate['hard_stop']
                    else f"analyze_complete_n{admitted['count']}_candidate_resolution")
            write_json_atomic(session.declare_file(session.result_dir/'bunch_screening_result.json', 'required_evidence'), output)
            summary = dict(schema_version=1, role='mrtof_native_corridor_bunch_screening_summary', status='success',
                purpose=purpose, cohort_collection_gate=gate, accelerator_field_mode='static', pa_reuse=reuse)
            write_json_atomic(session.declare_file(session.artifact_run_dir/'summary.json', 'required_evidence'), summary)
            return result(session, summary, 'success')


def execute_screening(context, *, artifact_store, run_id, arguments, policy, retention, limits, committed_new_bytes):
    """Use the condition's existing Store; no standalone execution or broker."""
    scope = current_managed_native_store()
    if scope is None or scope['store'] is not artifact_store:
        raise ValueError('Bunch screening requires its active condition Store scope')
    if arguments.get('RunId') != run_id:
        raise ValueError('Screening RunId differs from its Store identity')
    unknown = set(arguments) - {'RunId', 'WorkpointRunPath', 'NativeCorridorBankRunPath', 'NativeFamilyManifest', 'FieldBindingPath',
        'GeometryReviewRunPath', 'BunchSourceReceiptPath', 'CompositionPlanPath', 'LocalScopePath',
        'MirrorVoltageVariationPath', 'InitialCohortRunPath', 'CohortBatchContinuationRunPath',
        'CohortParticleCount', 'FocusDiagnosticOnly', 'DiagnosticPurpose',
        'TrajectoryStepScaleOverride', 'SimionExe', 'WorkspaceRoot', 'ArtifactRoot', 'PythonExe'}
    if unknown:
        raise ValueError('Unknown screening arguments: '+', '.join(sorted(unknown)))
    _options(arguments)
    cohort_run_id(run_id, arguments.get('CohortParticleCount', 1000))
    from msplatform.execution.powershell_action import argument_file_records
    records = [*argument_file_records(arguments), file_record(Path(admission.__file__), 'required_evidence')]
    return run_managed_stage(context, artifact_store=artifact_store,
        descriptor=dict(project='multi_reflection_tof', mode='mr_bunch_screening', software=['SIMION 2020', 'Python 3.11']),
        run_id=run_id, payload=dict(store_managed=True, scientific_child='bunch_screening', arguments=dict(arguments)),
        committed_new_bytes=committed_new_bytes, commitment_inputs=[policy, *records], retention=retention,
        expected_operation_ids=(), operation_dependencies={},
        action=partial(_measure, arguments=arguments, context=context, artifact_store=artifact_store),
        action_record=file_record(Path(__file__), 'required_evidence'),
        use_short_execution_path=True, completion_api=no_particle_batch_completion_api)
