"""Deterministically reconstruct an interrupted downstream iteration checkpoint."""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np
from msplatform.results.mr_workpoint_checkpoint import (
    load_checkpoint_object as _load, checkpoint_sha256 as _sha,
    manifest_output as _manifest_output, require_successful_child as _child_manifest_ok,
    read_lineage_entries,
)

from msplatform.components.multi_reflection_tof.workpoint_decisions import decide_iteration
from msplatform.applications.mr_workpoint_observation import assert_trial_matches_jacobian, resolve_operating_cache_binding
from msplatform.contracts.machine_contracts import ModelContractError

PROJECT = "multi_reflection_tof"
PARENT_MODE = "downstream_fixed_grid_workpoint_iteration"


def read_native_runtime_checkpoint(checkpoint_path: Path, *, parent_manifest: Path | None = None,
                                   bootstrap_path: Path | None = None) -> dict[str, str]:
    """Read the consumed prepared receipt, without claiming Store registration.

    The caller retains its source guards and the native loader's bank/member
    checks. A historical checkpoint manifest is not a ready Store stage: this
    reader does not promote it or authorize a new writer.
    """
    from msplatform.io.strict_json import load_json_object
    from msplatform.execution.manifest_verification import verify_run_manifest
    from msplatform.adapters.simion.native_completion import retention_api

    checkpoint_path = Path(checkpoint_path).resolve(strict=True)
    receipt = load_json_object(checkpoint_path)
    if (receipt.get('role') != 'mrtof_native_runtime_checkpoint'
            or receipt.get('status') != 'prepared'
            or not isinstance(receipt.get('directory'), str) or not receipt['directory']):
        raise ValueError('Native runtime reuse requires a prepared checkpoint receipt.')
    directory = Path(receipt['directory']).resolve(strict=True)
    owner = directory.parent.parent
    if checkpoint_path != (owner / 'results/native_corridor_runtime_checkpoint.json').resolve(strict=True):
        raise ValueError('Native checkpoint receipt escapes its asset owner.')
    owner_manifest = owner / 'run_manifest.json'
    status = load_json_object(owner_manifest).get('status')
    if status not in ('checkpoint', 'success'):
        raise ValueError('Native runtime owner did not reach a reusable checkpoint or success state.')
    selected = owner_manifest if parent_manifest is None else Path(parent_manifest).resolve(strict=True)
    outputs = [checkpoint_path]
    if bootstrap_path is not None:
        outputs.append(Path(bootstrap_path).resolve(strict=True))
    verify_run_manifest(selected, require_status=status if parent_manifest is None else 'checkpoint',
        require_project=PROJECT, require_mode=PARENT_MODE,
        consumer_projection_id=('mrtof_native_runtime_reuse_v1' if parent_manifest is None
                                else 'mrtof_native_execution_resume_v1'),
        consumed_outputs=outputs, retention_api=retention_api)
    return {'owner_run': str(owner), 'checkpoint_path': str(checkpoint_path)}


