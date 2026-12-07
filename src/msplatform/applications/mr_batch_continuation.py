"""Plan owned whole-batch MR continuation from already protected recorded evidence."""
from __future__ import annotations

import argparse
import copy
from contextlib import ExitStack
import json
from pathlib import Path

from msplatform.io.mr_batch_trajectory import declared_trajectory, read_trajectory
from typing import Any, Mapping

from msplatform.io.file_identity import file_sha256, guarded_file_identity
from msplatform.contracts.machine_contracts import ContractError
from msplatform.io.manifest_records import file_record, record_path, verify_record
from msplatform.results.mr_batch_continuation import (
    REQUIRED_INPUT_ROLES, read_continuation_object, bound_parent_input,
    bound_scientific_output, continuation_protection_projection, owner_exit_complete,
)
from msplatform.adapters.simion.mr_observations import complete_native_batch
from msplatform.io.mr_batch_events import FORMAT as BATCH_FORMAT, ID_SPACE
from msplatform.execution.recovery import WholeUnitReplayUnit, build_whole_unit_replay_plan


def guard_current_continuation(stack: ExitStack, store, predecessor: Path) -> set[str]:
    """Hold every terminal OA–MR run and its replay inputs in the selected Store."""
    from msplatform.execution.native_source_guard import (
        guard_ready_store_evidence, guard_stopped_store_evidence, registered_store_stage,
    )

    held = {}
    ready_assets = set()

    def owner_manifest(path: Path) -> dict[str, Any]:
        if path not in held:
            record = file_record(path, "required_evidence")
            _, asset_id, row = registered_store_stage(store, record)
            if row[1] not in {"ready", "failed"}:
                raise ContractError("continuation source must be a stopped Store stage")
            guard = guard_ready_store_evidence if row[1] == "ready" else guard_stopped_store_evidence
            manifest, _ = stack.enter_context(guard(store, record))
            held[path] = manifest
            if row[1] == "ready":
                ready_assets.add(asset_id)
        return held[path]

    before = continuation_protection_projection(predecessor, store_root=store.root, owner_manifest=owner_manifest)
    for path in before["files"]:
        stack.enter_context(guarded_file_identity(Path(path)))
    after = continuation_protection_projection(predecessor, store_root=store.root, owner_manifest=owner_manifest)
    if before != after:
        raise ContractError("Continuation protection projection changed during Store admission")
    return ready_assets


def _configured_path(config: Mapping[str, Any], role: str) -> Path:
    value = (config.get("inputs") or {}).get(role)
    if not isinstance(value, str) or not value:
        raise ContractError(f"MR-TOF continuation input is missing: {role}")
    path = Path(value).resolve()
    if not path.is_file():
        raise ContractError(f"MR-TOF continuation input is missing: {role}")
    return path


def _trial_execution_identity(trial: dict[str, Any], config: Mapping[str, Any],
                              hashes: Mapping[str, str]) -> dict[str, Any]:
    """Separate only named, independently bound run-local transport locators."""
    if (trial.get("schema_version") != 1 or trial.get("role") != "mrtof_finite_3d_two_prism_voltage_trial"
            or trial.get("status") != "materialized"):
        raise ContractError("MR-TOF scientific trial identity is invalid")
    for key in ("source_particle_count", "source_expected_particle_ids", "source_time_of_birth_us",
                "source_clock_basis", "source_cohort", "resolved_iob_pose", "trajectory_profile", "inputs"):
        if key not in trial:
            raise ContractError(f"MR-TOF scientific trial identity is missing: {key}")
    identity = copy.deepcopy(trial)
    science = identity.get("scientific_event_output")
    if science is not None:
        if not isinstance(science,dict): raise ContractError("scientific output locator is invalid")
        point_parent=_configured_path(config,"operating_point_lua").parent
        for key in ("events_path","trajectory_path","csv_writer_path"):
            if science.get(key) is not None and Path(science[key]).resolve().parent!=point_parent:
                raise ContractError("scientific output locator escaped the private materialization root")
        locator=identity.pop("scientific_event_locator")
        if Path(locator["path"]).resolve()!=_configured_path(config,"scientific_event_locator"):
            raise ContractError("scientific output locator provenance differs")
        verify_record("scientific output locator",locator)
        identity["scientific_event_output"]={key:value for key,value in science.items() if key not in {"events_path","trajectory_path","csv_writer_path"}}
    priority = identity.get("native_corridor_priority_contract")
    if not isinstance(priority, dict):
        raise ContractError("MR-TOF priority contract record is missing")
    records = [("native_corridor_priority_contract", priority)]
    if science is not None: records.append(("scientific_csv_writer",identity["scientific_csv_writer"]))
    binding = identity.get("field_binding")
    if isinstance(binding, dict):
        role = "static_field_binding"
        if Path(binding.get("path", "")).resolve() != _configured_path(config, role):
            raise ContractError("MR-TOF static field transport binding differs")
        binding.pop("path")
    else:
        cache = identity["inputs"].get("native_corridor_cache_manifest")
        if not isinstance(cache, dict):
            raise ContractError("MR-TOF native cache contract record is missing")
        records.append(("native_corridor_bank_cache_manifest", cache))
    for role, record in records:
        path = _configured_path(config, role)
        if (Path(record.get("path", "")).resolve() != path
                or record.get("bytes") != path.stat().st_size
                or str(record.get("sha256", "")).upper() != hashes[role]):
            raise ContractError(f"MR-TOF transport binding differs: {role}")
        record.pop("path")
    return identity


