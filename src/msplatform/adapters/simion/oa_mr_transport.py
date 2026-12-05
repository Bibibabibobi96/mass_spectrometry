"""SIMION OA–MR transport resource and typed-request argv encoding."""
from __future__ import annotations
from importlib.resources import files
import json
from pathlib import Path
from typing import Any, Mapping



_PATH_OPTIONS = {
    "local_scope_path": "LocalScopePath",
    "native_corridor_bank_run_path": "NativeCorridorBankRunPath",
    "native_system_runtime_bundle_path": "NativeSystemRuntimeBundlePath",
    "field_binding_path": "FieldBindingPath",
    "accelerator_pulse_schedule_path": "AcceleratorPulseSchedulePath",
    "mirror_voltage_variation_path": "MirrorVoltageVariationPath",
    "contract_path": "ContractPath",
    "bunch_source_receipt_path": "BunchSourceReceiptPath",
    "batch_continuation_run_path": "BatchContinuationRunPath",
}
_VALUE_OPTIONS = {
    "accelerator_component_contract_path": "AcceleratorComponentContractPath",
    "accelerator_geometry_profile_id": "AcceleratorGeometryProfileId",
    "mirror_run_path": "MirrorRunPath",
    "stripe_run_path": "StripeRunPath",
    "accelerator_provider_receipt_path": "AcceleratorProviderReceiptPath",
    "composition_plan_path": "CompositionPlanPath",
    "prism1_voltage_v": "Prism1VoltageV",
    "prism2_voltage_v": "Prism2VoltageV",
    "stripe1_voltage_v": "Stripe1VoltageV",
    "stripe2_voltage_v": "Stripe2VoltageV",
    "trajectory_profile_id": "TrajectoryProfileId",
    "trajectory_step_scale": "TrajectoryStepScale",
    "accelerator_source_y_offset_mm": "AcceleratorSourceYOffsetMm",
    "accelerator_y_anchor_mm": "AcceleratorYAnchorMm",
    "bunch_particle_id_min": "BunchParticleIdMin",
    "bunch_particle_id_max": "BunchParticleIdMax",
}
_SWITCH_OPTIONS = {
    "pulse_accelerator_until_initial_exit": "PulseAcceleratorUntilInitialExit",
    "accelerator_safe_exit_only": "AcceleratorSafeExitOnly",
    "retain_gui_workbench": "RetainGuiWorkbench",
}


def _controller_arguments(request: Mapping[str, Any]) -> list[str]:
    arguments = []
    for name, option in _VALUE_OPTIONS.items():
        if name in request and request[name] is not None:
            arguments.extend((f"-{option}", str(request[name])))
    for name, option in _PATH_OPTIONS.items():
        if name in request and request[name]:
            arguments.extend((f"-{option}", str(request[name])))
    for name, option in _SWITCH_OPTIONS.items():
        if request.get(name) is True:
            arguments.append(f"-{option}")
    if "inherited_host_resource_lease" in request:
        arguments.extend(("-InheritedHostResourceLeaseJson", json.dumps(
            request["inherited_host_resource_lease"], separators=(",", ":"), allow_nan=False)))
    return arguments


def transport_path() -> Path:
    return (Path(str(files("msplatform.adapters.simion"))) / "resources/oa_mr_transport.ps1").resolve(strict=True)
