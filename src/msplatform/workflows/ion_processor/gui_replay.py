"""Run standalone IP GUI replay preparation/finalization under ArtifactStore."""
from __future__ import annotations

import argparse
from contextlib import ExitStack
from functools import partial
from importlib.resources import files
import json
from pathlib import Path
import shutil
import sys
from typing import Any, Mapping, Sequence

from msplatform.results.ip_frozen_runtime import read_frozen_runtime_profile
from msplatform.backends.simion.ip_gui_replay import (
    finalize_replay,
    prepare_replay,
    record_prepared_native_family,
    validate_baseline_for_private_gui,
)
from msplatform.execution.context import ExecutionContext, load_environment
from msplatform.execution.inputs import freeze_file
from msplatform.execution.owner import (
    recover_store_stage,
    run_managed_stage,
    standalone_native_store,
)
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.execution.retention import classify_file
from msplatform.execution.run_session import RunSession
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import file_record, record_path

PROJECT = "ion_processor"
MODE = "native_gui_replay"
PREPARATION_OPERATION = "native_gui_preparation"
RETENTION_REASON = "Retain new private native field and IOB for user Load/Fly; trajectory comparison unverified"


def _read(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"IP GUI replay JSON input must be an object: {path}")
    return value


def _completion_policy():
    from msplatform.adapters.simion import native_completion
    return native_completion


def _gui_profile(run: Path) -> dict[str, Any]:
    profile = read_frozen_runtime_profile(run, allow_legacy=True)
    memory = profile.get("native_field_query_memory_bytes")
    if type(memory) is not int or memory <= 0:
        raise ValueError("Native query memory declaration must be positive integer bytes")
    if profile.get("retention_class") != "solver_review":
        raise ValueError("GUI native evidence requires baseline solver_review retention")
    budget = profile.get("gui_preparation_committed_new_bytes", profile.get("committed_new_bytes"))
    if type(budget) is not int or budget <= 0:
        raise ValueError("Baseline profile GUI preparation forecast must be a positive byte budget")
    return dict(profile, gui_committed_new_bytes=budget)


def _native_execution_profile(profile: Mapping[str, Any]) -> dict[str, Any]:
    return dict(schema_version=1,
        limits=dict(profile["limits"],
                    transient_run_directory_bytes=profile["gui_committed_new_bytes"]),
        native_field_query_memory_bytes=profile["native_field_query_memory_bytes"])


def _append_source(records: list[dict[str, Any]], record: Mapping[str, Any], base: Path) -> None:
    path = record_path(record, base_dir=base).resolve(strict=True)
    normalized = dict(record, path=str(path), retention_role="required_evidence")
    for previous in records:
        if Path(previous["path"]) == path:
            if any(previous[name] != normalized[name] for name in ("bytes", "sha256")):
                raise ValueError(f"GUI replay source identity differs: {path}")
            return
    records.append(normalized)


