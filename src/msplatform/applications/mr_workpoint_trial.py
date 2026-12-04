"""Admit a workpoint's field against its exact frozen trial request.

This leaf prepares requests and reads sealed fields. The existing condition
Store owns provider execution and the sequential controller owns checkpoints.
"""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any, Mapping

from msplatform.applications import static_field_binding as fields
from msplatform.applications import mr_field_authority
from msplatform.io.file_identity import file_sha256
from msplatform.io.strict_json import load_json_object


def prepare_trial_field_request(provider: Mapping[str, Any], binding: Mapping[str, Any],
                                arguments: Mapping[str, Any]) -> dict[str, Any]:
    """Resolve the actual four-axis target without changing the frozen source."""
    request = deepcopy(dict(provider))
    if (request['role'] == 'mrtof_native_static_field_provider_request'
            and 'consumer_view' not in binding):
        request['numerical_contract_path'] = str(arguments['ContractPath'])
    voltages = binding.get('authority', {}).get('analyzer_electrode_voltages_v', [])
    request['candidate_voltages_v'] = {
        's1': float(arguments['Stripe1VoltageV'] if 'Stripe1VoltageV' in arguments else voltages[10]),
        's2': float(arguments['Stripe2VoltageV'] if 'Stripe2VoltageV' in arguments else voltages[12]),
        'p1': float(arguments['Prism1VoltageV']), 'p2': float(arguments['Prism2VoltageV']),
    }
    if 'MirrorVoltageVariationPath' in arguments:
        request['mirror_voltage_variation_path'] = str(arguments['MirrorVoltageVariationPath'])
        request['mirror_contract_path'] = str(arguments['ContractPath'])
        if 'mirror_reference_trial_manifest' not in request:
            raise ValueError('Mirror field update requires its frozen reference trial manifest.')
    elif 'mirror_voltage_variation_path' in request:
        raise ValueError('Provider mirror variation must also be consumed by the actual centre trial.')
    return request


def source_field_matches(request: Mapping[str, Any], contract_path: Path | None = None) -> bool:
    """Reuse only identical physics and every declared native stopping rule."""
    source = fields.load_binding(Path(request['source_binding_path']), _allow_responses=False)
    authority, _ = mr_field_authority.derive_reference_field_authority(request, source['authority'])
    if source.get('consumer_view'):
        profiles = [load_json_object(Path(path))['simion']['numerical_profiles']['native_static_field']
                    for path in (request['numerical_contract_path'], contract_path)]
        for profile in profiles:
            profile.pop('consumer_view', None)
        if profiles[0] != profiles[1]:
            raise ValueError('provider storage and trajectory field numerics differ')
    return authority == source['authority'] and (
        request['role'] != 'mrtof_native_static_field_provider_request'
        or fields.native_numerics_match(source, request['numerical_contract_path']))


