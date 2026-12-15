"""Compare or reanalyse explicitly selected recorded RF results without new flights."""
from __future__ import annotations

from contextlib import ExitStack
from functools import partial
from importlib.resources import files
from pathlib import Path

from msplatform.contracts.artifact_naming import validate_run_id
from msplatform.execution.capacity_policy import capture_capacity_policy
from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.execution.native_source_guard import guard_historical_run
from msplatform.execution.owner import run_managed_stage, standalone_native_store
from msplatform.applications.rf_transport import (
    _RF_WORKER_SUPPORT, _execute_worker, _json, _worker_paths, _limits_from_budget, _limits_from_interface,
)
from msplatform.io.manifest_records import file_record, guarded_input_records, require_completed_terminal_publication


def _selected_run(path: Path) -> str:
    if not isinstance(path, Path):
        raise TypeError("RF analysis source requires an explicit manifest Path")
    require_completed_terminal_publication(path)
    manifest = _json(path)
    if manifest.get("role") != "simulation_run_manifest" or manifest.get("project") != "rf_multipole_ion_optics":
        raise ValueError("RF analysis source manifest identity differs")
    source_id = manifest.get("run_id")
    if not isinstance(source_id, str) or not source_id.strip() or Path(source_id).name != source_id:
        raise ValueError("RF analysis source run identity differs")
    return source_id


def _analyse(script_name, action, mode, options, *, context, artifact_store, run_id,
             limits, retention, source_mode=None, stopped_receipt=None):
    validate_run_id(run_id)
    options = dict(options)
    recorded_interface = action == "rf_recorded_interface_analysis"
    configuration_role = ("rf_comsol_interface_postprocess_run_config" if recorded_interface
                          else "multipole_finite_comsol_analysis_config")
    options.update(RunId=run_id, PythonExe=context.python_executable, ArtifactRootPath=artifact_store.root)
    if recorded_interface:
        options["WorkspaceRoot"] = context.workspace
    commitments = [file_record(Path(__file__).resolve(), "required_evidence")]
    commitments.extend(file_record(path, "required_evidence") for path in
        (options.get("EngineeringBudgetPath"), options.get("LimitsPath")) if path is not None)
    paths = _worker_paths(options)
    paths.append(Path(__file__).resolve())
    package = files("msplatform")
    script = Path(str(package.joinpath("applications/resources", script_name))).resolve(strict=True)
    dependencies = (_RF_WORKER_SUPPORT,)
    if recorded_interface:
        dependencies += ('adapters/comsol/launcher/rf_interface_task.ps1',
                         'applications/resources/rf_comsol_numerics.ps1')
    for relative in dependencies:
        source = Path(str(package.joinpath(relative))).resolve(strict=True)
        commitments.append(file_record(source, "required_evidence"))
        paths.append(source)
    with ExitStack() as guards:
        parent = options.get("ParentManifestPath")
        if parent is not None and stopped_receipt is not None and not parent.resolve().is_relative_to(artifact_store.root/"assets/native_stage"):
            guards.enter_context(guard_historical_run(file_record(parent, "required_evidence"),
                expected_project="rf_multipole_ion_optics", expected_mode=source_mode,
                stopped_receipt_record=file_record(stopped_receipt, "required_evidence")))
        authorized = limits["transient_run_directory_bytes"]
        compact = limits.get("compact_final_retained_bytes")
        # This is only a lower bound: the worker still computes and authenticates
        # the complete forecast from the selected producer and original budget.
        refusal_only = (not recorded_interface and type(authorized) is int and type(compact) is int
                        and 0 <= authorized < compact)
        recorded_options = {name: str(value) if isinstance(value, Path) else value
                            for name, value in options.items() if value is not None}
        payload = {"calculation": action, "arguments": recorded_options}

        def dispatch():
            return run_managed_stage(context, artifact_store=artifact_store,
                descriptor={"project": "rf_multipole_ion_optics", "mode": mode, "software": ["Python 3.11"]},
                run_id=run_id, payload=payload,
                committed_new_bytes=authorized, commitment_inputs=commitments,
                retention=retention, expected_operation_ids=(), operation_dependencies={},
                action=partial(_execute_worker, script=script, arguments=options, run_id=run_id, input_paths=paths,
                               configuration_role=configuration_role,
                               refusal_budget=(authorized, compact) if refusal_only else None),
                action_record=file_record(Path(_execute_worker.__code__.co_filename).resolve(), "required_evidence"),
                expected_relative_paths=("inputs/store_worker_request.json", "results/store_worker_completion.json"),
                use_short_execution_path=True, completion_api=no_particle_batch_completion_api)

        if not refusal_only:
            return dispatch()

        # An authorized scientific budget below its own compact result allowance
        # cannot fund even the managed owner's error evidence. Do not treat the
        # separate owner reservation as permission to produce scientific output.
        policy = capture_capacity_policy(context.capacity_policy_path)
        evidence_bytes = policy["snapshot"]["light_evidence_budget_bytes"]
        if type(evidence_bytes) is not int or evidence_bytes <= 0:
            raise ValueError("RF analysis refusal requires a positive integer owner evidence budget")
        policy_source = policy["source_record"]
        commitments.append(policy_source)
        paths.append(Path(policy_source["path"]))
        payload["refusal_closeout"] = {"reserved_owner_evidence_bytes": evidence_bytes,
                                       "capacity_policy_source": policy_source}
        with guarded_input_records([policy_source]), standalone_native_store(artifact_store,
                task_key="standalone:" + run_id, budget=evidence_bytes) as scope:
            result = dispatch()
            if result["status"] != "failed":
                raise ValueError("RF analysis refusal cannot publish a successful Store result")
            scope["reported_status"] = result["status"]
        return dict(result, store_run_id=scope["parent_run_id"], store_run_path=None)



