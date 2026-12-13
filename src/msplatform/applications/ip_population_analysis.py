"""Read frozen IP observations and publish independently owned population evidence."""
from __future__ import annotations

import csv
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from msplatform.contracts.machine_contracts import load_json
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.execution.native_source_guard import guard_store_manifests
from msplatform.io.manifest_records import (
    file_record, guarded_input_records, record_path, validate_file_record, verify_record,
)
from msplatform.results.ip_source import frozen_release_states
from msplatform.results.ip_continuation import (
    current_ip_sample_record, native_data_directory, open_ip_population_events,
    read_ip_json_object as _read, require_bound_input as _bound_input,
)
from msplatform.results.ip_particle_state import write_particle_state
from msplatform.components.ion_processor.population_analysis import analyze_population
from msplatform.components.ion_processor.observation_contracts import validate_source_profile


@contextmanager
def _native_population_field_source(run: Path):
    """Select the field authority advertised by this run, not by file presence."""
    from msplatform.results.ip_continuation import continuation_protection_paths
    from msplatform.results.ip_field_diagnostics import OBSERVATION_NAME

    run = Path(run).resolve(strict=True)
    records = run / "inputs/partial_batch_replay"
    plan_path = records / "simion_whole_unit_replay_plan.json"
    selection_path = records / "field_source.json"
    config_path = run / "run_config.json"
    declared = _read(config_path).get("inputs", {}) if config_path.is_file() else {}
    plan_ref = declared.get("partial_batch_replay_plan")
    source_ref = declared.get("partial_field_source")
    if plan_ref is not None or plan_path.exists():
        if plan_ref != str(plan_path) or plan_path.resolve(strict=True) != plan_path:
            raise ValueError("IP field analysis requires its current declared replay plan")
        with guarded_input_records([file_record(plan_path, "required_evidence")]):
            plan = _read(plan_path)
            units = plan.get("units")
            if (type(plan.get("schema_version")) is not int or plan["schema_version"] != 2
                    or plan.get("role") != "simion_whole_unit_replay_plan"
                    or plan.get("status") != "ready" or not isinstance(units, list) or not units
                    or any(not isinstance(unit, dict) or unit.get("action") not in {"reuse", "replay"} for unit in units)):
                raise ValueError("IP field analysis replay plan differs")
            count = sum(unit["action"] == "replay" for unit in units)
            if (type(plan.get("replay_unit_count")) is not int or plan["replay_unit_count"] != count
                    or type(plan.get("reusable_unit_count")) is not int
                    or plan["reusable_unit_count"] != len(units) - count):
                raise ValueError("IP field analysis replay inventory differs")
            if count == 0:
                if source_ref != str(selection_path) or selection_path.resolve(strict=True) != selection_path:
                    raise ValueError("IP all-reuse field analysis requires its declared original observations")
                with guarded_input_records([file_record(selection_path, "required_evidence")]):
                    selected = _read(selection_path)
                    if (set(selected) != {"schema_version", "role", "owner_manifest", "receipt", "resolved_model"}
                            or type(selected.get("schema_version")) is not int or selected["schema_version"] != 1
                            or selected.get("role") != "ip_reused_field_observation_source"):
                        raise ValueError("IP all-reuse field analysis source differs")
                    owner_manifest = validate_file_record(selected["owner_manifest"], "IP selected field owner")
                    owner_path = Path(owner_manifest["path"])
                    predecessor = Path(plan["predecessor"]["run_dir"])
                    prior = predecessor / "run_manifest.json"
                    required_prior = {**file_record(prior, "required_evidence"), "sha256": plan["predecessor"]["manifest_sha256"]}
                    with guarded_input_records([required_prior]):
                        if owner_path.parent not in continuation_protection_paths(predecessor):
                            raise ValueError("IP field analysis owner is outside protected replay ancestry")
                        yield dict(observation_receipt=selected["receipt"], resolved_model=selected["resolved_model"],
                                   observation_owner=owner_path.parent, owner_manifest=owner_manifest)
                return
    if source_ref is not None or selection_path.exists():
        raise ValueError("IP field analysis cannot borrow observations when native batches execute")
    yield dict(observation_receipt=file_record(run / "results" / OBSERVATION_NAME, "required_evidence"),
               resolved_model=file_record(run / "inputs/resolved_model.json", "required_evidence"))


