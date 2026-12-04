"""Installed SIMION OA–MR command transport and storage projection.

Scientific admission and Store lifecycle belong to applications. This module
only locates native resources, encodes the existing argv, and forecasts bytes.
"""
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


def _controller_path() -> Path:
    return (Path(str(files("msplatform.applications"))) / "resources/oa_mr_continuous_stage.ps1").resolve(strict=True)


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


def _native_peak(request: Mapping[str, Any], contract: Mapping[str, Any], *, read_document) -> int:
    required = 0
    package = Path(str(files("msplatform"))).resolve(strict=True)
    selected_contract = request.get("contract_path") or str(
        package / "components/multi_reflection_tof/config/mr_physical_model_v2.json")
    names = [
        selected_contract, selected_contract, selected_contract, selected_contract,
        request["mirror_run_path"] + "/summary.json",
        request["stripe_run_path"] + "/summary.json",
        request["accelerator_provider_receipt_path"],
    ]
    provider = read_document(Path(request["accelerator_provider_receipt_path"]).resolve(strict=True))
    for key in ("provider_plan", "resolved_campaign"):
        names.append(provider[key]["path"])
    names.extend(str(package / relative) for relative in (
        "components/multi_reflection_tof/fixed_mirror_stripe_operating_point.py",
        "applications/oa_mr_trial.py", "applications/mr_batch_events.py",
        "applications/mr_bunch_source.py", "results/mr_bunch_source.py",
        "components/multi_reflection_tof/bunch_source.py",
        "components/multi_reflection_tof/bunch_timing.py",
        "contracts/source_phase_space.py", "adapters/simion/particle_source_wire.py",
        "adapters/simion/resources/mr_transport.lua",
        "adapters/simion/resources/voltage_waveforms.lua",
        "adapters/simion/resources/mirror_cycle_counter.lua",
        "adapters/simion/resources/mr_electrode_voltages.lua",
        "adapters/simion/resources/run_iob_flight.lua",
    ))
    for name in ("mirror_voltage_variation_path", "bunch_source_receipt_path"):
        if request.get(name):
            names.append(request[name])
    for name in names:
        if name:
            required += Path(name).resolve(strict=True).stat().st_size
    peak = max(required, 25 * 1024**2)
    peak += int(contract.get("output_budget_bytes", 0))
    return peak



def transport_path() -> Path:
    return (Path(str(files("msplatform.adapters.simion"))) / "resources/oa_mr_transport.ps1").resolve(strict=True)