def compare_rf_cross_solver(mode, comsol_manifest: Path, simion_manifest: Path, *, context, artifact_store,
                            run_id, particle_table: Path | None = None, frequency_hz=None, phase_rad=0.0):
    from msplatform.applications.rf_cross_solver import execute_cross_solver

    return execute_cross_solver(mode, comsol_manifest, simion_manifest, context=context,
        artifact_store=artifact_store, run_id=run_id, particle_table=particle_table,
        frequency_hz=frequency_hz, phase_rad=phase_rad)


def reanalyze_finite_transport(parent_manifest: Path, budget: Path, *, context, artifact_store,
                              run_id, reextract_from_model=False):
    if type(reextract_from_model) is not bool:
        raise TypeError("reextract_from_model must be an explicit boolean")
    _selected_run(parent_manifest)
    options = dict(AnalyzeOnly=True, ParentManifestPath=parent_manifest, EngineeringBudgetPath=budget,
                   ReextractFromModel=reextract_from_model)
    limits = _limits_from_budget(options, "comsol")
    mode = "finite_comsol_analysis" if reextract_from_model else "resolved_design_transport"
    return _analyse("run_finite_3d_transport.ps1", "rf_recorded_finite_analysis", mode,
        options, context=context, artifact_store=artifact_store, run_id=run_id, limits=limits,
        retention=dict(policy_version=1, **{"class": "compact"}, reason=None))


def reanalyze_interface_transport(parent_manifest: Path, limits: Path, *, context, artifact_store,
                                 run_id, stopped_receipt: Path | None = None):
    _selected_run(parent_manifest)
    options = dict(AnalyzeOnly=True, ParentManifestPath=parent_manifest, LimitsPath=limits, StoppedReceiptPath=stopped_receipt)
    selected_limits = _limits_from_interface(options)
    return _analyse("rf_interface_comsol_stage.ps1", "rf_recorded_interface_analysis", "transport_interface_postprocess",
        options, context=context, artifact_store=artifact_store, run_id=run_id, limits=selected_limits,
        retention=dict(policy_version=1, **{"class": "compact"}, reason=None),
        source_mode="transport_interface_readiness", stopped_receipt=stopped_receipt)


def read_recorded_tables(events: Path, primary: Path, control: Path, *, recorded_csv: bool = False) -> tuple[list[dict], ...]:
    from msplatform.io.rf_transport_observations import read_states
    from msplatform.results.rf_transport import read_rf_transport_rows

    if type(recorded_csv) is not bool:
        raise TypeError("recorded CSV selection must be explicit")
    suffixes = {path.suffix for path in (events, primary, control)}
    if not recorded_csv and suffixes == {".parquet"}:
        from msplatform.io.comsol_finite_observations import read_events
        return list(read_events(events)), list(read_states(primary)), list(read_states(control))
    if recorded_csv and suffixes == {".csv"}:
        return tuple(read_rf_transport_rows(path) for path in (events, primary, control))
    raise ValueError("RF transport metrics require one consistent complete table format: current Parquet or explicitly recorded CSV")


def _finite_comsol_metrics_main() -> None:
    """Read the selected finite COMSOL worker inputs and publish its metrics view."""
    import argparse
    import json
    from msplatform.components.rf_multipole.transport_metrics import derive
    from msplatform.io.rf_transport_source import read_bound_rf_transport_source

    parser = argparse.ArgumentParser(description="Internal finite COMSOL transport metrics worker.")
    parser.add_argument("--particle-source", type=Path, required=True)
    parser.add_argument("--particle-source-metadata", type=Path, required=True)
    parser.add_argument("--events", type=Path, required=True)
    parser.add_argument("--primary-state", type=Path, required=True)
    parser.add_argument("--control-state", type=Path, required=True)
    parser.add_argument("--resolved-design", type=Path, required=True)
    parser.add_argument("--numerics", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--recorded-csv", action="store_true")
    args = parser.parse_args()
    metadata = json.loads(args.particle_source_metadata.read_text(encoding="utf-8-sig"))
    result = derive(
        *read_recorded_tables(args.events, args.primary_state, args.control_state, recorded_csv=args.recorded_csv),
        json.loads(args.resolved_design.read_text(encoding="utf-8-sig")),
        json.loads(args.numerics.read_text(encoding="utf-8-sig")),
        particle_source=read_bound_rf_transport_source(args.particle_source, metadata),
        source_metadata=metadata,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    _finite_comsol_metrics_main()