def analyze(run: Path, *, native_work: Path | None = None, output_directory: Path | None = None,
            analysis_code_inventory: dict | None = None) -> dict[str, Any]:
    """Analyze only the active writer's private authenticated observations."""
    sample = current_ip_sample_record(run) if (run / "inputs/diagnostics.json").is_file() else None
    return _analyze(run, output_directory=output_directory, sample_record=sample, native_work=native_work,
                    analysis_code_inventory=analysis_code_inventory)


def analyze_admitted_population(run: Path, *, output_directory: Path | None, sample_record: dict | None,
                                event_record: dict, force_records: dict | None = None) -> dict[str, Any]:
    """Analyze a stopped manual Fly under its own private analysis run."""
    run = run.resolve(strict=True)
    record = validate_file_record(event_record, "IP admitted manual event input")
    expected = run / "results/native_events.parquet"
    if record_path(record, base_dir=run) != expected or expected.resolve(strict=True) != expected:
        raise ValueError("IP admitted manual event input must be its exact private typed result")
    return _analyze(run, output_directory=output_directory, sample_record=sample_record,
                    admitted_event_record=dict(record, path=str(expected)), admitted_force_records=force_records)


def _analyze(run: Path, *, output_directory: Path | None, sample_record: dict | None,
             historical_sample_record: dict | None = None, native_work: Path | None = None,
             recorded_event_path: Path | None = None, admitted_event_record: dict | None = None,
             historical_recorded: bool = False, admitted_force_records: dict | None = None,
             analysis_code_inventory: dict | None = None) -> dict[str, Any]:
    """Apply the single population kernel to caller-admitted observations."""
    if sum(value is not None for value in (native_work, recorded_event_path, admitted_event_record)) > 1:
        raise ValueError("IP analysis requires one explicit event source")
    diagnostics = run / "inputs/diagnostics.json"
    if diagnostics.is_file():
        if (sample_record is None) == (historical_sample_record is None):
            raise ValueError("IP population diagnostics require one explicitly admitted sample source")
    output = None if output_directory is None else Path(output_directory).resolve()
    summary_path = run / "summary.json" if output is None else output / "summary.json"
    if output is not None:
        output.mkdir(parents=True, exist_ok=True)
    config = load_json(run/"inputs/resolved_model.json")
    if admitted_event_record is not None and "extraction_force_audit" in config:
        from msplatform.io.ip_force_observations import TABLES, require_force_observation_record
        if not isinstance(admitted_force_records, dict) or set(admitted_force_records) != set(TABLES):
            raise ValueError("IP manual analysis requires both admitted typed force tables")
        if output not in (None, run.resolve() / "results"):
            raise ValueError("IP manual force analysis must keep its canonical state in its admitted run")
        admitted_force_records = {
            table: require_force_observation_record(run, table, record) for table, record in admitted_force_records.items()
        }
    elif admitted_force_records is not None:
        raise ValueError("IP population analysis has undeclared manual force observations")
    validate_source_profile(config)
    source = config["source"]
    historical = ("injected_source" not in config and type(source.get("schema_version")) is int
                  and source["schema_version"] == 1 and source.get("role") == "repository_ion_release")
    sources = frozen_release_states(run,config,historical=historical)
    census = load_json(run/"inputs/upstream_mother_census.json") if "injected_source" in config else None
    if not sources:
        raw = []
    elif native_work is not None:
        raw = list(open_ip_population_events(run, native_work))
    elif admitted_event_record is not None:
        from msplatform.io.ip_native_events import read_native_events
        raw = list(read_native_events(admitted_event_record))
    elif recorded_event_path is not None:
        with recorded_event_path.open(encoding="utf-8", newline="") as stream:
            raw = list(csv.DictReader(stream))
    else:
        raise ValueError("IP live analysis requires its current private event input")
    rows,summary=analyze_population(config,sources,raw,upstream_census=census)
    if historical_recorded:
        # Only the new derivative declares its output format; the frozen source is not rewritten.
        from msplatform.results.ip_particle_state import FORMAT
        state_config = {**config, "particle_state_format": FORMAT}
    else:
        state_config = config
    state_path = write_particle_state(run, rows, state_config, output_directory=output)
    write_json_atomic(summary_path,summary,allow_nan=False)
    if not sources and "injected_source" in config:
        return summary
    if (run/"inputs/diagnostics.json").is_file():
        if historical_sample_record is not None:
            from msplatform.applications.ip_diagnostics import export_recorded_diagnostics
            export_recorded_diagnostics(run, output_directory=output, canonical_state=state_path,
                                        historical_sample_record=historical_sample_record)
        else:
            from msplatform.applications.ip_diagnostics import export_diagnostics
            export_diagnostics(run, output_directory=output, canonical_state=state_path,
                               sample_record=sample_record)
    if (run / "inputs/field_diagnostics.json").is_file():
        if native_work is not None:
            from msplatform.applications.ip_diagnostics import export_current_field_diagnostics
            with _native_population_field_source(run) as source:
                if analysis_code_inventory is None:
                    raise ValueError("IP native field analysis requires its sealed prepared code inventory")
                export_current_field_diagnostics(run, output_directory=output,
                                                 analysis_code_inventory=analysis_code_inventory, **source)
        elif admitted_event_record is None:
            from msplatform.applications.ip_diagnostics import export_field_diagnostics
            export_field_diagnostics(run, output_directory=output)
        # A manual population renderer never owns the separately sealed baseline field.
    if "extraction_force_audit" in config:
        force_output = None if output is None else output / "extraction_force_budget"
        if historical_recorded:
            from msplatform.applications.ip_diagnostics import export_force_budget
            export_force_budget(run, output_directory=force_output)
        else:
            from msplatform.applications.ip_diagnostics import export_current_force_budget
            from msplatform.results.ip_continuation import current_ip_force_records
            from msplatform.results.ip_particle_state import FORMAT

            force = admitted_force_records if admitted_event_record is not None else current_ip_force_records(run)
            export_current_force_budget(run, output_directory=force_output,
                config_record=file_record(run / "inputs/resolved_model.json", "required_evidence"),
                event_record={**file_record(state_path, "required_evidence"), "format": FORMAT},
                step_record=force["steps"], impulse_record=force["impulses"])
    return summary