def _guard_baseline(stack: ExitStack, baseline: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    baseline = baseline.resolve(strict=True)
    projection = validate_baseline_for_private_gui(baseline)
    records: list[dict[str, Any]] = []
    _append_source(records, file_record(baseline / "run_manifest.json"), baseline)
    for record in projection["verified"].values():
        _append_source(records, record, baseline)
    if projection["retirement_record"] is not None:
        _append_source(records, projection["retirement_record"], baseline)
    if projection["field_diagnostics_enabled"]:
        manifest = projection["manifest"]
        available = [*manifest.get("inputs", {}).values(), *manifest.get("outputs", [])]
        for name in ("native_field_samples.csv", "native_potential_audit.csv"):
            expected = (baseline / "simion" / name).resolve(strict=True)
            matches = [record for record in available
                       if record_path(record, base_dir=baseline) == expected]
            if not matches:
                raise ValueError(f"baseline field diagnostic is not manifest-bound: {name}")
            for record in matches:
                _append_source(records, record, baseline)
    for record in records:
        stack.enter_context(guarded_file_identity(
            record["path"], expected_bytes=record["bytes"], expected_sha256=record["sha256"]))
    return projection, records


def _guard_stopped_replay(stack: ExitStack, replay: Path) -> tuple[Path, list[dict[str, Any]]]:
    replay = replay.resolve(strict=True)
    plan_path = replay / "inputs/gui_replay_plan.json"
    if not plan_path.is_file():
        raise ValueError("GUI replay plan is missing; finalize refused before allocation")
    config = _read(replay / "run_config.json")
    if config.get("project") != PROJECT or config.get("mode") != MODE:
        raise ValueError("Finalize requires an independently prepared native_gui_replay run")
    plan = _read(plan_path)
    baseline = Path(plan["baseline_run"]).resolve(strict=True)
    if baseline == replay or baseline in replay.parents or replay in baseline.parents:
        raise ValueError("GUI replay cannot finalize its baseline run")
    _, baseline_records = _guard_baseline(stack, baseline)
    records = list(baseline_records)
    for path in sorted(replay.rglob("*")):
        if path.is_file():
            _append_source(records, file_record(path), replay)
    for record in records:
        path = Path(record["path"])
        if path.is_relative_to(replay):
            stack.enter_context(guarded_file_identity(
                path, expected_bytes=record["bytes"], expected_sha256=record["sha256"]))
    return baseline, records


def _declare_payload(session: RunSession) -> list[Path]:
    for path in session.artifact_run_dir.rglob("*"):
        if path.is_file() and path.name != "run_manifest.json" and str(path) not in session.file_roles:
            session.declare_file(path, classify_file(path))
    return [path for path in session.artifact_run_dir.rglob("*")
            if path.is_file() and path.name not in {"run_config.json", "run_manifest.json"}]


def _prepare_action(session: RunSession, *, baseline: Path, repeat_fly_count: int,
                    profile: Mapping[str, Any], launcher_record: Mapping[str, Any]) -> dict[str, Any]:
    try:
        run = session.artifact_run_dir
        prepare_replay(run, baseline, repeat_fly_count)
        budget_path = session.input_dir / "gui_execution_budget.json"
        write_json_atomic(budget_path, dict(schema_version=1,
            committed_new_bytes=profile["gui_committed_new_bytes"],
            basis="Baseline frozen native_functional GUI preparation forecast (legacy: full functional forecast); private fractional field, logs and IOB only",
            user_fly_trajectory_growth_reserved=False,
            user_fly_notice="Manual Fly can create multi-GiB retained trajectories beyond this preparation reservation"))
        session.add_input("gui_execution_budget", file_record(budget_path, "required_evidence"))
        frozen_launcher = freeze_file(Path(launcher_record["path"]),
            session.input_dir / "ip_gui_replay_native.ps1", retention_role="required_evidence")
        if any(frozen_launcher[name] != launcher_record[name] for name in ("bytes", "sha256")):
            raise ValueError("Frozen GUI native launcher differs from its admitted source")
        session.add_input("native_launcher", frozen_launcher)
        native_execution = _native_execution_profile(profile)
        limits = native_execution["limits"]
        execution_path = session.input_dir / "gui_native_execution.json"
        write_json_atomic(execution_path, native_execution)
        session.add_input("gui_native_execution", file_record(execution_path, "required_evidence"))
        receipt = session.run_process(PREPARATION_OPERATION,
            executable=session.context.powershell_executable,
            arguments=["-NoLogo", "-NoProfile", "-NonInteractive", "-File",
                       str(launcher_record["path"]), "-SimionExe", str(session.context.tools["simion"])],
            role="SIMION", stage="workflow", limits=limits,
            immutable_input_records=(launcher_record, frozen_launcher, file_record(execution_path)))
        if receipt["observation"]["exit_code"] != 0:
            raise RuntimeError("Private GUI native preparation failed; see native logs")
        plan_path = run / "inputs/gui_replay_plan.json"
        if not plan_path.is_file():
            raise ValueError("GUI replay preparation did not publish its frozen plan")
        record_prepared_native_family(run)
        summary = dict(schema_version=1, role="ion_processor_gui_replay_summary",
            preparation_status="gui_replay_prepared", baseline_run=str(baseline),
            field_construction="new_private_refine_from_frozen_GEM",
            gui_fly_completed=False, trajectory_equivalence_verified=False,
            next_action="Copy the prepared run to a writable replay directory, then load its processor.iob and manually Fly; preparation did not execute Fly",
            user_fly_trajectory_growth_reserved=False)
        write_json_atomic(run / "summary.json", summary)
        outputs = _declare_payload(session)
        return dict(status="success", summary=summary, output_paths=outputs,
            required_output_paths=[run / "summary.json", plan_path, run / "simion/processor.iob"],
            retention_preserve_paths=[], manifest_extra_fields={})
    except BaseException as failure:
        try:
            write_json_atomic(session.artifact_run_dir / "summary.json",
                dict(schema_version=1, role="ion_processor_gui_replay_failed",
                     reason=str(failure), gui_fly_completed=False))
            failure.failure_output_paths = _declare_payload(session)
        except BaseException as secondary:
            failure.add_note(f"IP GUI failure evidence selection failed: {secondary!r}")
        raise


def _annotate_failure(failure: BaseException, scope: Mapping[str, Any] | None) -> None:
    if scope is None:
        return
    failure.add_note("IP GUI Store run_id: " + str(scope["parent_run_id"]))
    for asset_id in scope["produced"]:
        failure.add_note("IP GUI native stage asset_id: " + str(asset_id))


def prepare_gui_replay(*, context: ExecutionContext, artifact_store: Any,
                       run_id: str, baseline_run: Path, repeat_fly_count: int = 1) -> dict[str, Any]:
    """Build one unflown GUI replay stage from a guarded terminal IP baseline."""
    baseline = baseline_run.resolve(strict=True)
    with ExitStack() as guards:
        projection, sources = _guard_baseline(guards, baseline)
        profile = _gui_profile(baseline)
        simion = context.tools.get("simion")
        if simion is None or not simion.is_file() or simion.name.lower() != "simion.exe":
            raise ValueError("IP GUI replay requires the explicit available SIMION 2020 executable")
        launcher = Path(str(files("msplatform.adapters.simion"))) / "resources/ip_gui_replay_native.ps1"
        launcher_record = file_record(launcher.resolve(strict=True))
        operations = [PREPARATION_OPERATION]
        scope = None
        try:
            with standalone_native_store(artifact_store, task_key="ion-processor-gui:" + run_id,
                                         budget=profile["gui_committed_new_bytes"]) as scope:
                try:
                    result = run_managed_stage(context, artifact_store=artifact_store,
                        descriptor=dict(project=PROJECT, mode=MODE,
                                        software=["SIMION 2020", "Python 3.11"]),
                        run_id=run_id,
                        payload=dict(lifecycle_stage="prepared", baseline_run=str(baseline),
                                     repeat_fly_count=repeat_fly_count),
                        committed_new_bytes=profile["gui_committed_new_bytes"],
                        commitment_inputs=[launcher_record, *sources],
                        retention=dict(policy_version=1, **{"class": "solver_review"},
                                       reason=profile.get("retention_reason", RETENTION_REASON)),
                        expected_operation_ids=operations, operation_dependencies={},
                        action=partial(_prepare_action, baseline=baseline,
                            repeat_fly_count=repeat_fly_count, profile=profile,
                            launcher_record=launcher_record),
                        action_record=file_record(Path(__file__).resolve()),
                        completion_api=_completion_policy, use_short_execution_path=True)
                    scope["reported_status"] = result["status"]
                except BaseException as failure:
                    scope["reported_status"] = "failed"
                    _annotate_failure(failure, scope)
                    raise
        except BaseException as failure:
            _annotate_failure(failure, scope)
            raise
        stage = artifact_store.asset_status(scope["produced"][-1])
        return dict(result, store_run_id=scope["parent_run_id"],
            store_run_path=str(scope["published_path"]),
            native_stage_asset_ids=list(scope["produced"]),
            replay_run_path=str(Path(stage["path"]) / "runs" / run_id),
            baseline_consumer_projection_id=projection["baseline_consumer_projection_id"]
            if "baseline_consumer_projection_id" in projection else "ion_processor_gui_private_refine_light_v1")


def _rebase_record(record: Mapping[str, Any], source: Path, target: Path) -> dict[str, Any]:
    path = record_path(record, base_dir=source)
    try:
        relative = path.relative_to(source)
    except ValueError:
        return dict(record)
    return dict(record, path=str(target / relative))


def _rebase_value(value: Any, origins: Sequence[Path], target: Path) -> Any:
    if isinstance(value, dict):
        return {key: _rebase_value(item, origins, target) for key, item in value.items()}
    if isinstance(value, list):
        return [_rebase_value(item, origins, target) for item in value]
    if isinstance(value, str) and Path(value).is_absolute():
        path = Path(value)
        for origin in origins:
            if path.is_relative_to(origin):
                return str(target / path.relative_to(origin))
    return value


def _copy_replay_payload(source: Path, target: Path,
                         source_records: Sequence[Mapping[str, Any]]) -> None:
    identities = {Path(record["path"]).resolve(): record for record in source_records}
    reserved = {
        Path("inputs/execution_request.json"), Path("inputs/capacity_policy.json"),
        Path("logs/capacity_session.json"), Path("logs/file_roles.json"),
        Path("results/execution_completion.json"),
    }
    for path in sorted(source.rglob("*")):
        if not path.is_file() or path.parts[len(source.parts)] not in {"inputs", "simion", "logs", "results"}:
            continue
        relative = path.relative_to(source)
        if relative in reserved or relative.parts[:2] == ("inputs", "owner"):
            continue
        destination = target / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, destination)
        expected = identities[path.resolve()]
        actual = file_record(destination)
        if any(actual[name] != expected[name] for name in ("bytes", "sha256")):
            raise ValueError(f"Stopped GUI replay copy differs: {relative}")
    plan_path = target / "inputs/gui_replay_plan.json"
    plan = _read(plan_path)
    origins = [source]
    if isinstance(plan.get("gui_iob"), str):
        prepared_origin = Path(plan["gui_iob"]).resolve().parent.parent
        if prepared_origin != source:
            origins.append(prepared_origin)
    def rebase(record):
        for origin in origins:
            rebased = _rebase_record(record, origin, target)
            if rebased != dict(record):
                return rebased
        return dict(record)
    for key in ("baseline_events_record", "baseline_particle_state_record", "workbench_seed_record",
                "workbench_seed_placeholder_record", "geometry_record", "private_iob_record",
                "native_field_preparation_comparison_record"):
        if isinstance(plan.get(key), Mapping):
            plan[key] = rebase(plan[key])
    for key in ("frozen_control_records", "local_native_pa_records"):
        plan[key] = [rebase(record) for record in plan.get(key, [])]
    if isinstance(plan.get("gui_iob"), str):
        plan["gui_iob"] = _rebase_value(plan["gui_iob"], origins, target)
    write_json_atomic(plan_path, plan)
    resolved_path = target / "inputs/resolved_model.json"
    write_json_atomic(resolved_path, _rebase_value(_read(resolved_path), origins, target))