def validate_staged_checkpoint(request: Mapping[str, Any]) -> None:
    """Admit saved scientific state without replay, dispatch or budget reset.

    The calling managed stage supplies Store ownership and stopped-writer proof.
    This boundary checks the exact sealed lineage and pending scientific request;
    it never discovers another run or changes the historical checkpoint.
    """
    from msplatform.components.multi_reflection_tof.workpoint_controller_state import restored_stage_columns

    def require(condition: bool, message: str) -> None:
        if not condition:
            raise ModelContractError(message)

    def bound(record: Mapping[str, Any], message: str) -> Path:
        path = Path(record['path'])
        require(path.is_file() and path.stat().st_size == record['bytes']
                and _sha(path).lower() == str(record['sha256']).lower(), message)
        return path

    def path_key(path: str) -> str:
        # Match Windows path identity rather than JSON spelling/casing.
        import os
        return os.path.normcase(str(Path(path).resolve()))

    bootstrap, source = request['bootstrap'], request['source_lineage']
    state = request['prior_state']
    seed = str(request['seed_manifest'])
    require(_sha(Path(seed)).lower() == str(source['root_workpoint_manifest']['sha256']).lower(),
            'Stage replay seed manifest differs.')
    require('stage_history' in bootstrap and 'stage_lineage' in bootstrap and isinstance(state, Mapping),
            'Saved stage checkpoint is incomplete.')
    history, lineage = bootstrap['stage_history'], bootstrap['stage_lineage']
    profile = _load(Path(request['contract_path']), 'workpoint contract')['downstream_fixed_grid_workpoint_profile']
    # Reuse the controller's original profile projection, including its saved-input semantics.
    plain = dict(profile)
    plain.pop('single_stripe_refinement_mode', None)
    active = restored_stage_columns('stripe_preclosure', plain)
    require(history.get('schema_version') == 1 and history.get('role') == 'mrtof_downstream_workpoint_iteration_history'
            and lineage.get('schema_version') == 1 and lineage.get('role') == 'mrtof_downstream_workpoint_iteration_lineage'
            and state.get('stage') in ('prism_preclosure', 'stripe_preclosure'),
            'Saved stage checkpoint identity differs.')
    abandoned_flight = 0
    abandoned = state.get('target_reanchor', {}).get('abandoned_pending')
    if abandoned is not None:
        checkpoint = _load(bound(abandoned['source_checkpoint'], 'Abandoned pending evidence changed.'), 'source checkpoint')
        stop = _load(bound(abandoned['stopped_parent_summary'], 'Abandoned pending evidence changed.'), 'stopped summary')
        require(bool(stop.get('stopped_parent_verified_absent')) and bool(stop.get('stopped_children_verified_absent'))
                and stop.get('pending_trial_executed') is False
                and int(abandoned['flight_count']) == int(checkpoint['stage_state']['flight_count'])
                and abandoned['pending_trial'] == checkpoint['stage_state']['pending_trial']
                and not Path(abandoned['pending_trial']['child_manifest']).parent.exists(),
                'Abandoned pending debit lacks stopped unflown evidence.')
        abandoned_flight = int(abandoned['flight_count'])
        require(abandoned_flight > 0, 'Abandoned flight debit is invalid.')
    known: dict[str, Any] = {path_key(seed): None}
    run_ids: set[str] = set()
    iteration = 0
    policies: dict[str, str] = {}
    for entry in source['children']:
        if 'prism_controller_policy' in entry:
            policy = entry['prism_controller_policy']
            require(bool(policy.get('path')) and bool(policy.get('sha256')), 'Stage replay controller policy differs.')
            path = policy['path']
            if path not in policies:
                policies[path] = _sha(Path(path)).lower()
            require(policies[path] == policy['sha256'].lower(), 'Stage replay controller policy differs.')
        iteration += 1
        if iteration == abandoned_flight:
            iteration += 1
        child = str(entry['child_manifest'])
        child_key = path_key(child)
        require(int(entry['iteration']) == iteration and path_key(entry['parent_manifest']) in known
                and child_key not in known and str(entry['run_id']).casefold() not in run_ids
                and _sha(Path(child)).lower() == entry['child_manifest_sha256'].lower(),
                'Stage replay child sequence or manifest binding differs.')
        document = _load(Path(child), 'stage child manifest')
        require(document.get('status') == 'success' and document.get('run_id') == entry['run_id'],
                'Stage replay child identity differs.')
        known[child_key] = entry
        run_ids.add(str(entry['run_id']).casefold())
    anchor = path_key(state['anchor_manifest'])
    require(anchor in known, 'Saved stage anchor is not in its lineage.')
    axes = restored_stage_columns(state['stage'], profile) if state['columns'] else []
    for axis, column in state['columns'].items():
        column_key = path_key(column)
        require(str(axis) in [str(item) for item in axes] and column_key in known and known[column_key] is not None
                and path_key(known[column_key]['parent_manifest']) == anchor,
                'Saved stage column differs from its anchor lineage.')
    if 'prism_model_manifest' in state:
        _manifest_output(Path(state['prism_model_manifest']), 'prism_preclosure_decision.json')
    pending = state.get('pending_trial')
    if iteration + 1 == abandoned_flight:
        iteration += 1
    require(int(state['flight_count']) == iteration + int(pending is not None)
            and 0 <= int(state['candidate_count']) <= int(state['flight_count']),
            'Saved stage budget differs from its lineage.')
    if pending is None:
        return
    voltages = pending['voltages_v']
    require(len(active) != 1 or (len(voltages) == 4 and float(voltages[1]) == 0.0),
            'Inactive S2 must remain at the authored zero-volt seed.')
    require(path_key(pending['anchor_manifest']) == anchor and pending['stage'] == state['stage']
            and path_key(pending['child_manifest']) not in known and str(pending['child_run_id']).casefold() not in run_ids,
            'Saved pending stage identity differs or already occurs in lineage.')
    require(len(voltages) == 4 and all(np.isfinite(float(value)) for value in voltages),
            'Saved pending stage voltages differ.')
    decision = pending['decision']
    expected = list(map(float, decision['voltages_v']))
    if decision.get('status') == 'proposed':
        expected = [expected[i] + float(state['step_factor']) * (float(decision['next_voltages_v'][i]) - expected[i]) for i in range(4)]
    elif decision.get('status') == 'needs_stencil':
        axis = int(pending['selected']['axis'])
        require(axis in decision['required_axes'], 'Saved pending stencil axis differs.')
        expected[axis] += float(pending['selected']['signed_step_v'])
    else:
        require(decision.get('next_action') == 'complete_N1', 'Saved pending stage decision differs.')
    require(len(expected) == 4 and expected == list(map(float, voltages)), 'Saved pending stage voltages differ.')
    if Path(pending['child_manifest']).is_file():
        document = _load(Path(pending['child_manifest']), 'pending stage child')
        require(document.get('run_id') == pending['child_run_id'], 'Published pending stage child identity differs.')


