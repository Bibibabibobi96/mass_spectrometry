"""Store-managed paired OA finite-pulse preparation, native execution and comparison."""
from __future__ import annotations

import argparse
from contextlib import ExitStack
from functools import partial
from importlib.resources import files
import json
from pathlib import Path
from typing import Any, Mapping, Sequence

from msplatform.execution.context import ExecutionContext
from msplatform.execution.inputs import freeze_file
from msplatform.execution.owner import recover_managed_native_store_stage, run_managed_stage, standalone_native_store
from msplatform.execution.retention import classify_file
from msplatform.execution.run_session import RunSession
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import file_record

MODE = "paired_accelerator_pulse"
OPERATION_ID = "paired_pulse_controller"
_RETENTION_REASON = (
    "Recorded OA finite pulse; preserve original sources, shared fields, raw particle "
    "solutions and negative evidence; no numerical or Formal qualification."
)


def _completion_policy():
    from msplatform.backends.simion import native_completion
    return native_completion


def _read(path: Path) -> dict[str, Any]:
    value = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"Paired pulse record must be a JSON object: {path}")
    return value


def _controller_path() -> Path:
    return (Path(str(files("msplatform.workflows"))) / "resources/paired_accelerator_pulse_controller.ps1").resolve(strict=True)


def _budget(path: Path, committed_new_bytes: int) -> dict[str, Any]:
    budget = _read(path)
    limits = budget.get("limits")
    hosts = budget.get("host_budgets")
    required = {
        "wall_clock_seconds", "transient_run_directory_bytes", "process_tree_working_set_bytes",
        "minimum_system_available_memory_bytes", "compact_final_retained_bytes",
    }
    if (budget.get("committed_new_bytes") != committed_new_bytes
            or not isinstance(limits, dict) or not required <= set(limits)
            or any(type(limits[name]) is not int or limits[name] <= 0 for name in required)
            or not isinstance(hosts, dict) or not {"simion_flight", "comsol"} <= set(hosts)):
        raise ValueError("Paired pulse execution budget differs from the explicit Store commitment")
    return budget


def _declare_payload(session: RunSession) -> list[Path]:
    for path in session.artifact_run_dir.rglob("*"):
        if path.is_file() and path.name != "run_manifest.json" and str(path) not in session.file_roles:
            session.declare_file(path, classify_file(path))
    config = _read(session.run_config)
    inputs = set()
    from msplatform.io.manifest_records import record_path
    for value in config.get("inputs", {}).values():
        if isinstance(value, Mapping) and "path" in value:
            inputs.add(record_path(value, base_dir=session.artifact_run_dir))
        elif isinstance(value, str):
            path = Path(value)
            inputs.add(path.resolve() if path.is_absolute() else (session.artifact_run_dir / path).resolve())
    return [path for path in session.artifact_run_dir.rglob("*")
            if path.is_file() and path.name not in {"run_config.json", "run_manifest.json"}
            and path.resolve() not in inputs]