def _finalize_action(session: RunSession, *, source: Path,
                     source_records: Sequence[Mapping[str, Any]],
                     manual_gui_confirmed: bool) -> dict[str, Any]:
    try:
        run = session.artifact_run_dir
        _copy_replay_payload(source, run, source_records)
        from msplatform.applications.ip_population_analysis import analyze
        comparison = finalize_replay(run, manual_gui_confirmed, analyzer=analyze)
        summary = _read(run / "summary.json")
        if (comparison.get("role") != "ion_processor_gui_replay_comparison"
                or summary.get("role") != "ion_processor_functional_summary"):
            raise ValueError("Replay comparison or measured physical summary role is invalid")
        if comparison.get("gui_visual_review") is not manual_gui_confirmed:
            raise ValueError("Manual GUI evidence flag differs from explicit confirmation")
        accepted = (summary.get("status") == "success" and summary.get("functional_status")
                    in {"functional_pass", "exploration_pass"})
        config = _read(session.run_config)
        config["parameters"].update(workflow=MODE, source_replay_run=str(source),
                                    manual_gui_confirmed=manual_gui_confirmed)
        write_json_atomic(session.run_config, config)
        session.add_input("replay_plan", file_record(run / "inputs/gui_replay_plan.json", "required_evidence"))
        session.add_input("resolved_model", file_record(run / "inputs/resolved_model.json", "required_evidence"))
        outputs = _declare_payload(session)
        return dict(status="success" if accepted else "failed", summary=summary,
            output_paths=outputs,
            required_output_paths=[run / "summary.json", run / "results/gui_comparison.json"],
            retention_preserve_paths=[], manifest_extra_fields={})
    except BaseException as failure:
        try:
            failure.failure_output_paths = _declare_payload(session)
        except BaseException as secondary:
            failure.add_note(f"IP GUI failure evidence selection failed: {secondary!r}")
        raise