def _bind_current_recorded_population(run, manifest):
    """Reuse the exact published current state and summary without deriving another copy."""
    from msplatform.results.ip_particle_state import FORMAT, read_particle_state

    run = Path(run).resolve(strict=True)
    records = dict(enumerate([manifest["run_config"], *manifest.get("inputs", {}).values(),
                              *manifest.get("outputs", [])]))

    def bound(relative):
        path = run / relative
        if path.resolve(strict=True) != path:
            raise ValueError("IP current recorded evidence is not its declared path")
        return {**_bound_input(records, run, path), "path": str(path)}

    model = bound("inputs/resolved_model.json")
    summary_record = bound("summary.json")
    state = {**bound("results/particle_state.parquet"), "format": FORMAT}
    with guarded_input_records((model, summary_record, state)):
        config = _read(Path(model["path"]))
        summary = _read(Path(summary_record["path"]))
        if config.get("particle_state_format") != FORMAT or summary.get("status") not in {"success", "failed"}:
            raise ValueError("IP current recorded population status or typed format differs")
        read_particle_state(Path(state["path"]), config=config)
    return config, summary, model, state, summary_record, bound


def _render_current_recorded_population(run, output, manifest, selected, *, store, account):
    """Render derivatives only, with the original immutable typed evidence."""
    config, _, model, state, _, bound = selected
    if "injected_source" in config and not config["source"]["particle_count"]:
        return
    if (run / "inputs/diagnostics.json").is_file():
        from msplatform.applications.ip_diagnostics import export_diagnostics

        bound("inputs/diagnostics.json")
        bound("results/batch_merge_receipt.json")
        sample = current_ip_sample_record(run)
        signed = bound(Path(sample["path"]).relative_to(run))
        if (sample["bytes"], sample["sha256"].upper()) != (signed["bytes"], signed["sha256"].upper()):
            raise ValueError("IP current sampled trajectory differs from its Store record")
        if "injected_source" in config:
            bound("inputs/upstream_mother_census.json")
            bound("inputs/injected_states.csv")
        if (run / "inputs/source_context.json").is_file():
            bound("inputs/source_context.json")
        export_diagnostics(run, output_directory=output, canonical_state=Path(state["path"]), sample_record=sample)
    if (run / "inputs/field_diagnostics.json").is_file():

        bound("inputs/field_diagnostics.json")
        for relative in ("inputs/partial_batch_replay/simion_whole_unit_replay_plan.json",
                         "inputs/partial_batch_replay/field_source.json", "inputs/source_context.json",
                         "inputs/code/src/msplatform/analysis/ip_field_diagnostics.py",
                         "inputs/code/src/msplatform/visualization/ip_field_diagnostics.py",
                         "inputs/code/src/msplatform/applications/ip_diagnostics.py"):
            if (run / relative).is_file():
                bound(relative)
        with _native_population_field_source(run) as source:
            if "owner_manifest" not in source:
                source["owner_manifest"] = manifest
            _render_verified_cold_field(store, account, run, output, source)
    if "extraction_force_audit" in config:
        from msplatform.applications.ip_diagnostics import export_current_force_budget
        from msplatform.results.ip_continuation import current_ip_force_records

        bound("results/batch_merge_receipt.json")
        force = current_ip_force_records(run)
        for record in force.values():
            signed = bound(Path(record["path"]).relative_to(run))
            if (record["bytes"], record["sha256"].upper()) != (signed["bytes"], signed["sha256"].upper()):
                raise ValueError("IP force observation differs from its Store record")
        export_current_force_budget(run, output_directory=output / "extraction_force_budget",
            config_record=model, event_record=state, step_record=force["steps"], impulse_record=force["impulses"])


