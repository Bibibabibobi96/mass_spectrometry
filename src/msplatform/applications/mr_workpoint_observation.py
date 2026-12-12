"""Admit exact sealed MR flight observations without reopening retired PA payloads."""
from __future__ import annotations

import argparse
import hashlib
import numpy as np
import json
import re
from pathlib import Path
import shutil
from typing import Any, Mapping, Sequence

from msplatform.results.oa_mr_runtime import native_bank_identity
from msplatform.io.file_identity import file_sha256
from msplatform.io.manifest_records import (
    guarded_input_records, named_manifest_record, record_path, require_completed_terminal_publication,
    validate_file_record,
)
from msplatform.execution.retention import verify_record
from msplatform.contracts.machine_contracts import ModelContractError
from msplatform.components.multi_reflection_tof.operating_authority import load_object as _load_object, finite as _finite
from msplatform.components.multi_reflection_tof.workpoint_math import workpoint_residual_names, RESIDUAL_NAMES
from msplatform.components.multi_reflection_tof.workpoint_decisions import (
    ACCEPTANCE_NAMES, _factor, _observation_record, _prism_stage_record, _profile,
    _stripe_stage_observation, _stripe_stage_record, decide_iteration, decide_preclosure_stage,
    decide_transported_prism_preclosure, joint_ps_refinement_enabled, refresh_s_local_jacobian,
    select_best_physical_workpoint, validate_s_local_jacobian_against_history,
)
from msplatform.components.multi_reflection_tof.workpoint_math import merge_s_local_jacobian, resolve_numerics
from msplatform.assembly.models.oa_mr_flight import selected_center_source_projection
from msplatform.applications.static_field_binding import workpoint_field_problem