def validate_staged_checkpoint_stdin() -> None:
    """Internal PowerShell transport; validate only and emit no scientific state."""
    import sys
    from msplatform.io.strict_json import parse_json_object
    validate_staged_checkpoint(parse_json_object(sys.stdin.buffer.read(), source="staged checkpoint request"))






def _same_file(left: Path, right: Path, label: str) -> None:
    if _sha(left) != _sha(right):
        raise ModelContractError(f"checkpoint {label} differs from the current frozen input")






def _voltages(materialization: Mapping[str, Any]) -> np.ndarray:
    result = np.asarray(
        [*materialization.get("stripe_biases_v", []), *materialization.get("prism_voltages_v", [])],
        dtype=float,
    )
    if result.shape != (4,) or not np.all(np.isfinite(result)):
        raise ModelContractError("child materialization lacks four finite voltages")
    return result


def _child_requested_voltages(child_manifest: Mapping[str, Any], child_path: Path) -> np.ndarray:
    """Read the immutable voltage request bound to a verified child manifest."""
    binding = child_manifest.get("run_config")
    if not isinstance(binding, Mapping):
        raise ModelContractError("child manifest lacks run-config identity")
    config_path = Path(str(binding.get("path", "")))
    if not config_path.is_absolute():
        config_path = child_path.parent / config_path
    if not config_path.is_file() or _sha(config_path).lower() != str(binding.get("sha256", "")).lower():
        raise ModelContractError("child run config is missing or changed")
    parameters = _load(config_path, "child run config").get("parameters")
    if not isinstance(parameters, Mapping):
        raise ModelContractError("child run config lacks parameters")
    result = np.asarray([
        *parameters.get("stripe_biases_v", []),
        parameters.get("prism_1_voltage_v"),
        parameters.get("prism_2_voltage_v"),
    ], dtype=float)
    if result.shape != (4,) or not np.all(np.isfinite(result)):
        raise ModelContractError("child run config lacks four finite requested voltages")
    return result