def finalize_gui_replay(*, context: ExecutionContext, artifact_store: Any,
                        replay_run: Path, run_id: str,
                        manual_gui_confirmed: bool = False) -> dict[str, Any]:
    """Publish a terminal Store copy of one stopped, manually flown replay."""
    source = replay_run.resolve(strict=True)
    if source.name == run_id:
        raise ValueError("GUI finalization requires a new run_id distinct from its writable source")
    with ExitStack() as guards:
        baseline, sources = _guard_stopped_replay(guards, source)
        profile = _gui_profile(source)
        resident = sum(path.stat().st_size for path in source.rglob("*") if path.is_file())
        committed = max(profile["gui_committed_new_bytes"], resident + 64 * 1024**2)
        scope = None
        try:
            with standalone_native_store(artifact_store, task_key="ion-processor-gui-final:" + run_id,
                                         budget=committed) as scope:
                try:
                    result = run_managed_stage(context, artifact_store=artifact_store,
                        descriptor=dict(project=PROJECT, mode=MODE,
                                        software=["SIMION 2020", "Python 3.11"]),
                        run_id=run_id,
                        payload=dict(lifecycle_stage="finalized", source_replay_run=str(source),
                                     baseline_run=str(baseline),
                                     manual_gui_confirmed=manual_gui_confirmed),
                        committed_new_bytes=committed, commitment_inputs=sources,
                        retention=dict(policy_version=1, **{"class": "solver_review"},
                                       reason=profile.get("retention_reason", RETENTION_REASON)),
                        expected_operation_ids=[], operation_dependencies={},
                        action=partial(_finalize_action, source=source, source_records=sources,
                                       manual_gui_confirmed=manual_gui_confirmed),
                        action_record=file_record(Path(__file__).resolve()),
                        completion_api=_completion_policy, use_short_execution_path=True)
                    scope["reported_status"] = result["status"]
                except BaseException as failure:
                    scope["reported_status"] = "failed"
                    _annotate_failure(failure, scope)
                    raise
        except BaseException as failure:
            _annotate_failure(failure, scope)
            raise
        stage = artifact_store.asset_status(scope["produced"][-1])
        return dict(result, store_run_id=scope["parent_run_id"],
            store_run_path=str(scope["published_path"]) if scope["published_path"] is not None else None,
            native_stage_asset_ids=list(scope["produced"]),
            replay_run_path=str(Path(stage["path"]) / "runs" / run_id),
            source_replay_run=str(source))