def _execute(session: RunSession, *, request_path: Path, request_record: Mapping[str, Any],
             controller_record: Mapping[str, Any], repository_root: Path, dry_run: bool,
             solver_authorized: bool, execution_budget_path: Path | None,
             execution_budget_record: Mapping[str, Any] | None,
             predecessor_manifest: Path | None, predecessor_record: Mapping[str, Any] | None,
             simion_exe: Path | None, committed_new_bytes: int) -> dict[str, Any]:
    try:
        frozen_request = freeze_file(request_path, session.input_dir / "store_request.json",
                                     retention_role="required_evidence")
        if any(frozen_request[name] != request_record[name] for name in ("bytes", "sha256")):
            raise ValueError("Frozen paired pulse request differs from its admitted source")
        session.add_input("paired_pulse_request", frozen_request)
        controller_path = Path(controller_record["path"])
        frozen_controller = freeze_file(controller_path, session.input_dir / "store_controller.ps1",
                                        retention_role="required_evidence")
        if any(frozen_controller[name] != controller_record[name] for name in ("bytes", "sha256")):
            raise ValueError("Frozen paired pulse controller differs from its admitted source")
        session.add_input("paired_pulse_controller", frozen_controller)
        arguments = ["-NoLogo", "-NoProfile", "-NonInteractive", "-File", str(controller_path),
                     "-Request", str(request_path), "-RunId", session.run_id,
                     "-Python", str(session.context.python_executable), "-RepoRoot", str(repository_root)]
        immutable = [request_record, controller_record]
        if dry_run:
            arguments.append("-DryRun")
        else:
            arguments.extend(("-SolverAuthorized", "-ExecutionBudgetPath", str(execution_budget_path)))
            immutable.append(execution_budget_record)
        if predecessor_manifest is not None:
            arguments.extend(("-PredecessorManifest", str(predecessor_manifest)))
            immutable.append(predecessor_record)
        if simion_exe is not None:
            arguments.extend(("-SimionExe", str(simion_exe)))
        session.run_process(OPERATION_ID, executable=session.context.powershell_executable,
            arguments=arguments, role="GATE" if dry_run else "SIMION",
            stage="prepare" if dry_run else "paired_pulse",
            limits={"transient_run_directory_bytes": committed_new_bytes},
            immutable_input_records=immutable)
        summary_path = session.result_dir / "paired_pulse_summary.json"
        completion_path = session.result_dir / "paired_pulse_native_completion.json"
        summary = _read(summary_path)
        expected = "preparation_only" if dry_run else "diagnostic_only"
        if (summary.get("schema_version") != 1 or summary.get("role") != "paired_accelerator_pulse_summary"
                or summary.get("execution_status") != "completed" or summary.get("data_validity") != "valid"
                or summary.get("scientific_result") != expected or summary.get("dry_run") is not dry_run):
            raise ValueError("Paired pulse controller did not publish its scientific success summary")
        completion = _read(completion_path)
        if set(completion) != {"operations", "resource_releases"}:
            raise ValueError("Paired pulse native completion evidence differs")
        outputs = _declare_payload(session)
        return dict(status="success", summary=summary, output_paths=outputs,
            required_output_paths=[summary_path, completion_path],
            retention_preserve_paths=[], manifest_extra_fields={})
    except BaseException as failure:
        try:
            failure.failure_output_paths = _declare_payload(session)
            summary_path = session.result_dir / "paired_pulse_summary.json"
            if summary_path.is_file():
                summary = _read(summary_path)
                if summary.get("failure_reason"):
                    failure.add_note("Paired pulse scientific failure: " + str(summary["failure_reason"]))
        except BaseException as secondary:
            failure.add_note(f"Paired pulse failure evidence selection failed: {secondary!r}")
        raise


def _annotate_failure(failure: BaseException, scope: Mapping[str, Any] | None) -> None:
    if scope is None:
        return
    failure.add_note("Paired pulse Store run_id: " + str(scope["parent_run_id"]))
    for asset_id in scope["produced"]:
        failure.add_note("Paired pulse native stage asset_id: " + str(asset_id))