def reconstruct_checkpoint(
    old_parent_run: Path,
    latest_child_manifest: Path,
    current_initial_manifest: Path,
    current_proposal: Path,
    current_contract: Path,
) -> dict[str, Any]:
    """Rebuild trusted state from frozen inputs and a continuous child chain."""
    old_parent_run = old_parent_run.resolve()
    parent_manifest_path = old_parent_run / "run_manifest.json"
    parent_manifest = _load(parent_manifest_path, "old parent manifest")
    if (
        parent_manifest.get("project") != PROJECT
        or parent_manifest.get("mode") != PARENT_MODE
        or parent_manifest.get("status") not in {"checkpoint", "failed", "interrupted"}
    ):
        raise ModelContractError("old parent is not a resumable workpoint workflow")
    old_run_id = parent_manifest.get("run_id")
    if not isinstance(old_run_id, str) or not old_run_id:
        raise ModelContractError("old parent manifest lacks run_id")
    declared_outputs = parent_manifest.get("outputs")
    if not isinstance(declared_outputs, list):
        raise ModelContractError("old parent manifest outputs are invalid")
    output_names = {Path(str(item.get("path", ""))).name for item in declared_outputs if isinstance(item, Mapping)}
    modern_checkpoint = "iteration_lineage.json" in output_names
    if not modern_checkpoint:
        raise ModelContractError("old parent manifest lacks an explicit iteration lineage output")
    for item in declared_outputs:
        if not isinstance(item, Mapping):
            raise ModelContractError("old parent manifest output identity is invalid")
        output = Path(str(item.get("path", "")))
        if not output.is_absolute():
            output = old_parent_run / output
        if not output.is_file() or _sha(output).lower() != str(item.get("sha256", "")).lower():
            raise ModelContractError(f"old parent checkpoint output differs: {output}")
    run_config = parent_manifest.get("run_config")
    if not isinstance(run_config, Mapping):
        raise ModelContractError("old parent checkpoint lacks run_config identity")
    run_config_path = Path(str(run_config.get("path", "")))
    if not run_config_path.is_absolute():
        run_config_path = old_parent_run / run_config_path
    if not run_config_path.is_file() or _sha(run_config_path).lower() != str(run_config.get("sha256", "")).lower():
        raise ModelContractError("old parent checkpoint run_config differs")
    old_inputs = old_parent_run / "inputs"
    _same_file(old_inputs / "initial_workpoint.json", current_proposal, "initial proposal/Jacobian")
    _same_file(old_inputs / "contract.json", current_contract, "contract")
    _same_file(old_inputs / "initial_workpoint_manifest.json", current_initial_manifest, "initial manifest")

    latest_doc = _child_manifest_ok(latest_child_manifest.resolve())
    # A failed recovery parent retains the continuous iteration lineage from
    # its predecessor.  The latest verified iteration may therefore have the
    # predecessor's run id; membership is checked against that frozen lineage
    # below rather than against the recovery parent's directory name.
    match = re.fullmatch(r".+-iter-(\d+)", str(latest_doc.get("run_id", "")))
    if match is None:
        raise ModelContractError("latest child does not belong to the old parent iteration sequence")
    completed = int(match.group(1))
    if completed < 1:
        raise ModelContractError("latest child iteration must be positive")

    proposal = _load(current_proposal, "initial proposal")
    contract = _load(current_contract, "contract")
    expected = np.asarray(proposal.get("proposed_voltages_v"), dtype=float)
    if expected.shape != (4,) or not np.all(np.isfinite(expected)):
        raise ModelContractError("initial proposal lacks four finite voltages")
    replayed: list[dict[str, Any]] = []
    lineage: list[dict[str, Any]] = []
    old_decisions = old_parent_run / "results"
    recorded_history: list[dict[str, Any]] | None = None
    old_history_path = old_decisions / "iteration_history.json"
    if old_history_path.is_file():
        candidate_history = _load(old_history_path, "old parent history").get("decisions")
        if not isinstance(candidate_history, list):
            raise ModelContractError("old parent history decisions are invalid")
        recorded_history = [
            item for item in candidate_history
            if isinstance(item, Mapping)
            and (
                ("iteration" in item and int(item["iteration"]) <= completed)
                or (
                    "iteration" not in item
                    and "recovery_after_iteration" in item
                    and int(item["recovery_after_iteration"]) <= completed
                )
            )
        ]
    lineage_manifests: dict[int, Path] = {}
    lineage_run_ids: dict[int, str] = {}
    lineage_decisions: dict[int, Path] = {}
    ignored_trailing_iterations: list[int] = []
    old_lineage_path = old_decisions / "iteration_lineage.json"
    if old_lineage_path.is_file():
        entries = read_lineage_entries(_load(old_lineage_path, 'old parent lineage'), completed=completed)
        lineage_manifests = entries.manifests
        lineage_run_ids = entries.run_ids
        lineage_decisions = entries.decisions
        ignored_trailing_iterations = entries.ignored_trailing_iterations
    if not lineage_manifests:
        raise ModelContractError("old parent lineage has no explicit completed child manifest")
    expected_latest = lineage_manifests.get(completed)
    if expected_latest is None or _sha(expected_latest) != _sha(latest_child_manifest):
        raise ModelContractError("latest child is not the retained parent iteration lineage tip")
    recorded_numbers = sorted(
        int(match.group(1))
        for path in old_decisions.glob("iteration_*_decision.json")
        if (match := re.fullmatch(r"iteration_(\d+)_decision\.json", path.name)) is not None
    )
    if (
        recorded_numbers != list(range(1, len(recorded_numbers) + 1))
        or len(recorded_numbers) < completed - 1
    ):
        raise ModelContractError("old parent decision iterations are not continuous through the latest child")
    latest_baseline: Path | None = None
    latest_cache: dict[str, Any] | None = None
    migrated_latest_terminal = False
    migrated_latest_controller = False
    terminal_decision: dict[str, Any] | None = None

    for iteration in range(1, completed + 1):
        if recorded_history is not None:
            for recovery_model in recorded_history:
                if (
                    isinstance(recovery_model, Mapping)
                    and recovery_model.get("role") == "mrtof_downstream_workpoint_iteration_recovery_model"
                    and recovery_model.get("recovery_after_iteration") == iteration - 1
                    and dict(recovery_model) not in replayed
                ):
                    replayed.append(dict(recovery_model))
        if iteration not in lineage_manifests:
            raise ModelContractError(f"old parent lineage lacks an explicit child manifest for iteration {iteration}")
        child_manifest = lineage_manifests[iteration]
        child_doc = _child_manifest_ok(child_manifest)
        if child_doc.get("run_id") != lineage_run_ids[iteration]:
            raise ModelContractError(f"iteration {iteration} child run identity differs from its lineage")
        if iteration == completed and (
            child_doc.get("run_id") != latest_doc.get("run_id")
            or _sha(child_manifest) != _sha(latest_child_manifest)
        ):
            raise ModelContractError("latest successful child is not the continuous Nth child")
        observation_path = _manifest_output(child_manifest, "two_prism_trial_observation.json")
        materialization_path = _manifest_output(child_manifest, "two_prism_trial_materialization.json")
        child_config = _load(observation_path.parents[1] / "run_config.json", "child run config")
        binding_mode = child_config.get("parameters", {}).get("pa_binding_mode")
        native = binding_mode == "native_corridor_private_fast_adjust_family__four_instances__n1"
        if not native:
            raise ModelContractError(
                f"iteration {iteration} uses a retired non-native PA binding"
            )
        identity_path = _manifest_output(child_manifest, "native_corridor_runtime_family.json")
        protection_path = _manifest_output(child_manifest, "native_corridor_protection_renewal.json")
        baseline_path = _manifest_output(child_manifest, "artifact_capacity_gate_terminal.json")
        materialization = _load(materialization_path, "child materialization")
        actual = _voltages(materialization)
        requested = _child_requested_voltages(child_doc, child_manifest)
        if not np.allclose(actual, requested, rtol=0.0, atol=1e-10):
            raise ModelContractError(f"iteration {iteration} materialization differs from requested voltage")
        cache = resolve_operating_cache_binding(
            _load(identity_path, "cache identity"), _load(protection_path, "cache protection renewal")
        )
        if cache.get("native_bank_identity") != proposal.get("native_bank_identity"):
            raise ModelContractError("checkpoint native bank differs from initial Jacobian")
        assert_trial_matches_jacobian(proposal, child_manifest)
        decision = decide_iteration(
            proposal,
            _load(observation_path, "child observation"),
            materialization,
            contract,
            replayed,
            iteration,
        )
        recorded_path = lineage_decisions.get(
            iteration, old_decisions / f"iteration_{iteration:02d}_decision.json"
        )
        if recorded_path.is_file():
            recorded = _load(recorded_path, "recorded decision")
            recorded_observation = recorded.get("observation_record")
            if isinstance(recorded_observation, Mapping):
                recorded_voltage = np.asarray(recorded_observation.get("voltages_v"), dtype=float)
                if (
                    recorded_voltage.shape != (4,)
                    or not np.all(np.isfinite(recorded_voltage))
                    or not np.allclose(recorded_voltage, actual, rtol=0.0, atol=1e-10)
                ):
                    raise ModelContractError(
                        f"recorded iteration {iteration} observation voltage differs from child materialization"
                    )
            if recorded != decision:
                legacy_controller = "candidate_accepted" not in recorded
                if iteration < completed:
                    # Historical decisions are immutable evidence.  Their child
                    # manifest, field identity and requested-voltage chain were
                    # verified above; a newer controller may add persistence or
                    # diagnostics without invalidating those flights.  Only the
                    # newest child is reclassified by the current controller.
                    decision = recorded
                    migrated_latest_terminal = False
                    migrated_latest_controller = True
                else:
                    migrated_latest_terminal = bool(
                        iteration == completed
                        and decision.get("state") == "continue"
                        and recorded.get("state") == "terminal"
                        and (
                            (
                                recorded.get("terminal_reason") == decision.get("invalid_trial_reason")
                                and decision.get("coordinate_group") == "physical_topology_backtrack"
                            )
                            or recorded.get("terminal_reason") == "residual_stagnation"
                        )
                    )
                    migrated_latest_controller = bool(iteration == completed)
                    if not migrated_latest_terminal and not migrated_latest_controller:
                        raise ModelContractError(
                            f"recorded iteration {iteration} decision differs from deterministic replay"
                        )
        elif iteration != completed:
            raise ModelContractError(f"recorded decision is missing before latest child: iteration {iteration}")
        if decision.get("state") == "recovery_required":
            if iteration != completed:
                recovery_model = next((
                    item for item in recorded_history or []
                    if isinstance(item, Mapping)
                    and item.get("role") == "mrtof_downstream_workpoint_iteration_recovery_model"
                    and item.get("recovery_after_iteration") == iteration
                ), None)
                recovery_proposal = next((
                    item for item in recorded_history or []
                    if isinstance(item, Mapping)
                    and item.get("recovery_resume_proposal") is True
                    and item.get("iteration") == iteration + 1
                ), None)
                if recovery_model is None or recovery_proposal is None:
                    raise ModelContractError("resolved model recovery history is incomplete")
                replayed.extend([decision, dict(recovery_model), dict(recovery_proposal)])
                expected = np.asarray(recovery_proposal.get("proposed_voltages_v"), dtype=float)
                if expected.shape != (4,) or not np.all(np.isfinite(expected)):
                    raise ModelContractError("resolved model recovery proposal is invalid")
                lineage.append({
                    "iteration": iteration,
                    "run_id": child_doc["run_id"],
                    "child_manifest": str(child_manifest.resolve()),
                    "child_manifest_sha256": _sha(child_manifest),
                    "observation": str(observation_path),
                    "materialization": str(materialization_path),
                    "operating_cache_identity": str(identity_path),
                    "operating_cache_protection_renewal": str(protection_path),
                    "operating_cache_key": cache["cache_key"],
                    "replayed_checkpoint": True,
                })
                latest_baseline = baseline_path
                latest_cache = cache
                continue
            replayed.append(decision)
            expected = np.asarray(
                decision["recovery_state"]["accepted_anchor"]["voltages_v"], dtype=float
            )
            lineage.append({
                "iteration": iteration,
                "run_id": child_doc["run_id"],
                "child_manifest": str(child_manifest.resolve()),
                "child_manifest_sha256": _sha(child_manifest),
                "observation": str(observation_path),
                "materialization": str(materialization_path),
                "operating_cache_identity": str(identity_path),
                "operating_cache_protection_renewal": str(protection_path),
                "operating_cache_key": cache["cache_key"],
                "replayed_checkpoint": True,
            })
            latest_baseline = baseline_path
            latest_cache = cache
            recovery_required = decision
            break
        decision_state = decision.get("state")
        if decision_state == "terminal":
            if iteration != completed or decision.get("terminal_reason") != "success":
                raise ModelContractError(
                    f"iteration {iteration} is already terminal and cannot be resumed"
                )
            terminal_decision = dict(decision)
            expected = actual
        elif decision_state == "continue":
            expected = np.asarray(decision["proposed_voltages_v"], dtype=float)
        else:
            raise ModelContractError(
                f"iteration {iteration} has unsupported replay state: {decision_state}"
            )
        replayed.append(decision)
        lineage.append({
            "iteration": iteration,
            "run_id": child_doc["run_id"],
            "child_manifest": str(child_manifest.resolve()),
            "child_manifest_sha256": _sha(child_manifest),
            "observation": str(observation_path),
            "materialization": str(materialization_path),
            "operating_cache_identity": str(identity_path),
            "operating_cache_protection_renewal": str(protection_path),
            "operating_cache_key": cache["cache_key"],
            "replayed_checkpoint": True,
        })
        latest_baseline = baseline_path
        latest_cache = cache
        if terminal_decision is not None:
            break

    assert latest_baseline is not None and latest_cache is not None
    if recorded_history is not None and len(lineage_decisions) != completed:
        old_history = [item for item in recorded_history if not (
            isinstance(item, Mapping)
            and item.get("role") == "mrtof_downstream_workpoint_iteration_recovery_model"
        )]
        replayed_decisions = [item for item in replayed if not (
            isinstance(item, Mapping)
            and item.get("role") == "mrtof_downstream_workpoint_iteration_recovery_model"
        )]
        resolved_recovery_count = sum(
            isinstance(item, Mapping) and item.get("recovery_resume_proposal") is True
            for item in old_history
        )
        complete_history_length = completed + resolved_recovery_count
        if len(old_history) not in {complete_history_length - 1, complete_history_length}:
            raise ModelContractError("old parent history length differs from the completed child chain")
        comparable_length = len(old_history) - (
            1 if (migrated_latest_terminal or migrated_latest_controller)
            and len(old_history) == complete_history_length else 0
        )
        if old_history[:comparable_length] != replayed_decisions[:comparable_length]:
            raise ModelContractError("old parent history differs from deterministic replay")
    return {
        "schema_version": 1,
        "role": "mrtof_downstream_workpoint_reconstructed_checkpoint",
        "source_parent_run": str(old_parent_run),
        "source_parent_manifest_sha256": _sha(parent_manifest_path),
        "completed_iterations": completed,
        "next_iteration": completed + 1,
        "current_voltages_v": expected.tolist(),
        "history": {"schema_version": 1, "role": "mrtof_downstream_workpoint_iteration_history", "decisions": replayed},
        "lineage_children": lineage,
        "latest_child_manifest": str(latest_child_manifest.resolve()),
        "ignored_trailing_lineage_iterations": ignored_trailing_iterations,
        "latest_capacity_baseline_receipt": str(latest_baseline),
        "latest_capacity_baseline_receipt_sha256": _sha(latest_baseline),
        "latest_cache": latest_cache,
        "latest_observation": lineage[-1]["observation"],
        "latest_materialization": lineage[-1]["materialization"],
        "latest_cache_protection_renewal": lineage[-1]["operating_cache_protection_renewal"],
        "latest_replayed_decision": replayed[-1],
        "recovery_required_decision": locals().get("recovery_required"),
        "terminal_decision": terminal_decision,
        "recovery_state_path": str(old_decisions / "iteration_recovery_state.json")
        if (old_decisions / "iteration_recovery_state.json").is_file() else None,
    }


def recover_workpoint_from_paths(argv: Sequence[str] | None = None) -> int:
    """Replay the admitted child lineage and write its exact scientific checkpoint JSON."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--old-parent-run", required=True, type=Path)
    parser.add_argument("--latest-child-manifest", required=True, type=Path)
    parser.add_argument("--current-initial-manifest", required=True, type=Path)
    parser.add_argument("--current-proposal", required=True, type=Path)
    parser.add_argument("--current-contract", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    result = reconstruct_checkpoint(
        args.old_parent_run,
        args.latest_child_manifest,
        args.current_initial_manifest,
        args.current_proposal,
        args.current_contract,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"MRTOF_CHECKPOINT_RESUMED=iteration-{result['next_iteration']:02d}")
    return 0