def _render_verified_cold_field(store, account, run, output, authority):
    import sys

    from msplatform.applications.ip_field_derivative_worker import render_verified_derivative
    from msplatform.execution.process_observation import run_observed_process

    work = store.new_work()
    stopped = True

    def launch(arguments, _records):
        nonlocal stopped
        stopped = False
        try:
            completed, _ = run_observed_process(
                [sys.executable, *arguments], cwd=work,
                stdout=work / "renderer.stdout", stderr=work / "renderer.stderr",
            )
        except BaseException as failure:
            # This ordinary Python renderer has no solver or worker descendants.
            stopped = getattr(failure, "observed_process_exit_confirmed", False)
            raise
        stopped = True
        if completed.returncode:
            raise RuntimeError(f"IP cold field derivative exited with status {completed.returncode}")

    try:
        render_verified_derivative(run, output=output, work=work, launch=launch,
                                   account=lambda: account(work), **authority)
    finally:
        if stopped:
            store.discard_work(work)


def analyze_recorded_population(request, *, artifact_store, budget_bytes):
    """Publish a separate ordinary Store analysis, without replaying native steps."""
    from msplatform.results.ip_continuation import continuation_protection_paths
    from msplatform.inputs.ion_processor_records import IonProcessorRecordedAnalysisRequest
    from msplatform.execution.native_source_guard import registered_store_stage
    from msplatform.execution.owner import store_growth_accountant
    from msplatform.storage import ArtifactStore

    if not isinstance(request, IonProcessorRecordedAnalysisRequest):
        raise TypeError("IP recorded analysis requires a typed request")
    if not isinstance(artifact_store, ArtifactStore):
        raise TypeError("IP recorded analysis requires an explicit ArtifactStore")
    if type(budget_bytes) is not int or not 0 < budget_bytes <= 2**63-1:
        raise ValueError("budget_bytes must be a positive integer")
    record = validate_file_record(request.source_manifest, "IP recorded analysis source")
    source = record_path(record).resolve(strict=True)
    verify_record("IP recorded analysis manifest", record)
    if source.name != "run_manifest.json":
        raise ValueError("IP analysis requires an exact source manifest")
    with guard_store_manifests(artifact_store, [record]) as source_assets:
        manifest = _read(source)
        project = manifest.get("project")
        if (
            project not in {"ion_processor", "dual_pressure_rectilinear_ion_processor"}
            or manifest.get("mode") != "native_electrode_functional"
            or manifest.get("run_id") != source.parent.name
            or manifest.get("status") not in {"success", "failed"}
        ):
            raise ValueError("IP recorded source identity differs")
        roots = continuation_protection_paths(source.parent, historical=project != "ion_processor")
        if any(destination.is_relative_to(root) or root.is_relative_to(destination) for root in roots
               for destination in ((artifact_store.root/"work").resolve(), (artifact_store.root/"runs").resolve())):
            raise ValueError("IP recorded analysis Store output must be outside every immutable source")
        records = [
            file_record(root / "run_manifest.json", "required_evidence") for root in roots if root != source.parent
        ]
        with guard_store_manifests(artifact_store, records) as ancestor_assets:
            historical = project == "dual_pressure_rectilinear_ion_processor"
            if historical:
                historical_sample = _bind_historical_population_inputs(source.parent, roots)
            else:
                # A reference-only result can keep an original only in the same registered Store.
                for origin in (record, *records):
                    registered_store_stage(artifact_store, origin)
                current = _bind_current_recorded_population(source.parent, manifest)
            run_id, output = artifact_store.begin_run(scope="ion-processor", operation="population-analysis")
            with artifact_store.run_writer(run_id):
                try:
                    with artifact_store.reserve(budget_bytes) as reservation:
                        artifact_store.mark_running(run_id)
                        account = store_growth_accountant(artifact_store, reservation, budget_bytes, output)
                        if historical:
                            recorded_model = _read(source.parent / "inputs/resolved_model.json")
                            recorded_event_path = (native_data_directory(source.parent) / "events.csv"
                                                   if recorded_model["source"]["particle_count"] else None)
                            summary = _analyze(source.parent, output_directory=output, sample_record=None,
                                               historical_sample_record=historical_sample,
                                               recorded_event_path=recorded_event_path, historical_recorded=True)
                            state_file = output / "particle_state.parquet"
                            summary_file = output / "summary.json"
                        else:
                            _, summary, _, state_record, summary_record, _ = current
                            state_file = Path(state_record["path"])
                            summary_file = Path(summary_record["path"])
                            _render_current_recorded_population(source.parent, output, record, current,
                                                                store=artifact_store, account=account)
                        _relativize_recorded_analysis_outputs(output)
                        def produced(path):
                            return file_record(path, "required_evidence", recorded_path=path.relative_to(output).as_posix())
                        report = dict(schema_version=2 if historical else 3, kind="ip_recorded_analysis",
                            role="ion_processor_recorded_analysis",
                            source_manifest=record, source_execution_status=manifest["status"], scientific_status=summary["status"],
                            native_field_solve_count=0, native_fly_count=0,
                            summary=produced(summary_file) if historical else summary_record,
                            particle_state=produced(state_file) if historical else state_record,
                            diagnostics=produced(output/"diagnostics_summary.json") if (output/"diagnostics_summary.json").is_file() else None,
                            outputs=[produced(path) for path in sorted(output.rglob("*")) if path.is_file()])
                        write_json_atomic(output/"recorded_analysis.json", report, allow_nan=False)
                        account(output)
                        _, published = artifact_store.publish_run(output, run_id=run_id,
                            required_assets=tuple(sorted(set(source_assets)|set(ancestor_assets))))
                    return dict(status="success", scientific_status=summary["status"], store_run_id=run_id,
                        store_run_path=str(published), report=file_record(published/"recorded_analysis.json", "required_evidence"),
                        summary=file_record(published / summary_file.name, "required_evidence") if historical else summary_record,
                        particle_state=file_record(published / state_file.name, "required_evidence") if historical else state_record)
                except BaseException as failure:
                    state = artifact_store.run_status(run_id)["execution_status"]
                    if state == "running":
                        artifact_store.finish_run(run_id, "failed", reason=str(failure))
                    elif state == "queued":
                        artifact_store.set_queued_reason(run_id, str(failure))
                    failure.add_note("Store run_id: " + run_id)
                    raise



