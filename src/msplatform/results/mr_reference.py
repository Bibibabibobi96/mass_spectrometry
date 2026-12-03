"""Read manifest-bound MR reference evidence without loading native payloads."""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from msplatform.io.file_identity import file_sha256
from msplatform.io.manifest_records import record_path
from msplatform.io.manifest_records import verify_record


def _read(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"Expected a JSON object: {path}")
    return value


def verified_reference(run: Path, relative: str, *, required_status: str = "success") -> Path:
    """Verify the exact consumed record without loading historical field payloads."""
    manifest = _read(run / "run_manifest.json")
    if (required_status not in {"success", "interrupted"}
            or manifest.get("project") != "multi_reflection_tof" or manifest.get("status") != required_status):
        raise ValueError(f"reference must be an MR run with status {required_status}")
    verify_record("reference run config", manifest["run_config"], base_dir=run)
    config = _read(record_path(manifest["run_config"], base_dir=run))
    desired = (run / relative).resolve()
    config_records = [record for record in config.get("inputs", {}).values()
                      if isinstance(record, dict) and {"path", "bytes", "sha256"} <= record.keys()]
    records = [*manifest.get("inputs", {}).values(), *config_records, *manifest["outputs"]]
    matches = [record for record in records if record_path(record, base_dir=run) == desired]
    if not matches:
        raise ValueError(f"reference manifest does not bind {relative}")
    for record in matches:
        verify_record("consumed MR reference", record, base_dir=run)
    return desired


def _identity(path: Path) -> dict[str, Any]:
    return {"path": str(path.resolve()), "sha256": file_sha256(path), "bytes": path.stat().st_size}


def _bound_file(identity: dict[str, Any], relative_to: Path) -> Path:
    path = Path(identity["path"])
    if not path.is_absolute():
        path = relative_to / path
    if file_sha256(path).lower() != identity["sha256"].lower():
        raise ValueError(f"Bound source SHA-256 differs: {path}")
    if path.stat().st_size != identity["bytes"]:
        raise ValueError(f"Bound source byte count differs: {path}")
    return path


def _finite(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{label} must be finite")
    return float(value)


def derive_candidate_authority(
    request: dict[str, Any], source_authority: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, str]]:
    """Admit recorded MR mirror evidence, then derive the physical authority.

    Current solver metadata is not consumed. Reference seals inherit size-only
    admission; native model payloads are neither copied nor rehashed here.
    """
    from msplatform.io.manifest_records import named_manifest_record, present_sealed_manifest_record
    from msplatform.components.multi_reflection_tof.candidate_contract import CandidateContractError, load_contract
    from msplatform.components.multi_reflection_tof.physical_model import mirror_power_supply_limits
    from msplatform.components.multi_reflection_tof.candidate_voltage import candidate_authority, candidate_from_mirror_reference

    if request.get("schema_version") != 1 or request.get("role") not in (
        "mrtof_same_mesh_field_provider_request", "mrtof_native_static_field_provider_request"
    ):
        raise ValueError("unsupported field provider request")
    mirror_paths = {}
    if request.get("mirror_voltage_variation_path"):
        reference = Path(request["mirror_reference_trial_manifest"])
        reference_manifest = _read(reference)
        for name in (
            "fixed_mirror_stripe_downstream_authority.json", "mirror_exact_k_summary.json",
            "dual_stripe_exact_k_summary.json", "trajectory_contract.json",
            "two_prism_trial_materialization.json",
        ):
            item = named_manifest_record(reference_manifest["inputs"], name, error_type=CandidateContractError)
            path = Path(item["path"])
            present_sealed_manifest_record(reference, path)
            mirror_paths[name] = str(path)
        trajectory = load_contract(Path(mirror_paths["trajectory_contract.json"]))
        contract = load_contract(
            Path(request["mirror_contract_path"]),
            inherited_detector_return_path=trajectory["accelerator"]["detector_return_path"],
            inherited_mirror_power_supply_limits_v=mirror_power_supply_limits(trajectory),
        )
        candidate = candidate_from_mirror_reference(
            source_authority, request["candidate_voltages_v"], trajectory=trajectory, contract=contract,
            reference_authority=_read(Path(mirror_paths["fixed_mirror_stripe_downstream_authority.json"])),
            mirror_summary=_read(Path(mirror_paths["mirror_exact_k_summary.json"])),
            dual_summary=_read(Path(mirror_paths["dual_stripe_exact_k_summary.json"])),
            reference_trial=_read(Path(mirror_paths["two_prism_trial_materialization.json"])),
            variation=_read(Path(request["mirror_voltage_variation_path"])),
        )
        mirror_paths["terminal_time_mirror_voltage_variation.json"] = request["mirror_voltage_variation_path"]
        mirror_paths["mirror_update_contract.json"] = request["mirror_contract_path"]
    else:
        candidate = candidate_authority(source_authority, request["candidate_voltages_v"])
    return candidate, mirror_paths