def _recover_initial_observation_plan(*, parent: Path, manifest: Mapping[str, Any],
                                  provisional: dict[str, Any], dispatch_record: dict[str, str],
                                  output_dir: Path) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Replan a stopped first interval only from sealed owner and measurement facts."""
    from msplatform.execution.partitioning import batch_plan_from_dispatch
    from msplatform.execution.simion_dispatch import (
        plan_recovered_initial_observation,
        read_historical_dispatch_plan,
    )

    if manifest.get("status") not in {"failed", "interrupted"}:
        raise ContractError("initial-observation recovery requires a terminal failed or interrupted predecessor")
    batches = provisional.get("batches")
    if not isinstance(batches, list) or len(batches) != 1 or batches[0].get("index") != 1:
        raise ContractError("initial-observation recovery requires exactly one original batch interval")
    first = batches[0]
    def sealed_output(path: Path) -> dict[str, Any]:
        records = [record for record in manifest.get("outputs", []) if isinstance(record, dict)
                   and record_path(record, base_dir=parent) == path.resolve()]
        if len(records) != 1:
            raise ContractError(f"initial-observation recovery output is not uniquely bound: {path.name}")
        verify_record("initial-observation recovery output", records[0], base_dir=parent)
        return records[0]
    exit_path = parent / "results/batches/batch_001/owner_exit.json"
    usage_path = parent / "logs/simion_batch_resource_usage.json"
    exit_record = sealed_output(exit_path)
    if not owner_exit_complete(exit_path, 1):
        raise ContractError("initial-observation recovery first batch did not exit successfully")
    usage_record = sealed_output(usage_path) if usage_path.exists() else None
    dispatch = read_continuation_object(Path(dispatch_record["path"]), "initial-observation provisional dispatch")
    historical = dispatch.get("schema_version") == 2
    if historical:
        try:
            dispatch = read_historical_dispatch_plan(dispatch)
        except ValueError as exc:
            raise ContractError("historical initial-observation dispatch is invalid") from exc
    elif dispatch.get("schema_version") != 3:
        raise ContractError("initial-observation recovery dispatch schema is unknown")
    expected_coverage = "initial_formal_batch_only" if historical else "initial_observation_only"
    if provisional.get("coverage") != expected_coverage:
        raise ContractError("initial-observation recovery batch coverage differs")
    usage = (read_continuation_object(usage_path, "initial-observation resource usage")
             if usage_record is not None else {})
    observation_key = "first_formal_observation" if historical else "initial_observation"
    expected_usage_version = 2 if historical else 3
    if usage_record is not None and usage.get("schema_version") != expected_usage_version:
        raise ContractError("initial-observation recovery resource schema differs")
    observation = usage.get(observation_key)
    if observation is not None and not isinstance(observation, dict):
        raise ContractError("initial-observation recovery resource observation is invalid")
    if observation is not None and any(observation.get(key) is None for key in (
            "peak_managed_memory_bytes", "process_cpu_percent", "background_cpu_percent")):
        # Older receipts may contain only working-set telemetry. Do not
        # substitute it for the managed-memory observation.
        observation = None
    dispatch_batches = dispatch.get("waves", [{}])[0].get("batches")
    if not isinstance(dispatch_batches, list) or not dispatch_batches or dispatch_batches[0] != first:
        raise ContractError("initial-observation provisional dispatch and batch plan differ")
    completion = {"natural_exit": True, "exit_code": 0, "count": first.get("count"),
                  "source_row_range": [first.get("particle_id_min"), first.get("particle_id_max")],
                  "resource_observation": ({"peak_bytes": observation.get("peak_managed_memory_bytes"),
                      "process_cpu_percent": observation.get("process_cpu_percent"),
                      "background_cpu_percent": observation.get("background_cpu_percent")} if observation is not None else None)}
    try:
        kind = dispatch.get("estimation", {}).get("kind")
        if kind == "observed_batch":
            # Replanning may have committed its full dispatch before the batch
            # plan writer failed.  Reuse only that bound complete dispatch;
            # its first interval must be the original provisional interval.
            estimation = dispatch["estimation"]
            if (dispatch["waves"][0].get("coverage") != "complete_population"
                    or type(estimation.get("observed_peak_bytes")) is not int
                    or estimation["observed_peak_bytes"] < 1
                    or dispatch["waves"][0].get("batch_count") != len(dispatch_batches)):
                raise ContractError("completed observed dispatch is invalid")
            recovered = dispatch
        else:
            if dispatch_batches != batches:
                raise ContractError("initial-observation provisional dispatch and batch plan differ")
            recovered = plan_recovered_initial_observation(dispatch, completion)
        full_plan = batch_plan_from_dispatch(recovered)
    except (ValueError, KeyError, TypeError) as exc:
        raise ContractError("initial-observation resource observation cannot safely replan") from exc
    output_dir.mkdir(parents=True, exist_ok=True)
    plan_path, dispatch_path = output_dir / "recovered_batch_plan.json", output_dir / "recovered_dispatch_plan.json"
    plan_path.write_text(json.dumps(full_plan, indent=2) + "\n", encoding="utf-8")
    dispatch_path.write_text(json.dumps(recovered, indent=2) + "\n", encoding="utf-8")
    provenance = {"predecessor_dispatch": dispatch_record, "exit": exit_record, "resource_usage": usage_record}
    return full_plan, file_record(plan_path), {"dispatch": file_record(dispatch_path), "provenance": provenance}


def build_continuation_plan(
    *, predecessor_run_dir: Path, current_run_config: Path, output_dir: Path,
) -> dict[str, Any]:
    """Reuse independent whole OA batches after comparing frozen science inputs.

    The predecessor trial keeps its original manifest seal; the new run's
    materialization can have its own transport paths. No PA is required here.
    """
    predecessor_run_dir, output_dir = predecessor_run_dir.resolve(), output_dir.resolve()
    if output_dir == predecessor_run_dir or predecessor_run_dir in output_dir.parents:
        raise ContractError("MR-TOF replay output lies inside its predecessor")
    if (output_dir / "simion_whole_unit_replay_plan.json").exists():
        raise ContractError("MR-TOF replay output already exists")
    current_run_config = current_run_config.resolve()
    if output_dir == current_run_config.parent:
        raise ContractError("MR-TOF replay output is a current input root")
    if output_dir.exists() and any(output_dir.iterdir()):
        raise ContractError("MR-TOF replay output is not an empty owned staging directory")
    parent = read_continuation_object(predecessor_run_dir / "run_config.json", "MR-TOF predecessor configuration")
    manifest = read_continuation_object(predecessor_run_dir / "run_manifest.json", "MR-TOF predecessor manifest")
    parent_inputs = parent.get("inputs") or {}
    current = read_continuation_object(current_run_config, "current MR-TOF run configuration")
    input_roots = {Path(value).resolve().parent for value in (current.get("inputs") or {}).values()
                   if isinstance(value, str) and value}
    if output_dir in input_roots:
        raise ContractError("MR-TOF replay output is a current input root")
    trial_path = _configured_path(current, "trial_materialization")
    trial = read_continuation_object(trial_path, "current MR-TOF trial materialization")
    parent_record = bound_parent_input(parent_inputs=parent_inputs, manifest=manifest, role="trial_materialization")
    previous_trial = read_continuation_object(Path(parent_record["path"]), "MR-TOF predecessor trial")
    count = trial.get("source_particle_count")
    if type(count) is not int or count < 2 or len(trial.get("source_expected_particle_ids", [])) != count:
        raise ContractError("MR-TOF batch continuation requires the complete N>1 cohort")
    for config in (parent, current):
        parameters = config.get("parameters") or {}
        if (parameters.get("execution_mode") != "mrtof_native_corridor_bunch"
                or parameters.get("particle_count") != count or parameters.get("launched_particle_count") != count):
            raise ContractError("MR-TOF continuation execution mode or cohort differs")
    roles = REQUIRED_INPUT_ROLES
    if (trial.get("field_binding") or {}).get("mode") in {"comsol_static_scalar_v", "native_static_pa"}:
        roles = roles[:-2] + ("static_field_binding", "scalar_field_adapter")
    if "scientific_csv_writer" in current.get("inputs",{}) or "scientific_csv_writer" in parent_inputs:
        roles=(*roles,"scientific_csv_writer")
    hashes = {}
    for role in roles:
        record = bound_parent_input(parent_inputs=parent_inputs, manifest=manifest, role=role)
        current_path = _configured_path(current, role)
        if file_sha256(current_path).upper() != record["sha256"]:
            raise ContractError(f"MR-TOF frozen cohort identity differs: {role}")
        hashes[role] = record["sha256"]
    if (_trial_execution_identity(previous_trial, parent, hashes)
            != _trial_execution_identity(trial, current, hashes)):
        raise ContractError("MR-TOF frozen scientific identity differs")
    plan_record = bound_parent_input(parent_inputs=parent_inputs, manifest=manifest, role="simion_execution_batch_plan")
    plan = read_continuation_object(Path(plan_record["path"]), "MR-TOF predecessor final batch plan")
    recovered_observation = None
    if plan.get("coverage") in {"initial_observation_only", "initial_formal_batch_only"}:
        old_dispatch = bound_parent_input(parent_inputs=parent_inputs, manifest=manifest,
                                           role="simion_repository_dispatch_plan")
        plan, plan_record, recovered_observation = _recover_initial_observation_plan(
            parent=predecessor_run_dir, manifest=manifest, provisional=plan,
            dispatch_record=old_dispatch, output_dir=output_dir)
    batches = plan.get("batches")
    if plan.get("role") != "simion_single_wave_particle_batch_plan" or not isinstance(batches, list) or not batches:
        raise ContractError("MR-TOF predecessor batch plan differs")
    selection = trial.get("source_selection")
    if selection is not None and (not isinstance(selection, dict) or type(selection.get("particle_id_min")) is not int or selection["particle_id_min"] < 1):
        raise ContractError("MR-TOF source selection identity differs")
    selection_offset = 0 if selection is None else selection["particle_id_min"] - 1
    units, normalized, expected_first = [], [], 1
    for index, batch in enumerate(batches, start=1):
        if not isinstance(batch, dict):
            raise ContractError("MR-TOF predecessor batch entry is invalid")
        first, last, size = (batch.get(key) for key in ("particle_id_min", "particle_id_max", "count"))
        if (batch.get("index") != index or any(type(value) is not int for value in (first, last, size))
                or first != expected_first or size < 1 or last-first+1 != size):
            raise ContractError("MR-TOF predecessor batch interval differs")
        expected_first = last+1
        log = predecessor_run_dir / "logs" / f"native_two_prism_flight__batch{index:02d}.log"
        owner_exit = predecessor_run_dir / "results" / "batches" / f"batch_{index:03d}" / "owner_exit.json"
        role = f"reused_batch_{index:03d}_log"
        if role in parent_inputs:
            record = manifest.get("inputs", {}).get(role)
            inherited = Path(parent_inputs[role]).resolve()
            if not isinstance(record, dict) or Path(record.get("path", "")).resolve() != inherited:
                raise ContractError("MR-TOF inherited batch log is not manifest-bound")
            if log.is_file() and log.stat().st_size:
                raise ContractError("MR-TOF batch has both reused and newly written evidence")
            log = inherited
            exit_role = f"reused_batch_{index:03d}_owner_exit"
            if exit_role in parent_inputs:
                owner_exit = Path(bound_parent_input(parent_inputs=parent_inputs, manifest=manifest, role=exit_role)["path"])
        exit_complete = owner_exit_complete(owner_exit,index)
        science = read_continuation_object(owner_exit,"SIMION batch owner exit").get("scientific_event_output") if exit_complete else None
        if science is not None and not isinstance(science, dict):
            science = None
        if science is not None:
            record = science.get("events_record")
            if (science.get("format") != BATCH_FORMAT or science.get("id_space") != ID_SPACE
                    or not isinstance(record, dict) or record.get("offset") != first - 1 + selection_offset
                    or record.get("count") != size):
                science = None
            else:
                science=bound_scientific_output(science,manifest,predecessor_run_dir)
        extra=tuple(Path(science[key]) for key in ("events_path","trajectory_path") if science and science.get(key))
        trajectory_expected = bool(trial.get("trajectory_recording"))
        trajectory_complete = True
        if trajectory_expected:
            try:
                trajectory_complete = science is not None and {
                    row["ion"] for row in read_trajectory(declared_trajectory(science))
                } == set(range(first + selection_offset, last + 1 + selection_offset))
            except (OSError, ValueError, TypeError, KeyError, AssertionError):
                trajectory_complete = False
        elif science is not None and science.get("trajectory_path"):
            trajectory_complete = False
        complete = exit_complete and science is not None and trajectory_complete and complete_native_batch(log, size, science)
        units.append(WholeUnitReplayUnit(key=f"batch-{index:03d}", terminal_outputs=(log, owner_exit,*extra), is_complete=complete))
        normalized.append(dict(index=index, particle_id_min=first, particle_id_max=last, count=size, offset=first-1, scientific_event_output=science))
    if expected_first != count+1:
        raise ContractError("MR-TOF predecessor batches do not cover the frozen cohort")
    result = build_whole_unit_replay_plan(predecessor_run_dir=predecessor_run_dir, output_dir=output_dir, units=units)
    result.update(batch_plan=plan_record, frozen_inputs=hashes,
        frozen_trial_authority=parent_record,
        current_materialization=dict(path=str(trial_path), sha256=file_sha256(trial_path).upper()),
        batches=[dict(batch, action=unit["action"], terminal_outputs=unit["terminal_outputs"])
                 for batch, unit in zip(normalized, result["units"], strict=True)])
    if recovered_observation is not None:
        result["recovered_observation_dispatch"] = recovered_observation["dispatch"]
        result["recovered_observation_provenance"] = recovered_observation["provenance"]
    result["completed_particle_count"] = sum(batch["count"] for batch in result["batches"] if batch["action"] == "reuse")
    result["replay_particle_count"] = count-result["completed_particle_count"]
    (output_dir / "simion_whole_unit_replay_plan.json").write_text(json.dumps(result, indent=2)+"\n",
                                                                encoding="utf-8", newline="\n")
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--predecessor-run-dir", required=True, type=Path)
    parser.add_argument("--current-run-config", required=True, type=Path)
    args = parser.parse_args(argv)
    from msplatform.storage import ArtifactStore

    config_path = args.current_run_config.resolve(strict=True)
    config = read_continuation_object(config_path, "current MR-TOF run configuration")
    store_root = Path(config.get("paths", {}).get("artifact_root", ""))
    if not store_root.is_absolute() or not (store_root / ".msplatform-store").is_file():
        raise ContractError("current MR-TOF continuation requires its existing ArtifactStore")
    store = ArtifactStore(store_root)
    run_id = config.get("run_id")
    if (not isinstance(run_id, str) or not run_id
            or (config.get("project"), config.get("mode")) != ("instrument_assembly", "oa_mr")):
        raise ContractError("current MR-TOF continuation has no OA–MR owner")
    stage = store.native_run_status(run_id)
    if (stage is None or stage["state"] != "publishing"
            or config_path != stage["path"] / "runs" / run_id / "run_config.json"):
        raise ContractError("current MR-TOF continuation requires its registered writing stage")
    output_dir = config_path.parent / "inputs/mrtof_batch_continuation"
    if output_dir.resolve() != output_dir:
        raise ContractError("MR-TOF replay output escapes its writing stage")
    with ExitStack() as held:
        guard_current_continuation(held, store, args.predecessor_run_dir)
        result = build_continuation_plan(predecessor_run_dir=args.predecessor_run_dir,
            current_run_config=config_path, output_dir=output_dir)
    completed = result["completed_particle_count"] if "completed_particle_count" in result else result["reusable_unit_count"]
    replay = result["replay_particle_count"] if "replay_particle_count" in result else result["replay_unit_count"]
    print(f"MRTOF_BATCH_CONTINUATION=PASS COMPLETED={completed} REPLAY={replay}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