def _bind_historical_population_inputs(run, roots):
    """Bind frozen historical inputs to manifests already held by the source guard."""
    from msplatform.results.ip_continuation import native_data_directory, native_field_sample_path
    manifests = {root: _read(root/"run_manifest.json") for root in roots}
    def bound(path):
        path = path.resolve(strict=True)
        owners = [root for root in roots if path.is_relative_to(root)]
        if not owners:
            raise ValueError("IP analysis input escapes its explicit source ancestry: " + str(path))
        root = max(owners, key=lambda value: len(value.parts))
        manifest = manifests[root]
        return _bound_input(dict(enumerate([manifest["run_config"], *manifest.get("inputs", {}).values(),
                                    *manifest.get("outputs", [])])), root, path)
    bound(run/"inputs/resolved_model.json")
    config = _read(run/"inputs/resolved_model.json")
    for relative in ("inputs/simion_whole_unit_replay_plan.json", "inputs/partial_batch_replay/field_source.json"):
        if (run/relative).is_file():
            bound(run/relative)
    if config["source"]["particle_count"]:
        bound(native_data_directory(run)/"events.csv")
    if "injected_source" in config:
        bound(run/"inputs/upstream_mother_census.json")
        if config["source"]["particle_count"]:
            bound(run/"inputs/injected_states.csv")
        else:
            return None  # The existing empty-admission kernel produces no diagnostics.
    historical_sample = None
    if (run/"inputs/diagnostics.json").is_file():
        bound(run/"inputs/diagnostics.json")
        csv_path = native_data_directory(run) / "samples.csv"
        historical_sample = {**bound(csv_path), "path": str(csv_path.resolve(strict=True))}
    if (run/"inputs/field_diagnostics.json").is_file():
        bound(run/"inputs/field_diagnostics.json")
        bound(native_field_sample_path(run))
        frozen_producer = run/"inputs/code/src/msplatform/analysis/ip_field_diagnostics.py"
        if frozen_producer.is_file():
            bound(frozen_producer)
        frozen_visualization = run/'inputs/code/src/msplatform/visualization/ip_field_diagnostics.py'
        if frozen_visualization.is_file():
            bound(frozen_visualization)
        frozen_projection = run/'inputs/code/src/msplatform/applications/ip_diagnostics.py'
        if frozen_projection.is_file():
            bound(frozen_projection)
    if (run/"inputs/source_context.json").is_file() and any((run/"inputs"/(name+".json")).is_file()
                                                          for name in ("diagnostics", "field_diagnostics")):
        bound(run/"inputs/source_context.json")
    if "extraction_force_audit" in config:
        for name in ("extraction_steps.csv", "extraction_impulses.csv"):
            bound(native_data_directory(run)/name)
    return historical_sample



