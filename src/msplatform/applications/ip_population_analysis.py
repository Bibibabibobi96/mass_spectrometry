"""Read frozen IP observations and publish independently owned population evidence."""
from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

from msplatform.contracts.machine_contracts import load_json
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.execution.native_source_guard import guard_store_manifests
from msplatform.io.manifest_records import file_record, record_path, verify_record, validate_file_record
from msplatform.results.ip_source import frozen_release_states
from msplatform.results.ip_continuation import (
    native_data_directory, read_ip_json_object as _read, require_bound_input as _bound_input,
)
from msplatform.results.ip_particle_state import write_particle_state
from msplatform.components.ion_processor.population_analysis import analyze_population
from msplatform.components.ion_processor.observation_contracts import validate_source_profile


def analyze(run: Path, *, output_directory: Path | None = None) -> dict[str, Any]:
    """Apply the component's single population kernel and existing recorded diagnostics."""
    output = None if output_directory is None else Path(output_directory).resolve()
    summary_path = run / "summary.json" if output is None else output / "summary.json"
    if output is not None:
        output.mkdir(parents=True, exist_ok=True)
    config = load_json(run/"inputs/resolved_model.json")
    validate_source_profile(config)
    source = config["source"]
    historical = ("injected_source" not in config and type(source.get("schema_version")) is int
                  and source["schema_version"] == 1 and source.get("role") == "repository_ion_release")
    sources = frozen_release_states(run,config,historical=historical)
    census = load_json(run/"inputs/upstream_mother_census.json") if "injected_source" in config else None
    if sources:
        with (native_data_directory(run)/"events.csv").open(encoding="utf-8",newline="") as stream:
            raw=list(csv.DictReader(stream))
    else:
        raw=[]
    rows,summary=analyze_population(config,sources,raw,upstream_census=census)
    state_path=write_particle_state(run,rows,config,output_directory=output)
    write_json_atomic(summary_path,summary,allow_nan=False)
    if not sources and "injected_source" in config:
        return summary
    if (run/"inputs/diagnostics.json").is_file():
        from msplatform.applications.ip_diagnostics import export_diagnostics
        export_diagnostics(run,output_directory=output,canonical_state=state_path)
    if (run/"inputs/field_diagnostics.json").is_file():
        from msplatform.applications.ip_diagnostics import export_field_diagnostics
        export_field_diagnostics(run,output_directory=output)
    if "extraction_force_audit" in config:
        from msplatform.applications.ip_diagnostics import export_force_budget
        export_force_budget(run,output_directory=None if output is None else output/"extraction_force_budget")
    return summary



def analyze_recorded_population(request, *, artifact_store, budget_bytes):
    """Publish a separate ordinary Store analysis, without replaying native steps."""
    from msplatform.results.ip_continuation import continuation_protection_paths
    from msplatform.inputs.ion_processor_records import IonProcessorRecordedAnalysisRequest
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
            _validate_recorded_analysis_inputs(source.parent, roots)
            run_id, output = artifact_store.begin_run()
            with artifact_store.run_writer(run_id):
                try:
                    with artifact_store.reserve(budget_bytes) as reservation:
                        artifact_store.mark_running(run_id)
                        account = store_growth_accountant(artifact_store, reservation, budget_bytes, output)
                        summary = analyze(source.parent, output_directory=output)
                        _relativize_recorded_analysis_outputs(output)
                        def produced(path):
                            return file_record(path, "required_evidence", recorded_path=path.relative_to(output).as_posix())
                        report = dict(schema_version=2, kind="ip_recorded_analysis", role="ion_processor_recorded_analysis",
                            source_manifest=record, source_execution_status=manifest["status"], scientific_status=summary["status"],
                            native_field_solve_count=0, native_fly_count=0,
                            summary=produced(output/"summary.json"), particle_state=produced(output/"particle_state.parquet"),
                            diagnostics=produced(output/"diagnostics_summary.json") if (output/"diagnostics_summary.json").is_file() else None,
                            outputs=[produced(path) for path in sorted(output.rglob("*")) if path.is_file()])
                        write_json_atomic(output/"recorded_analysis.json", report, allow_nan=False)
                        account(output)
                        _, published = artifact_store.publish_run(output, run_id=run_id,
                            required_assets=tuple(sorted(set(source_assets)|set(ancestor_assets))))
                    return dict(status="success", scientific_status=summary["status"], store_run_id=run_id,
                        store_run_path=str(published), report=file_record(published/"recorded_analysis.json", "required_evidence"),
                        summary=file_record(published/"summary.json", "required_evidence"),
                        particle_state=file_record(published/"particle_state.parquet", "required_evidence"))
                except BaseException as failure:
                    state = artifact_store.run_status(run_id)["execution_status"]
                    if state == "running":
                        artifact_store.finish_run(run_id, "failed", reason=str(failure))
                    elif state == "queued":
                        artifact_store.set_queued_reason(run_id, str(failure))
                    failure.add_note("Store run_id: " + run_id)
                    raise



def _validate_recorded_analysis_inputs(run, roots):
    """Bind actual cold reads to the manifests already held by the source guard."""
    from msplatform.results.ip_continuation import native_data_directory, native_field_sample_path
    manifests = {root: _read(root/"run_manifest.json") for root in roots}
    def bound(path):
        path = path.resolve(strict=True)
        owners = [root for root in roots if path.is_relative_to(root)]
        if not owners:
            raise ValueError("IP analysis input escapes its explicit source ancestry: " + str(path))
        root = max(owners, key=lambda value: len(value.parts))
        manifest = manifests[root]
        _bound_input(dict(enumerate([manifest["run_config"], *manifest.get("inputs", {}).values(),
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
            return  # The existing empty-admission kernel produces no diagnostics.
    if (run/"inputs/diagnostics.json").is_file():
        bound(run/"inputs/diagnostics.json")
        bound(native_data_directory(run)/"samples.csv")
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



def main(argv=None) -> None:
    """Private prepared-run worker; preserve measured output and failure exit status."""
    import argparse
    import json

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True, type=Path)
    args = parser.parse_args(argv)
    result = analyze(args.run)
    print(json.dumps(result))
    if result["status"] != "success":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