def retained_provider_binding(request: Mapping[str, Any], reference: Mapping[str, Any],
                              consumer: str, old_trial: Path) -> str:
    """Admit a sealed provider left by a stopped trial, without running it again."""
    from msplatform.results.static_field_lineage import _record
    from msplatform.execution.retention import verify_record

    manifest_path = Path(reference['provider_manifest'])
    old_request = Path(reference['request_path'])
    assert reference['operation'] in ('compose', 'refine') and manifest_path.parent.name == reference['child_run_id']+'-field', 'Retained provider ownership differs'
    if reference['operation'] == 'refine':
        assert not any(key in request for key in ('response_basis_paths', 'response_axis', 'te1_reference_path', 'consumer_view_source_path', 'reuse_source_levels')), 'Retained direct request contains response/reuse/view instructions'
        config_path = manifest_path.with_name('run_config.json')
        assert load_json_object(config_path)['parameters']['operation'] == 'refine', 'Retained direct provider operation differs'
    if old_trial.exists():
        old = load_json_object(old_trial)
        assert consumer == 'prepared' and old.get('run_id') == reference['child_run_id'] and old.get('status') in ('failed', 'interrupted'), 'Retained provider already has a successful or incompatible trial result'
    assert file_sha256(manifest_path).lower() == reference['provider_manifest_sha256'] and file_sha256(old_request).lower() == reference['request_sha256'], 'Retained provider reference changed'
    manifest = load_json_object(manifest_path)
    assert manifest['status'] == 'success' and manifest['mode'] == 'native_static_field_provider' and manifest['run_id'] == reference['child_run_id']+'-field', 'Retained provider is not successful'
    if reference['operation'] == 'refine':
        assert file_sha256(config_path).lower() == manifest['run_config']['sha256'].lower(), 'Retained direct provider configuration changed'
    assert manifest['inputs']['request']['sha256'].lower() == reference['request_sha256'], 'Retained provider request differs'
    summary = manifest_path.with_name('summary.json')
    verify_record('retained_provider_summary', _record(manifest_path, summary), base_dir=manifest_path.parent)
    binding_path = Path(load_json_object(summary)['field_binding'])
    verify_record('retained_provider_binding', _record(manifest_path, binding_path), base_dir=manifest_path.parent)
    binding = fields.load_binding(binding_path, _allow_responses=False)
    source = fields.load_binding(Path(request['source_binding_path']), _allow_responses=False)
    authority, _ = mr_field_authority.derive_reference_field_authority(request, source['authority'])
    assert binding['authority'] == authority and fields.native_numerics_match(binding, request['numerical_contract_path']) and fields.native_response_operator(binding, authority) == fields.native_response_operator(source, authority), 'Retained provider target or operator differs'
    return str(binding_path)


def oa_mr_trial_request(arguments: Mapping[str, Any], repository_root: str) -> dict[str, Any]:
    """Translate the controller's explicit trial options to the OA–MR input contract."""
    option_map = {
        'AcceleratorComponentContractPath': 'accelerator_component_contract_path',
        'AcceleratorGeometryProfileId': 'accelerator_geometry_profile_id',
        'MirrorRunPath': 'mirror_run_path',
        'StripeRunPath': 'stripe_run_path',
        'AcceleratorProviderReceiptPath': 'accelerator_provider_receipt_path',
        'CompositionPlanPath': 'composition_plan_path',
        'LocalScopePath': 'local_scope_path',
        'Prism1VoltageV': 'prism1_voltage_v',
        'Prism2VoltageV': 'prism2_voltage_v',
        'Stripe1VoltageV': 'stripe1_voltage_v',
        'Stripe2VoltageV': 'stripe2_voltage_v',
        'NativeCorridorBankRunPath': 'native_corridor_bank_run_path',
        'NativeSystemRuntimeBundlePath': 'native_system_runtime_bundle_path',
        'FieldBindingPath': 'field_binding_path',
        'PulseAcceleratorUntilInitialExit': 'pulse_accelerator_until_initial_exit',
        'AcceleratorSafeExitOnly': 'accelerator_safe_exit_only',
        'AcceleratorPulseSchedulePath': 'accelerator_pulse_schedule_path',
        'MirrorVoltageVariationPath': 'mirror_voltage_variation_path',
        'ContractPath': 'contract_path',
        'BunchSourceReceiptPath': 'bunch_source_receipt_path',
        'BatchContinuationRunPath': 'batch_continuation_run_path',
        'BunchParticleIdMin': 'bunch_particle_id_min',
        'BunchParticleIdMax': 'bunch_particle_id_max',
        'TrajectoryProfileId': 'trajectory_profile_id',
        'TrajectoryStepScale': 'trajectory_step_scale',
        'AcceleratorSourceYOffsetMm': 'accelerator_source_y_offset_mm',
        'AcceleratorYAnchorMm': 'accelerator_y_anchor_mm',
        'NativeFamilyManifest': 'native_family_manifest',
        'InheritedHostResourceLease': 'inherited_host_resource_lease',
        'RetainGuiWorkbench': 'retain_gui_workbench',
    }
    request = {'run_id': str(arguments['RunId']), 'repository_root': repository_root}
    for key, target in option_map.items():
        value = arguments.get(key)
        if value is None or isinstance(value, str) and not value.strip():
            continue
        request[target] = value
    return request