def _relativize_recorded_analysis_outputs(output):
    """Keep generated figure/state references valid after the ordinary Store move."""
    def relative(value):
        if isinstance(value, dict):
            return {key: relative(item) for key, item in value.items()}
        if isinstance(value, list):
            return [relative(item) for item in value]
        if isinstance(value, str):
            path = Path(value)
            if path.is_absolute() and path.is_relative_to(output):
                return path.relative_to(output).as_posix()
        return value
    for path in output.rglob("*.json"):
        document = _read(path)
        changed = relative(document)
        if changed != document:
            write_json_atomic(path, changed, allow_nan=False)



@contextmanager
def _open_native_analysis_code_inventory(run, path, expected_sha):
    from msplatform.io.strict_json import load_json_object
    root = Path(run).resolve(strict=True)
    target = root / "inputs/analysis_code_inventory.json"
    if path != target or path.resolve(strict=True) != target:
        raise ValueError("IP analysis requires its own prepared code inventory")
    digest = str(expected_sha).upper()
    if len(digest) != 64 or any(char not in "0123456789ABCDEF" for char in digest):
        raise ValueError("IP analysis preparation digest differs")
    inventory = {**file_record(path, "required_evidence"), "sha256": digest}
    with guarded_input_records([inventory]):
        package = load_json_object(path)
        if Path(package["code_root"]) != root / "inputs/code":
            raise ValueError("IP analysis code root differs from its exact prepared run")
        yield package
def main(argv=None) -> None:
    """Private prepared-run worker; preserve measured output and failure exit status."""
    import argparse
    import json

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True, type=Path)
    parser.add_argument("--native-event-work", required=True, type=Path)
    parser.add_argument("--analysis-code-inventory", required=True, type=Path)
    parser.add_argument("--analysis-code-sha256", required=True)
    args = parser.parse_args(argv)
    with _open_native_analysis_code_inventory(args.run, args.analysis_code_inventory, args.analysis_code_sha256) as package:
        result = analyze(args.run, native_work=args.native_event_work, analysis_code_inventory=package)
    print(json.dumps(result))
    if result["status"] != "success":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