def run_paired_pulse_comparison(context: ExecutionContext, *, artifact_store: Any,
        request_path: Path, run_id: str, committed_new_bytes: int, dry_run: bool = False,
        solver_authorized: bool = False, execution_budget_path: Path | None = None,
        predecessor_manifest: Path | None = None, simion_exe: Path | None = None,
        repository_root: Path | None = None) -> dict[str, Any]:
    """Run the paired pulse workflow under one explicit ArtifactStore reservation.

    The request, optional predecessor and execution budget remain byte guarded.
    Native execution requires explicit authorization and a matching positive budget.
    The returned mapping identifies the Store parent and native stage assets.
    """
    if type(committed_new_bytes) is not int or committed_new_bytes <= 0:
        raise ValueError("Paired pulse requires a positive Store budget")
    if type(dry_run) is not bool or type(solver_authorized) is not bool:
        raise ValueError("Paired pulse dry-run and native authorization must be boolean")
    if not dry_run and (not solver_authorized or execution_budget_path is None):
        raise ValueError("Native paired pulse execution requires SolverAuthorized and an explicit ExecutionBudgetPath")
    request_path = Path(request_path).resolve(strict=True)
    request_record = file_record(request_path, "required_evidence")
    execution_budget_path = (Path(execution_budget_path).resolve(strict=True)
                             if not dry_run and execution_budget_path is not None else None)
    execution_budget_record = (file_record(execution_budget_path, "required_evidence")
                               if execution_budget_path is not None else None)
    predecessor_manifest = Path(predecessor_manifest).resolve(strict=True) if predecessor_manifest else None
    predecessor_record = file_record(predecessor_manifest, "required_evidence") if predecessor_manifest else None
    repository_root = Path(repository_root or context.workspace).resolve()
    selected_simion = Path(simion_exe).resolve(strict=True) if simion_exe else None
    controller_record = file_record(_controller_path(), "required_evidence")
    commitment = [request_record, controller_record,
                  *([execution_budget_record] if execution_budget_record else []),
                  *([predecessor_record] if predecessor_record else [])]
    retention = {"policy_version": 1, "class": "solver_review", "reason": _RETENTION_REASON}
    scope = None
    with ExitStack() as guards:
        for record in commitment:
            path = Path(record["path"])
            guards.enter_context(guarded_file_identity(path, expected_bytes=record["bytes"],
                                                       expected_sha256=record["sha256"]))
        if execution_budget_path is not None:
            _budget(execution_budget_path, committed_new_bytes)
        try:
            with standalone_native_store(artifact_store, task_key="paired-pulse:" + run_id,
                                         budget=committed_new_bytes) as scope:
                try:
                    result = run_managed_stage(context, artifact_store=artifact_store,
                        descriptor=dict(project="instrument_assembly", mode=MODE,
                                        software=["Python 3.11", "PowerShell 7"] if dry_run else
                                                 ["SIMION 2020", "COMSOL 6.4", "MATLAB R2025b", "Python 3.11", "PowerShell 7"]),
                        run_id=run_id,
                        payload=dict(workflow=MODE, request=str(request_path), dry_run=dry_run,
                                     predecessor_manifest=str(predecessor_manifest) if predecessor_manifest else None),
                        committed_new_bytes=committed_new_bytes, commitment_inputs=commitment,
                        retention=retention, expected_operation_ids=(OPERATION_ID,), operation_dependencies={},
                        action=partial(_execute, request_path=request_path, request_record=request_record,
                            controller_record=controller_record, repository_root=repository_root, dry_run=dry_run,
                            solver_authorized=solver_authorized, execution_budget_path=execution_budget_path,
                            execution_budget_record=execution_budget_record,
                            predecessor_manifest=predecessor_manifest, predecessor_record=predecessor_record,
                            simion_exe=selected_simion,
                            committed_new_bytes=committed_new_bytes),
                        action_record=file_record(Path(__file__).resolve(), "required_evidence"),
                        completion_api=_completion_policy, use_short_execution_path=True)
                    scope["reported_status"] = result["status"]
                except BaseException as failure:
                    scope["reported_status"] = "failed"
                    _annotate_failure(failure, scope)
                    raise
        except BaseException as failure:
            _annotate_failure(failure, scope)
            raise
        return dict(result, run_id=run_id, store_run_id=scope["parent_run_id"],
                    store_run_path=str(scope["published_path"]), native_stage_asset_ids=list(scope["produced"]))


def recover_paired_pulse_stage(*, artifact_store: Any, native_stage_asset_id: str,
                               context: ExecutionContext) -> dict[str, Any]:
    """Recover exactly one stopped paired-pulse stage without invoking science."""
    if not isinstance(native_stage_asset_id, str) or not native_stage_asset_id.strip():
        raise ValueError("Paired pulse recovery requires an exact native stage asset ID")
    stage = artifact_store.asset_status(native_stage_asset_id)
    runs = Path(stage["path"]) / "runs"
    candidates = list(runs.iterdir()) if runs.is_dir() else []
    if len(candidates) != 1 or not candidates[0].is_dir():
        raise ValueError("Paired pulse stage recovery requires one terminal run")
    manifest = _read(candidates[0] / "run_manifest.json")
    if (manifest.get("role") != "simulation_run_manifest" or manifest.get("project") != "instrument_assembly"
            or manifest.get("mode") != MODE or manifest.get("run_id") != candidates[0].name):
        raise ValueError("Recovery stage is not a paired pulse run")
    recovered = recover_managed_native_store_stage(artifact_store, native_stage_asset_id, context=context)
    return dict(role="paired_pulse_native_stage_recovery", native_stage_asset_id=native_stage_asset_id,
                recovered=recovered, stage=artifact_store.asset_status(native_stage_asset_id))


def recover_paired_pulse_publication(*, artifact_store: Any, store_run_id: str) -> dict[str, Any]:
    """Replay exactly one stopped paired-pulse Store parent publication."""
    if not isinstance(store_run_id, str) or not store_run_id.strip():
        raise ValueError("Paired pulse publication recovery requires an exact Store run ID")
    recovered = artifact_store.recover_run_publication(store_run_id)
    return dict(role="paired_pulse_store_publication_recovery", store_run_id=store_run_id,
                recovered=recovered, run_path=str(artifact_store.inspect_run(store_run_id)))