def recover_gui_stage(*, artifact_store: Any, native_stage_asset_id: str,
                      context: ExecutionContext) -> dict[str, Any]:
    """Recover exactly one terminal GUI Store stage without invoking science."""
    if not isinstance(native_stage_asset_id, str) or not native_stage_asset_id.strip():
        raise ValueError("IP GUI recovery requires an exact native stage asset ID")
    result = recover_store_stage(context, artifact_store=artifact_store,
        stage_asset_id=native_stage_asset_id, project=PROJECT, modes={MODE})
    return dict(role="ion_processor_gui_stage_recovery",
                native_stage_asset_id=native_stage_asset_id, recovered=result["stage_recovered"])


def recover_gui_publication(*, artifact_store: Any, store_run_id: str) -> dict[str, Any]:
    """Replay exactly one stopped GUI Store parent publication."""
    if not isinstance(store_run_id, str) or not store_run_id.strip():
        raise ValueError("IP GUI publication recovery requires an exact Store run ID")
    result = recover_store_stage(None, artifact_store=artifact_store,
        store_run_id=store_run_id, project=PROJECT, modes={MODE})
    recovered = result["run_recovered"]
    return dict(role="ion_processor_gui_publication_recovery",
                store_run_id=store_run_id, recovered=recovered,
                run_path=str(artifact_store.inspect_run(store_run_id)))