def trajectory_physics_identity(
    manifest: Mapping[str, Any], raw_sha256: str,
    record_name: str = "trajectory_numerics_contract",
) -> str:
    """Hash flight physics, excluding the downstream solver/controller policy."""
    record = manifest.get("inputs", {}).get(record_name)
    if not isinstance(record, Mapping):
        raise ModelContractError(f"trial manifest lacks its {record_name}")
    path = record_path(record)
    verify_record(record_name, record, base_dir=path.parent)
    if file_sha256(path).lower() != str(raw_sha256).lower():
        raise ModelContractError(f"trial {record_name} identity differs from materialization")
    contract = _load_object(path)
    profile = contract.pop("downstream_fixed_grid_workpoint_profile", None)
    if not isinstance(profile, Mapping):
        raise ModelContractError("trajectory contract lacks downstream workpoint profile")
    # This declared millimetre coordinate is a real number. PS OA pose
    # resolution may serialize -55 as -55.0 without changing flight physics.
    contract["accelerator"]["focus_y_anchor"]["project_y_mm"] = _finite(
        contract["accelerator"]["focus_y_anchor"]["project_y_mm"], "accelerator y anchor mm")
    if record_name == "reviewed_geometry_contract":
        # Review preserves its raw seal, but the flight consumes the resolved OA
        # position override. Other reviewed physics remains part of the identity.
        resolved_record = manifest.get("inputs", {}).get("trajectory_numerics_contract")
        if not isinstance(resolved_record, Mapping):
            raise ModelContractError("trial lacks its resolved trajectory contract")
        resolved_path = record_path(resolved_record)
        verify_record("trajectory_numerics_contract", resolved_record, base_dir=resolved_path.parent)
        resolved = _load_object(resolved_path)
        try:
            anchor = resolved["accelerator"]["focus_y_anchor"]["project_y_mm"]
            contract["accelerator"]["focus_y_anchor"]["project_y_mm"] = _finite(
                anchor, "resolved accelerator y anchor mm")
        except (KeyError, TypeError) as exc:
            raise ModelContractError("trial contracts lack their accelerator y anchor") from exc
    encoded = json.dumps(contract, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


_CURRENT_TRIAL = ("instrument_assembly", "oa_mr")
_HISTORICAL_TRIAL = ("multi_reflection_tof", "finite_3d_two_prism_voltage_trial")
_MATERIALIZATION = "two_prism_trial_materialization.json"
_OBSERVATION = "two_prism_trial_observation.json"


def _trial_manifest(manifest_path: Path) -> tuple[dict[str, Any], bool]:
    manifest = _load(manifest_path, "trial manifest")
    owner = manifest.get("project"), manifest.get("mode")
    if manifest.get("status") != "success" or owner not in {_CURRENT_TRIAL, _HISTORICAL_TRIAL}:
        raise ModelContractError(f"not a successful downstream trial: {manifest_path}")
    current = owner == _CURRENT_TRIAL
    if current:
        require_completed_terminal_publication(manifest_path)
        if manifest.get("role") != "simulation_run_manifest" or manifest.get("schema_version") not in {1, 2}:
            raise ModelContractError("OA–MR trial manifest role or schema differs")
    return manifest, current


def _trial_materialization_record(
    manifest_path: Path, manifest: Mapping[str, Any], *, current: bool,
) -> Mapping[str, Any]:
    if not current:
        # Only the explicitly retired MR producer published this receipt as an
        # output. It remains readable evidence, never authority for a new Fly.
        return named_manifest_record(manifest.get("outputs"), _MATERIALIZATION, error_type=ModelContractError)
    inputs = manifest.get("inputs")
    try:
        record = validate_file_record(
            inputs.get("trial_materialization") if isinstance(inputs, Mapping) else None,
            "OA–MR inputs.trial_materialization",
        )
    except ValueError as exc:
        raise ModelContractError(str(exc)) from exc
    root = manifest_path.resolve().parent
    expected = root / "results" / _MATERIALIZATION
    if record_path(record, base_dir=root) != expected:
        raise ModelContractError("OA–MR trial materialization is not the canonical run-local input")
    for other in [*(value for name, value in inputs.items() if name != "trial_materialization"),
                  *manifest.get("outputs", [])]:
        if (isinstance(other, Mapping) and isinstance(other.get("path"), str)
                and (Path(other["path"]).name == _MATERIALIZATION or record_path(other, base_dir=root) == expected)):
            raise ModelContractError("OA–MR trial materialization has more than one manifest binding")
    return record


def _verified_trial_document(
    manifest_path: Path, name: str, record: Mapping[str, Any], *, current_materialization: bool = False,
) -> tuple[Path, dict[str, Any]]:
    root = manifest_path.resolve().parent
    path = record_path(record, base_dir=root)
    if current_materialization:
        with guarded_input_records(({**record, "path": str(path)},)):
            value = _load(path, name)
            if (value.get("schema_version") != 1
                    or value.get("role") != "mrtof_finite_3d_two_prism_voltage_trial"
                    or value.get("status") != "materialized"):
                raise ModelContractError("OA–MR trial materialization role, schema, or state differs")
    else:
        verify_record(name, record, base_dir=root)
        value = _load(path, name)
    return path, value


def read_trial_materialization(
    manifest_path: Path, *, allow_cold_historical: bool = False,
) -> tuple[Path, dict[str, Any]]:
    """Read the exact materialized input; explicit retired MR evidence stays cold."""
    manifest, current = _trial_manifest(manifest_path)
    if not current and not allow_cold_historical:
        raise ModelContractError("current OA–MR trial materialization required")
    record = _trial_materialization_record(manifest_path, manifest, current=current)
    return _verified_trial_document(manifest_path, _MATERIALIZATION, record, current_materialization=current)


def trial_materialization_path(manifest_path: Path) -> Path:
    """Return the verified current path, without transferring a held handle."""
    path, _ = read_trial_materialization(manifest_path)
    return path


def read_trial_observation(manifest_path: Path, freeze_dir: Path | None = None, *, require_target_phase: bool = True) -> dict[str, Any]:
    """Read the named observation projection; do not rehash unused PA payloads."""
    manifest, current = _trial_manifest(manifest_path)
    records = {
        "run_config": manifest["run_config"],
        _OBSERVATION: named_manifest_record(manifest.get("outputs"), _OBSERVATION, error_type=ModelContractError),
        _MATERIALIZATION: _trial_materialization_record(manifest_path, manifest, current=current),
    }
    native_records = [record for record in manifest["outputs"]
                      if record_path(record, base_dir=manifest_path.parent).name == "native_corridor_runtime_family.json"]
    if len(native_records) > 1:
        raise ModelContractError("trial binds duplicate native corridor receipts")
    if native_records:
        records["native_corridor_runtime_family.json"] = native_records[0]
    documents = {}
    paths = {}
    for name, record in records.items():
        paths[name], documents[name] = _verified_trial_document(
            manifest_path, name, record, current_materialization=current and name == _MATERIALIZATION,
        )
    if freeze_dir is not None:
        freeze_dir.mkdir(parents=True, exist_ok=True)
        for name, path in paths.items():
            destination = (freeze_dir / path.name).absolute()
            shutil.copyfile(path, destination)
            verify_record(name, {**records[name], "path": str(destination)})
        shutil.copyfile(manifest_path, freeze_dir / "run_manifest.json")
    parameters = documents["run_config"].get("parameters", {})
    native_mode = parameters.get("pa_binding_mode") == "native_corridor_private_fast_adjust_family__four_instances__n1"
    if native_mode != bool(native_records):
        raise ModelContractError("native corridor binding mode and receipt disagree")
    bank_identity = native_bank_identity(documents["native_corridor_runtime_family.json"]) if native_mode else None
    observation = documents[_OBSERVATION]
    materialization = documents[_MATERIALIZATION]
    if require_target_phase and observation.get("status") not in {"full_drift_observed", "target_phase_observed", "detected"}:
        raise ModelContractError("downstream workpoint trial must observe the target drift phase")
    stripes = materialization.get("stripe_biases_v")
    prisms = observation.get("prism_voltages_v")
    if prisms != materialization.get("prism_voltages_v"):
        raise ModelContractError("observed prism voltages differ from materialization")
    residuals = observation.get("residuals")
    if not isinstance(stripes, list) or len(stripes) != 2 or not isinstance(prisms, list) or len(prisms) != 2:
        raise ModelContractError("downstream workpoint trial lacks four electrode voltages")
    if require_target_phase and not isinstance(residuals, dict):
        raise ModelContractError("downstream workpoint trial lacks its residual map")
    inputs = materialization.get("inputs")
    if not isinstance(inputs, dict):
        raise ModelContractError("downstream workpoint trial lacks frozen input identities")
    inputs = dict(inputs)
    # These three records currently point at the same resolved project contract.
    # Compare its flight-physics projection once; controller step sizes, trust
    # limits, iteration budget, and acceptance thresholds are not flight inputs.
    raw_contract_identity = inputs.pop("contract_sha256", None)
    raw_accelerator_identity = inputs.pop("accelerator_geometry_contract_sha256", None)
    raw_trajectory_identity = inputs.pop("trajectory_contract_sha256", None)
    if raw_trajectory_identity is None:
        # Legacy non-native trial fixtures predate the trajectory contract
        # input.  Their complete input map remains the strict identity.
        if raw_contract_identity is not None:
            inputs["contract_sha256"] = raw_contract_identity
        if raw_accelerator_identity is not None:
            inputs["accelerator_geometry_contract_sha256"] = raw_accelerator_identity
    elif not isinstance(raw_trajectory_identity, str) or not raw_trajectory_identity:
        raise ModelContractError("downstream workpoint trial has an invalid trajectory contract identity")
    else:
        if raw_contract_identity != raw_trajectory_identity or raw_accelerator_identity != raw_trajectory_identity:
            raise ModelContractError("resolved contract input identities disagree")
        inputs["trajectory_physics_contract_sha256"] = trajectory_physics_identity(
            manifest, raw_trajectory_identity
        )
        raw_reviewed_identity = inputs.pop("reviewed_contract_sha256", None)
        if not isinstance(raw_reviewed_identity, str) or not raw_reviewed_identity:
            raise ModelContractError("trial lacks its reviewed contract identity")
        inputs["reviewed_physics_contract_sha256"] = trajectory_physics_identity(
            manifest, raw_reviewed_identity, "reviewed_geometry_contract"
        )
    target_names = (
        "target_drift_period_ratio",
        "target_positive_mirror_turn_y_mm",
        "target_low_field_tangent_ratio_vy_over_vz",
        "target_slow_turn_y_mm",
    )
    center_projection = selected_center_source_projection(materialization, observation)
    if center_projection is not None:
        # The verified selected centre, not its diagnostic mother cohort, is
        # this N=1 controller's source identity. Keep the raw receipt in evidence.
        inputs.pop("bunch_source_receipt_sha256", None)
    field_source: dict[str, Any] = {}
    static_problem = workpoint_field_problem(materialization, field_source, trial_manifest=manifest)
    return {
        "manifest": str(manifest_path.resolve()),
        "manifest_sha256": file_sha256(manifest_path),
        "consumer_projection": {
            "id": "mrtof_downstream_workpoint_observation",
            "records": records,
            "scope": ("run_config_and_two_trial_json_records__not_full_PA_verification" if current
                      else "run_config_and_two_trial_json_outputs__not_full_PA_verification"),
            "fly2_sha256": materialization["fly2_sha256"],
            **({"field_source": field_source} if field_source else {}),
        },
        "voltages_v": [_finite(value, "downstream voltage") for value in
                       field_source.get("consumed_ps_voltages_v", (*stripes, *prisms))],
        "residual_vector": ([_finite(residuals.get(name), name) for name in workpoint_residual_names(materialization)]
                            if require_target_phase else []),
        "frozen_problem": {
            **({"prism_handoff_target": materialization["prism_handoff_target"]}
               if materialization.get("prism_handoff_target") is not None else {}),
            **({"static_field_problem": static_problem}
               if isinstance(materialization.get("field_binding"), Mapping)
               and materialization["field_binding"].get("mode") in (
                   "comsol_static_scalar_v", "native_static_pa") else {}),
            "native_bank_identity": bank_identity,
            "inputs": inputs,
            "targets": {name: _finite(materialization.get(name), name) for name in target_names},
            "source_position_project_mm": materialization.get("source_position_project_mm"),
            "source_direction_project": materialization.get("source_direction_project"),
            "trajectory_profile": materialization.get("trajectory_profile"),
            "accelerator_pulse": materialization.get("accelerator_pulse"),
            "accelerator_instance": materialization.get("accelerator_instance"),
            "mirror_voltages_v": materialization["mirror_voltages_v"],
            "selected_axial_energy_per_charge_v": materialization["selected_axial_energy_per_charge_v"],
            "source_slow_kinetic_energy_per_charge_v": materialization["source_slow_kinetic_energy_per_charge_v"],
            **({"source_center_projection": center_projection} if center_projection is not None
               else {"fly2_sha256": materialization["fly2_sha256"]}),
            "drift_phase_contract": materialization["drift_phase_contract"],
            "nonaccelerator_mesh_mm_per_gu": materialization["nonaccelerator_mesh_mm_per_gu"],
        },
    }


def assert_trial_matches_jacobian(proposal: Mapping[str, Any], child_manifest: Path) -> dict[str, Any]:
    """Bind each real observation to the audited baseline's physical problem."""
    baseline_name = proposal.get("baseline_manifest")
    if not isinstance(baseline_name, str) or not baseline_name:
        raise ModelContractError("initial Jacobian lacks its baseline manifest")
    baseline_path = Path(baseline_name)
    consumed = proposal.get("consumed_trials", [])
    matches = [item for item in consumed if isinstance(item, Mapping)
               and Path(str(item.get("manifest", ""))).resolve() == baseline_path.resolve()]
    if len(matches) != 1 or str(matches[0].get("manifest_sha256", "")).lower() != file_sha256(baseline_path).lower():
        raise ModelContractError("initial Jacobian baseline manifest identity differs")
    baseline = read_trial_observation(baseline_path)
    child = read_trial_observation(child_manifest, require_target_phase=False)
    expected, actual = baseline["frozen_problem"], child["frozen_problem"]
    if expected != actual:
        changed = sorted(key for key in set(expected) | set(actual) if expected.get(key) != actual.get(key))
        raise ModelContractError(f"child changes initial Jacobian frozen physical problem: {changed}")
    return child


SHA256_PATTERN = re.compile(r"^[0-9a-fA-F]{64}$")


def _load(path: Path, label: str) -> dict[str, Any]:
    try:
        value = _load_object(path)
    except (OSError, json.JSONDecodeError) as exc:
        raise ModelContractError(f"{label} is unreadable: {path}") from exc
    if not isinstance(value, dict):
        raise ModelContractError(f"{label} must be a JSON object")
    return value


def resolve_operating_cache_binding(
    identity: Mapping[str, Any],
    protection: Mapping[str, Any],
    *,
    expected_lease_id: str | None = None,
    expected_lease_owner: str | None = None,
) -> dict[str, Any]:
    """Bind a synthesis identity to the cache key published by its lease receipt.

    The synthesis identity intentionally has no cache key.  The child runner's
    manifest-bound protection receipt is the publication authority for that key.
    """
    native = identity.get("role") == "mrtof_private_native_corridor_family"
    bank = native_bank_identity(identity) if native else None
    if not native and (identity.get("schema_version") != 2 or identity.get("role") != "simion_standalone_operating_pa_group"):
        raise ModelContractError("operating PA cache identity is invalid")
    if not native and (not isinstance(identity.get("members"), list) or not isinstance(identity.get("synthesis"), Mapping)):
        raise ModelContractError("operating PA cache identity is incomplete")
    expected_protection_role = (
        "mrtof_native_corridor_protection_renewal"
        if native
        else "mrtof_local_operating_cache_protection_renewal"
    )
    if protection.get("schema_version") != 1 or protection.get("role") != expected_protection_role:
        raise ModelContractError("operating-cache protection receipt is invalid")
    if protection.get("status") != "success":
        raise ModelContractError("operating-cache protection renewal did not succeed")
    lease_id = protection.get("lease_id")
    lease_owner = protection.get("lease_owner")
    if not isinstance(lease_id, str) or not lease_id:
        raise ModelContractError("operating-cache protection receipt lacks lease_id")
    if not isinstance(lease_owner, str) or not lease_owner:
        raise ModelContractError("operating-cache protection receipt lacks lease_owner")
    if expected_lease_id is not None and lease_id != expected_lease_id:
        raise ModelContractError("operating-cache protection lease_id differs")
    if expected_lease_owner is not None and lease_owner != expected_lease_owner:
        raise ModelContractError("operating-cache protection lease_owner differs")
    cache_key = protection.get("cache_key")
    if not isinstance(cache_key, str) or SHA256_PATTERN.fullmatch(cache_key) is None:
        raise ModelContractError("operating-cache protection receipt lacks a SHA-256 cache_key")
    renewal = protection.get("renewal")
    if not isinstance(renewal, Mapping):
        raise ModelContractError("operating-cache protection receipt lacks renewal evidence")
    if renewal.get("lease_id") != lease_id or renewal.get("owner") != lease_owner:
        raise ModelContractError("nested renewal lease identity differs from receipt")
    protected_keys = renewal.get("protected_cache_keys")
    if not isinstance(protected_keys, list) or cache_key.lower() not in {
        str(value).lower() for value in protected_keys
    }:
        raise ModelContractError("renewed lease does not protect the published cache_key")
    generation_directory = protection.get("generation_directory")
    if not isinstance(generation_directory, str) or not generation_directory:
        raise ModelContractError("operating-cache protection receipt lacks generation_directory")
    normalized_parts = [part.lower() for part in Path(generation_directory).parts]
    if cache_key.lower() not in normalized_parts or "generations" not in normalized_parts:
        raise ModelContractError("cache generation_directory is inconsistent with cache_key")
    if native:
        if bank["cache_key"] != cache_key.upper():
            raise ModelContractError("native bank cache_key differs from protection receipt")
        if Path(str(identity.get("generation_directory", ""))).resolve() != Path(generation_directory).resolve():
            raise ModelContractError("native bank generation_directory differs from protection receipt")
    return {
        **({"native_bank_identity": bank} if native else {}),
        "schema_version": 1,
        "role": "mrtof_operating_cache_binding",
        "cache_key": cache_key.upper(),
        "generation_directory": generation_directory,
        "lease_id": lease_id,
        "lease_owner": lease_owner,
    }


def resolve_prism_controller_policy(
    policy_path: Path,
) -> dict[str, Any]:
    """Resolve a frozen P-only controller authority without changing flight inputs."""
    policy = _load(policy_path, "prism controller policy")
    if (set(policy) != {"schema_version", "role", "scope", "prediction_error_fraction_of_acceptance_tolerance",
                       "trusted_advance_multiplier"}
            or policy["schema_version"] != 1
            or policy["role"] != "mrtof_prism_controller_policy"
            or policy["scope"] != "future_prism_proposals"):
        raise ModelContractError("prism controller policy identity or scope differs")
    quality = _finite(policy["prediction_error_fraction_of_acceptance_tolerance"], "P prediction quality fraction")
    advance = _finite(policy["trusted_advance_multiplier"], "P trusted Newton fraction")
    if not 0 < quality < 1 or not 0 < advance <= 1:
        raise ModelContractError("P controller quality and Newton fractions are invalid")
    return dict(path=str(policy_path.resolve()), sha256=file_sha256(policy_path), **policy)


def _derive_saved_slow_signature(trial: dict[str, Any], manifest_path: Path) -> dict[str, Any]:
    """Project a missing signature from sealed raw events without rewriting old evidence."""
    stage = _stripe_stage_observation(trial["observation"])
    if (not isinstance(stage, Mapping) or stage.get("status") != "observed"
            or "first_slow_turn_signature" in stage):
        return trial
    signature = {"status": "unknown", "reason": "sealed centre flight log is unavailable"}
    manifest = _load(manifest_path, "source trial manifest")
    logs = [record for record in manifest.get("outputs", [])
            if record_path(record, base_dir=manifest_path.parent).name == "native_two_prism_flight.log"]
    if len(logs) > 1:
        raise ModelContractError("trial binds duplicate centre flight logs")
    if logs and record_path(logs[0], base_dir=manifest_path.parent).exists():
        from msplatform.io.mr_event_wire import parse_events
        from msplatform.components.multi_reflection_tof.workpoint_math import first_slow_turn_signature
        verify_record("first slow-turn source log", logs[0], base_dir=manifest_path.parent)
        events = parse_events(record_path(logs[0], base_dir=manifest_path.parent).read_text(encoding="utf-8"))
        origins = [event for event in events if event["kind"] == "drift_phase_origin" and event["ion"] == 1]
        if len(origins) != 1 or stage.get("particle_id") != 1:
            raise ModelContractError("saved slow-turn signature lacks unique centre phase origin")
        slows = [event for event in events if event["kind"] == "slow_turn" and event["ion"] == 1
                 and event["t_us"] > origins[0]["t_us"]]
        if not slows or slows[0].get("n") != 1:
            raise ModelContractError("saved first slow-turn identity differs from stage observation")
        measured = _finite(slows[0].get("y_mm"), "saved first slow-turn y") - _finite(
            trial["materialization"].get("target_slow_turn_y_mm"), "target slow-turn y")
        if measured != _finite(stage.get("residuals", {}).get(RESIDUAL_NAMES[2]), "saved slow-turn residual"):
            raise ModelContractError("saved first slow-turn value differs from stage observation")
        signature = first_slow_turn_signature(events, slows[0])
    field = ("center_particle_stripe_stage_validation" if "center_particle_stripe_stage_validation"
             in trial["observation"] else "center_particle_workpoint_validation")
    trial["observation"][field] = dict(stage, first_slow_turn_signature=signature)
    return trial


def read_stage_observation(manifest_path: Path, replay_path: Path | None = None) -> dict[str, Any]:
    """Overlay only registered stage evidence from one published log reanalysis."""
    trial = read_trial_observation(manifest_path, require_target_phase=False)
    records = trial["consumer_projection"]["records"]
    for key, filename in (("observation", _OBSERVATION), ("materialization", _MATERIALIZATION)):
        _, trial[key] = _verified_trial_document(manifest_path, key, records[filename])
    if replay_path is None:
        return _derive_saved_slow_signature(trial, manifest_path)
    replay = _load(replay_path, "P handoff replay manifest")
    if (replay.get("status") != "success" or replay.get("project") != "multi_reflection_tof"
            or replay.get("mode") != "prism_handoff_log_reanalysis"):
        raise ModelContractError("P handoff replay is not a published successful reanalysis")
    config_record = replay["run_config"]
    verify_record("run_config", config_record, base_dir=replay_path.parent)
    config = _load(record_path(config_record, base_dir=replay_path.parent), "replay config")
    source = _load(manifest_path, "source manifest")
    labels = [label for label, run_id in config["parameters"]["source_runs"].items()
              if run_id == source["run_id"]]
    if not labels:
        return _derive_saved_slow_signature(trial, manifest_path)
    if len(labels) != 1:
        raise ModelContractError("P replay must identify exactly one original trial")
    label = labels[0]
    for suffix, expected in (("manifest", trial["manifest_sha256"]),
                             ("materialization", records[_MATERIALIZATION]["sha256"])):
        record = replay["inputs"][f"{label}_{suffix}"]
        verify_record(f"{label}_{suffix}", record, base_dir=replay_path.parent)
        if str(record["sha256"]).lower() != str(expected).lower():
            raise ModelContractError("P replay differs from the original trial evidence")
    observations = [record for record in replay["outputs"]
                    if record_path(record, base_dir=replay_path.parent).name == f"{label}_observation.json"]
    if len(observations) != 1:
        raise ModelContractError("P replay must bind one selected observation")
    verify_record("replayed observation", observations[0], base_dir=replay_path.parent)
    observed = _load(record_path(observations[0], base_dir=replay_path.parent), "replayed observation")
    # Preserve all full-flight evidence; a later collision does not erase a completed stage.
    trial["replayed_stage_fields"] = []
    for name in ("center_particle_prism_handoff_validation", "center_particle_stripe_stage_validation"):
        if name in observed:
            trial["observation"][name] = observed[name]
            trial["replayed_stage_fields"].append(name)
    trial["prism_handoff_replay_manifest"] = str(replay_path.resolve())
    return _derive_saved_slow_signature(trial, manifest_path)


def read_prior_prism_decision(
    manifest_path: Path, contract: Mapping[str, Any], *, trial_loader=None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Read a sealed P decision and its registered real anchor without touching field payloads."""
    from msplatform.results.mr_prism_model import read_prism_model
    decision, anchor_path = read_prism_model(manifest_path, contract)
    return decision, (read_stage_observation(anchor_path) if trial_loader is None else trial_loader(anchor_path))


def _print_iteration_summary(result: Mapping[str, Any], observation: Mapping[str, Any]) -> None:
    iteration = result.get("iteration")
    static = observation.get("static_return_diagnostic")
    detector_pass = bool(
        isinstance(static, Mapping)
        and static.get("status") == "detector_hit"
        and static.get("event_contract_ok") is True
    )
    record = result.get("observation_record")
    if isinstance(record, Mapping):
        values = record["physical_acceptance_residuals"]
        limits = record["acceptance_tolerances"]
        metric_fields = (
            ("mirror_y_mm", RESIDUAL_NAMES[0], ACCEPTANCE_NAMES[0]),
            ("p2_angle_deg", RESIDUAL_NAMES[1], ACCEPTANCE_NAMES[1]),
            ("slow_turn_y_mm", RESIDUAL_NAMES[2], ACCEPTANCE_NAMES[2]),
            ("target_phase_y_mm", RESIDUAL_NAMES[3], ACCEPTANCE_NAMES[3]),
        )
        fields = []
        for label, value_name, limit_name in metric_fields:
            value = float(values[value_name])
            limit = float(limits[limit_name])
            fields.extend((
                f"{label}={value:.12g}", f"{label}_limit={limit:.12g}",
                f"{label}_result={'PASS' if abs(value) <= limit else 'FAIL'}",
            ))
        print(
            "MRTOF_WORKPOINT_TOLERANCE "
            f"iteration={iteration} topology={observation.get('return_topology')} "
            f"detector_result={'PASS' if detector_pass else 'FAIL'} " + " ".join(fields),
            flush=True,
        )
    else:
        print(
            "MRTOF_WORKPOINT_TOLERANCE "
            f"iteration={iteration} topology={observation.get('return_topology')} "
            f"detector_result={'PASS' if detector_pass else 'FAIL'} evidence=INVALID "
            f"reason={result.get('invalid_trial_reason', result.get('terminal_reason'))}",
            flush=True,
        )
    correction = result.get("applied_correction_v")
    proposed = result.get("proposed_voltages_v")
    if isinstance(correction, list) and isinstance(proposed, list):
        print(
            "MRTOF_WORKPOINT_STEP "
            f"iteration={iteration} group={result.get('coordinate_group')} "
            f"delta_v={','.join(f'{float(value):.12g}' for value in correction)} "
            f"proposed_v={','.join(f'{float(value):.12g}' for value in proposed)}",
            flush=True,
        )
    assessment = result.get("prediction_assessment")
    if isinstance(assessment, Mapping):
        fields = [f"{name}={value}" for name, value in assessment.items()]
        print(
            "MRTOF_WORKPOINT_MODEL "
            f"iteration={iteration} group={result.get('coordinate_group')} "
            f"condition={result.get('scaled_subsystem_condition_number')} "
            f"solver={result.get('model_solver')} {' '.join(fields)}",
            flush=True,
        )


def preclose_observations(argv: Sequence[str] | None = None) -> int:
    """Read sealed trial paths and write one prism/Stripe scientific decision JSON."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--child-manifest", type=Path)
    parser.add_argument("--control-stage", required=True, choices=("prism_preclosure", "stripe_preclosure"))
    parser.add_argument("--prism-handoff-replay-manifest", type=Path)
    parser.add_argument("--prior-prism-decision-manifest", type=Path)
    parser.add_argument("--p1-child-manifest", type=Path)
    parser.add_argument("--p2-child-manifest", type=Path)
    parser.add_argument("--s1-child-manifest", type=Path)
    parser.add_argument("--s2-child-manifest", type=Path)
    parser.add_argument("--contract", type=Path)
    parser.add_argument("--prism-controller-policy", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    if args.prior_prism_decision_manifest is not None and args.control_stage != "prism_preclosure":
        parser.error("--prior-prism-decision-manifest is only available for prism_preclosure")
    if args.child_manifest is None or args.contract is None:
        parser.error("preclosure requires --child-manifest and --contract")
    from contextlib import ExitStack
    from msplatform.io.manifest_records import file_record, guarded_input_records
    with ExitStack() as measured_source_guards:
        selected_control_records = None
        if args.control_stage == 'prism_preclosure' and args.p1_child_manifest is not None and args.p2_child_manifest is not None:
            selected_control_records = {
                'baseline_manifest': file_record(args.child_manifest.resolve(), 'required_evidence'),
                'p1_child_manifest': file_record(args.p1_child_manifest.resolve(), 'required_evidence'),
                'p2_child_manifest': file_record(args.p2_child_manifest.resolve(), 'required_evidence'),
            }
            measured_source_guards.enter_context(guarded_input_records([
                *selected_control_records.values(), file_record(args.contract.resolve(), 'required_evidence')]))
        loader = lambda path: read_stage_observation(path,args.prism_handoff_replay_manifest)
        baseline = loader(args.child_manifest)
        contract = _load(args.contract, "workpoint contract")
        policy = None
        if args.prism_controller_policy is not None:
            if args.control_stage != "prism_preclosure":
                parser.error("prism controller policy is only available for prism_preclosure")
            policy = resolve_prism_controller_policy(args.prism_controller_policy)
        numerics = resolve_numerics(contract, baseline)
        paths = ((args.p1_child_manifest, args.p2_child_manifest) if args.control_stage == "prism_preclosure"
                 else (args.s1_child_manifest, args.s2_child_manifest))
        samples = [None if path is None else loader(path)
                   for path in paths]
        joint_prisms = (None, None)
        if args.control_stage == "stripe_preclosure" and joint_ps_refinement_enabled(
                contract["downstream_fixed_grid_workpoint_profile"], baseline["materialization"]):
            joint_prisms = tuple(None if path is None else loader(path)
                                 for path in (args.p1_child_manifest, args.p2_child_manifest))
        if args.prior_prism_decision_manifest is not None:
            if args.control_stage != "prism_preclosure" or any(path is not None for path in paths):
                parser.error("--prior-prism-decision-manifest requires P stage without new P columns")
            result = decide_preclosure_stage(args.control_stage, baseline, *samples, contract, numerics,
                                            controller_policy=policy, joint_prism_trials=joint_prisms)
            if result["status"] == "needs_stencil":
                prior, prior_anchor = read_prior_prism_decision(args.prior_prism_decision_manifest, contract,trial_loader=loader)
                result = decide_transported_prism_preclosure(baseline, prior, prior_anchor, contract, numerics,
                                                            controller_policy=policy)
                result["measured_model_decision_manifest"] = str(args.prior_prism_decision_manifest.resolve())
        else:
            result = decide_preclosure_stage(args.control_stage, baseline, *samples, contract, numerics,
                                            controller_policy=policy, joint_prism_trials=joint_prisms)
        stage_field = ("center_particle_stripe_stage_validation" if args.control_stage == "stripe_preclosure"
                       else "center_particle_prism_handoff_validation")
        axes = (0, 1) if args.control_stage == "stripe_preclosure" else (2, 3)
        result["replayed_stage_axes"] = [axis for axis, sample in zip(axes, samples, strict=True)
                                         if sample is not None and stage_field in sample.get("replayed_stage_fields", [])]
        profile, loop = _profile(contract)
        observed = ((_stripe_stage_observation(baseline["observation"]) or {})
                    if args.control_stage == "stripe_preclosure" else
                    baseline["observation"].get("center_particle_prism_handoff_validation", {}))
        result.setdefault("stage_observation_available", observed.get("status") == "observed" and observed.get("particle_id") == 1)
        if result["stage_observation_available"]:
            if "observation_record" not in result:
                result["observation_record"] = (_stripe_stage_record(baseline, profile)
                                                if args.control_stage == "stripe_preclosure"
                                                else _prism_stage_record(baseline))
        result["resolved_numerics"] = numerics
        result["backtrack_multiplier"] = _factor(loop, "backtrack_multiplier", "damping_factor")
        result["anchor_manifest"] = str(args.child_manifest.resolve())
        if (selected_control_records is not None and result.get('status') == 'proposed'
                and result.get('model_representation') != 'transported_local_approximation'):
            result['measured_model_sources'] = selected_control_records
        if policy is not None:
            result["prism_controller_policy"] = policy
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        print(f"MRTOF_PRECLOSURE={args.control_stage}:{result['status']}")
        return 0


def select_recorded_workpoint(argv: Sequence[str] | None = None) -> int:
    """Select a qualified recorded workpoint and write its downstream handoff JSON."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    if args.history is None:
        parser.error("workpoint selection requires --history")
    history = _load(args.history, "iteration history").get("decisions")
    if not isinstance(history, list):
        raise ModelContractError("iteration history must contain a decisions list")
    result = select_best_physical_workpoint(history)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"MRTOF_BEST_PHYSICAL_WORKPOINT={result['status']}")
    return 0


def bind_operating_cache(argv: Sequence[str] | None = None) -> int:
    """Verify identity/protection paths and write the exact admitted cache binding JSON."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache-identity", required=True, type=Path)
    parser.add_argument("--cache-protection-renewal", type=Path)
    parser.add_argument("--expected-lease-id")
    parser.add_argument("--expected-lease-owner")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    if args.cache_protection_renewal is None:
        parser.error("--cache-protection-renewal is required with --cache-identity")
    result = resolve_operating_cache_binding(
        _load(args.cache_identity, "operating PA cache identity"),
        _load(args.cache_protection_renewal, "operating-cache protection renewal"),
        expected_lease_id=args.expected_lease_id,
        expected_lease_owner=args.expected_lease_owner,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"MRTOF_OPERATING_CACHE={result['cache_key']}")
    return 0


def refresh_stripe_response(argv: Sequence[str] | None = None) -> int:
    """Read measured Stripe stencil paths and write its history-validated response JSON."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prior", type=Path)
    parser.add_argument("--contract", type=Path)
    parser.add_argument("--refresh-anchor-observation", type=Path)
    parser.add_argument("--refresh-anchor-materialization", type=Path)
    parser.add_argument("--refresh-s1-observation", type=Path)
    parser.add_argument("--refresh-s1-materialization", type=Path)
    parser.add_argument("--refresh-s2-observation", type=Path)
    parser.add_argument("--refresh-s2-materialization", type=Path)
    parser.add_argument("--refresh-history", type=Path)
    parser.add_argument("--refresh-history-window", type=int, default=2)
    parser.add_argument("--refresh-trusted-radius-linf-v", type=float)
    parser.add_argument("--refresh-supported-directions", nargs=2, type=int)
    parser.add_argument("--refresh-position-tolerance-mm", type=float)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    refresh_paths = (
        args.refresh_anchor_observation, args.refresh_anchor_materialization,
        args.refresh_s1_observation, args.refresh_s1_materialization,
        args.refresh_s2_observation, args.refresh_s2_materialization,
    )
    if (any(path is None for path in refresh_paths) or args.contract is None or args.prior is None
            or args.refresh_history is None):
        parser.error("S refresh requires --prior, --contract, --refresh-history, and all six refresh observation/materialization paths")
    profile, _ = _profile(_load(args.contract, "workpoint contract"))
    records = []
    for observation_path, materialization_path, label in (
        (args.refresh_anchor_observation, args.refresh_anchor_materialization, "anchor"),
        (args.refresh_s1_observation, args.refresh_s1_materialization, "S1"),
        (args.refresh_s2_observation, args.refresh_s2_materialization, "S2"),
    ):
        record, _, _ = _observation_record(_load(observation_path, f"S refresh {label} observation"),
                                            _load(materialization_path, f"S refresh {label} materialization"), profile)
        records.append(record)
    prior = _load(args.prior, "prior workpoint")
    base = np.asarray(prior["physical_jacobian_rows"], dtype=float)
    if base.shape != (4, 4) or not np.all(np.isfinite(base)):
        raise ModelContractError("S refresh prior Jacobian is invalid")
    columns = refresh_s_local_jacobian(*records)
    history = _load(args.refresh_history, "S refresh history").get("decisions")
    if not isinstance(history, list):
        raise ModelContractError("S refresh history decisions are invalid")
    validation = validate_s_local_jacobian_against_history(
        records[0], columns, history,
        maximum_comparisons=args.refresh_history_window,
        trusted_radius_linf_v=args.refresh_trusted_radius_linf_v,
        supported_directions=args.refresh_supported_directions,
        position_tolerance_mm=args.refresh_position_tolerance_mm,
    )
    refreshed = merge_s_local_jacobian(base, columns)
    result = {"schema_version": 1, "role": "mrtof_s_local_jacobian_refresh",
              "anchor_record": records[0], "local_s_physical_jacobian_columns": columns.tolist(),
              "local_physical_jacobian_rows": refreshed.tolist(), "history_validation": validation}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"MRTOF_S_LOCAL_JACOBIAN_REFRESH={'PASS' if validation['passed'] else 'REJECTED'}")
    return 0


def decide_recorded_flight(argv: Sequence[str] | None = None) -> int:
    """Admit one manifest-bound flight and write its bounded scientific decision JSON."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prior", type=Path)
    parser.add_argument("--observation", type=Path)
    parser.add_argument("--child-manifest", type=Path)
    parser.add_argument("--materialization", type=Path)
    parser.add_argument("--contract", type=Path)
    parser.add_argument("--history", type=Path)
    parser.add_argument("--iteration", type=int)
    parser.add_argument("--recovery-resume", action="store_true",
                        help="derive the first bounded S candidate from a saved accepted anchor; no flight is implied")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    required = {
        "--prior": args.prior,
        "--child-manifest": args.child_manifest,
        "--observation": args.observation,
        "--materialization": args.materialization,
        "--contract": args.contract,
        "--history": args.history,
        "--iteration": args.iteration,
    }
    missing = [name for name, value in required.items() if value is None]
    if missing:
        parser.error(f"decision mode requires {', '.join(missing)}")
    history = _load(args.history, "iteration history").get("decisions")
    if not isinstance(history, list):
        raise ModelContractError("iteration history must contain a decisions list")
    prior = _load(args.prior, "prior workpoint")
    child = assert_trial_matches_jacobian(prior, args.child_manifest)
    records = child["consumer_projection"]["records"]
    for name, path in ((_OBSERVATION, args.observation), (_MATERIALIZATION, args.materialization)):
        if file_sha256(path).lower() != str(records[name]["sha256"]).lower():
            raise ModelContractError(f"decision input differs from child manifest: {name}")
    observation = _load(args.observation, "real-flight observation")
    result = decide_iteration(
        prior,
        observation,
        _load(args.materialization, "real-flight materialization"),
        _load(args.contract, "project contract"),
        history,
        args.iteration,
        recovery_resume=args.recovery_resume,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"MRTOF_DOWNSTREAM_ITERATION={result['state']}:{result['terminal_reason']}")
    _print_iteration_summary(result, observation)
    return 0