def _context(args: argparse.Namespace) -> ExecutionContext:
    from msplatform.execution.resources import resource_path
    return ExecutionContext(workspace=Path(args.workspace).absolute(),
        python_executable=Path(args.python_exe).absolute(),
        powershell_executable=Path(args.powershell_exe).absolute(),
        tools={"simion": Path(args.simion_exe).absolute()},
        host_state_path=Path(args.host_state_path).absolute(),
        policy_path=Path(args.policy_path).absolute() if args.policy_path else resource_path("host_resource_policy.json"),
        execution_root=Path(args.execution_root).absolute())


def _write_result(path: Path | None, result: Mapping[str, Any]) -> None:
    rendered = json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2, default=str) + "\n"
    if path is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(rendered, encoding="utf-8", newline="\n")
    print(rendered, end="")


def main(argv: Sequence[str] | None = None) -> int:
    """Run or recover paired pulse without selecting the generic continuous tracer."""
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    run = commands.add_parser("run")
    run.add_argument("--request", type=Path, required=True)
    run.add_argument("--run-id", required=True)
    run.add_argument("--committed-new-bytes", type=int, required=True)
    run.add_argument("--dry-run", action="store_true")
    run.add_argument("--solver-authorized", action="store_true")
    run.add_argument("--execution-budget", type=Path)
    run.add_argument("--predecessor-manifest", type=Path)
    run.add_argument("--repository-root", type=Path)
    run.add_argument("--output", type=Path)
    for command in (run, commands.add_parser("recover-stage")):
        command.add_argument("--workspace", required=True)
        command.add_argument("--python-exe", required=True)
        command.add_argument("--powershell-exe", required=True)
        command.add_argument("--simion-exe", required=True)
        command.add_argument("--host-state-path", required=True)
        command.add_argument("--policy-path")
        command.add_argument("--execution-root", required=True)
        command.add_argument("--artifact-root", type=Path, required=True)
    recover_stage = commands.choices["recover-stage"]
    recover_stage.add_argument("--native-stage-asset-id", required=True)
    recover_stage.add_argument("--output", type=Path)
    recover_publication = commands.add_parser("recover-publication")
    recover_publication.add_argument("--artifact-root", type=Path, required=True)
    recover_publication.add_argument("--store-run-id", required=True)
    recover_publication.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    from msplatform.storage import ArtifactStore
    store = ArtifactStore(args.artifact_root.absolute())
    try:
        if args.action == "run":
            result = run_paired_pulse_comparison(context=_context(args), artifact_store=store,
                request_path=args.request, run_id=args.run_id, committed_new_bytes=args.committed_new_bytes,
                dry_run=args.dry_run, solver_authorized=args.solver_authorized,
                execution_budget_path=args.execution_budget, predecessor_manifest=args.predecessor_manifest,
                simion_exe=Path(args.simion_exe), repository_root=args.repository_root)
        elif args.action == "recover-stage":
            result = recover_paired_pulse_stage(artifact_store=store,
                native_stage_asset_id=args.native_stage_asset_id, context=_context(args))
        else:
            result = recover_paired_pulse_publication(artifact_store=store, store_run_id=args.store_run_id)
    except BaseException as failure:
        if args.output is not None:
            notes = list(getattr(failure, "__notes__", ()))
            error_result = dict(status="failed", error=dict(type=type(failure).__name__,
                message=str(failure), notes=notes))
            if args.action == "run":
                error_result["run_id"] = args.run_id
                store_note = next((note for note in notes if note.startswith("Paired pulse Store run_id: ")), None)
                assets = [note.rsplit(": ", 1)[1] for note in notes
                          if note.startswith("Paired pulse native stage asset_id: ")]
                if store_note is not None:
                    error_result["store_run_id"] = store_note.rsplit(": ", 1)[1]
                if assets:
                    error_result["native_stage_asset_ids"] = assets
                    stage = store.asset_status(assets[0])
                    run_directory = Path(stage["path"]) / "runs" / args.run_id
                    error_result["run_directory"] = str(run_directory)
                    manifest = run_directory / "run_manifest.json"
                    if manifest.is_file():
                        error_result["manifest"] = {"path": str(manifest)}
            _write_result(args.output, error_result)
        raise
    _write_result(args.output, result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
