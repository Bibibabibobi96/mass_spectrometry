"""Select MR reference evidence and derive the requested physical field authority."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from msplatform.applications.mr_physical_model import admit_recorded_mr_model
from msplatform.components.multi_reflection_tof.physical_model import mirror_power_supply_limits
from msplatform.components.multi_reflection_tof.voltage_authority import resolve_voltage_authority, candidate_from_mirror_reference
from msplatform.contracts.machine_contracts import ModelContractError
from msplatform.io.manifest_records import named_manifest_record, present_sealed_manifest_record
from msplatform.results.mr_reference import _read as read_json_object


def derive_reference_field_authority(
    request: dict[str, Any], source_authority: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, str]]:
    """Derive voltages from the selected physical reference and small records."""

    if request.get("schema_version") != 1 or request.get("role") not in (
        "mrtof_same_mesh_field_provider_request", "mrtof_native_static_field_provider_request"
    ):
        raise ValueError("unsupported field provider request")
    mirror_paths = {}
    if request.get("mirror_voltage_variation_path"):
        reference = Path(request["mirror_reference_trial_manifest"])
        reference_manifest = read_json_object(reference)
        for name in (
            "fixed_mirror_stripe_downstream_authority.json", "mirror_exact_k_summary.json",
            "dual_stripe_exact_k_summary.json", "trajectory_contract.json",
            "two_prism_trial_materialization.json",
        ):
            item = named_manifest_record(reference_manifest["inputs"], name, error_type=ModelContractError)
            path = Path(item["path"])
            present_sealed_manifest_record(reference, path)
            mirror_paths[name] = str(path)
        trajectory = admit_recorded_mr_model(Path(mirror_paths["trajectory_contract.json"]))
        contract = admit_recorded_mr_model(
            Path(request["mirror_contract_path"]),
            inherited_detector_return_path=trajectory["accelerator"]["detector_return_path"],
            inherited_mirror_power_supply_limits_v=mirror_power_supply_limits(trajectory),
        )
        candidate = candidate_from_mirror_reference(
            source_authority, request["candidate_voltages_v"], trajectory=trajectory, contract=contract,
            reference_authority=read_json_object(Path(mirror_paths["fixed_mirror_stripe_downstream_authority.json"])),
            mirror_summary=read_json_object(Path(mirror_paths["mirror_exact_k_summary.json"])),
            dual_summary=read_json_object(Path(mirror_paths["dual_stripe_exact_k_summary.json"])),
            reference_trial=read_json_object(Path(mirror_paths["two_prism_trial_materialization.json"])),
            variation=read_json_object(Path(request["mirror_voltage_variation_path"])),
        )
        mirror_paths["terminal_time_mirror_voltage_variation.json"] = request["mirror_voltage_variation_path"]
        mirror_paths["mirror_update_contract.json"] = request["mirror_contract_path"]
    else:
        candidate = resolve_voltage_authority(source_authority, request["candidate_voltages_v"])
    return candidate, mirror_paths
