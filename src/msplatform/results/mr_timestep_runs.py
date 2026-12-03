"""Read and validate sealed MR timestep comparison records."""
from __future__ import annotations
import json
from pathlib import Path
from typing import Any
from msplatform.io.file_identity import file_sha256
from msplatform.contracts.machine_contracts import CandidateContractError

_PROJECT = "multi_reflection_tof"
_MODE = "finite_3d_two_prism_voltage_trial"
_IDENTITY_INPUTS = (
    "geometry_run_manifest", "mirror_run_manifest", "stripe_run_manifest",
    "accelerator_run_manifest", "accelerator_pulse_schedule",
    "trajectory_numerics_contract", "flight_program", "mirror_cycle_counter", "voltage_map",
    "native_corridor_bank_run_manifest", "native_corridor_bank_publication",
    "native_corridor_runtime_receipt", "native_system_runtime_bundle",
    "native_global_fallback_pa", "read_only_accelerator_pa", "read_only_detector_pa",
    "frozen_source_fly2",
)
def _load_object(path: Path, label: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise CandidateContractError(f"{label} is unreadable: {path}") from error
    if not isinstance(value, dict):
        raise CandidateContractError(f"{label} must be an object: {path}")
    return value

def _manifest_record(manifest: dict[str, Any], path: Path, label: str) -> dict[str, Any]:
    resolved = path.resolve()
    records = [
        record for record in manifest.get("outputs", [])
        if isinstance(record, dict)
        and isinstance(record.get("path"), str)
        and Path(record["path"]).resolve() == resolved
    ]
    if len(records) != 1:
        raise CandidateContractError(f"{label} is not uniquely bound by the run manifest")
    record = records[0]
    if (
        not path.is_file()
        or path.stat().st_size != int(record.get("bytes", -1))
        or file_sha256(path).lower() != str(record.get("sha256", "")).lower()
    ):
        raise CandidateContractError(f"{label} differs from its run-manifest record")
    return record


def _input_identity(manifest: dict[str, Any]) -> dict[str, Any]:
    inputs = manifest.get("inputs")
    if not isinstance(inputs, dict):
        raise CandidateContractError("run manifest has no input bindings")
    identity: dict[str, Any] = {}
    for name in _IDENTITY_INPUTS:
        record = inputs.get(name)
        if record is None and name == "accelerator_pulse_schedule":
            identity[name] = None
            continue
        if not isinstance(record, dict) or not isinstance(record.get("sha256"), str):
            raise CandidateContractError(f"run manifest lacks input identity: {name}")
        identity[name] = {
            "bytes": int(record.get("bytes", -1)),
            "sha256": record["sha256"].lower(),
        }
    return identity

def _read_run(run_dir: Path) -> dict[str, Any]:
    run_dir = run_dir.resolve()
    manifest_path = run_dir / "run_manifest.json"
    config_path = run_dir / "run_config.json"
    summary_path = run_dir / "summary.json"
    trial_path = run_dir / "results" / "two_prism_trial_materialization.json"
    observation_path = run_dir / "results" / "two_prism_trial_observation.json"
    log_path = run_dir / "logs" / "native_two_prism_flight.log"
    manifest = _load_object(manifest_path, "run manifest")
    if (
        manifest.get("project") != _PROJECT
        or manifest.get("mode") != _MODE
        or manifest.get("status") != "success"
    ):
        raise CandidateContractError("each convergence input must be a successful MR-TOF trial")
    config = _load_object(config_path, "run config")
    summary = _load_object(summary_path, "run summary")
    trial = _load_object(trial_path, "trial materialization")
    observation = _load_object(observation_path, "trial observation")
    verified_outputs = {
        path: _manifest_record(manifest, path, label)["sha256"].lower()
        for path, label in (
            (summary_path, "run summary"), (trial_path, "trial materialization"),
            (observation_path, "trial observation"), (log_path, "native flight log"),
        )
    }
    if (
        summary.get("status") != "success"
        or trial.get("status") != "materialized"
        or trial.get("source_particle_count") != 1
        or trial.get("source_expected_particle_ids") != [1]
        or trial.get("source_selection") is not None
        or observation.get("status") != "full_drift_observed"
    ):
        raise CandidateContractError("convergence input is not a completed unselected single-centre flight")
    diagnostic = observation.get("static_return_diagnostic")
    if (
        not isinstance(diagnostic, dict)
        or diagnostic.get("status") != "detector_hit"
        or diagnostic.get("event_contract_ok") is not True
        or diagnostic.get("errors") != []
        or diagnostic.get("required_event_order")
        != ["drift_phase_return", "return_p2_entry", "return_p2_pass",
            "return_positive_mirror_turn", "detector"]
    ):
        raise CandidateContractError("single-centre run does not prove the current natural-return topology")
    return {
        "run_id": str(manifest.get("run_id")), "run_dir": str(run_dir),
        "trial": trial, "config": config, "input_identity": _input_identity(manifest),
        "log_text": log_path.read_text(encoding="utf-8"),
        "manifest_sha256": file_sha256(manifest_path).lower(),
        "summary_sha256": verified_outputs[summary_path], "native_log_sha256": verified_outputs[log_path],
        "trial_receipt_sha256": verified_outputs[trial_path],
        "observation_sha256": verified_outputs[observation_path],
    }