def main(argv: Sequence[str] | None = None) -> int:
    """Prepare, finalize, or recover an IP GUI replay through an explicit Store."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "finalize", "recover-stage", "recover-publication"))
    parser.add_argument("--run-id")
    parser.add_argument("--baseline-run", type=Path)
    parser.add_argument("--replay-run", type=Path)
    parser.add_argument("--repeat-fly-count", type=int, choices=(1, 2), default=1)
    parser.add_argument("--manual-gui-confirmed", action="store_true")
    parser.add_argument("--native-stage-asset-id")
    parser.add_argument("--store-run-id")
    parser.add_argument("--execution-environment", type=Path)
    parser.add_argument("--environment-profile")
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--artifact-root", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        from msplatform.storage import ArtifactStore
        store = ArtifactStore(args.artifact_root.absolute())
        if args.action == "recover-publication":
            if not args.store_run_id:
                raise ValueError("GUI publication recovery requires --store-run-id")
            result = recover_gui_publication(artifact_store=store, store_run_id=args.store_run_id)
        else:
            if args.execution_environment is None or args.workspace is None or not args.environment_profile:
                raise ValueError("GUI execution requires --execution-environment, --environment-profile and --workspace")
            context = load_environment(args.execution_environment.absolute(),
                workspace=args.workspace.absolute(), profile=args.environment_profile)
            if args.action == "recover-stage":
                if not args.native_stage_asset_id:
                    raise ValueError("GUI stage recovery requires --native-stage-asset-id")
                result = recover_gui_stage(artifact_store=store,
                    native_stage_asset_id=args.native_stage_asset_id, context=context)
            elif args.action == "prepare":
                if not args.run_id or args.baseline_run is None:
                    raise ValueError("GUI preparation requires --run-id and --baseline-run")
                result = prepare_gui_replay(context=context, artifact_store=store,
                    run_id=args.run_id, baseline_run=args.baseline_run,
                    repeat_fly_count=args.repeat_fly_count)
            else:
                if not args.run_id or args.replay_run is None:
                    raise ValueError("GUI finalization requires --replay-run and a new --run-id")
                result = finalize_gui_replay(context=context, artifact_store=store,
                    replay_run=args.replay_run, run_id=args.run_id,
                    manual_gui_confirmed=args.manual_gui_confirmed)
        print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2, default=str))
        return 0 if result.get("status", "success") == "success" else 2
    except Exception as failure:
        for note in getattr(failure, "__notes__", ()):
            print(note, file=sys.stderr)
        print(f"IP_GUI_REPLAY_ERROR={type(failure).__name__}: {failure}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
