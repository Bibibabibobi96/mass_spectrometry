"""One Store application for preregistered RF same-solver comparisons."""
from __future__ import annotations

import base64
from contextlib import ExitStack
import csv
from functools import partial
from importlib.resources import files
import json
from pathlib import Path

from msplatform.components.rf_multipole.numerical_convergence import evaluate_numerical_convergence
from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.execution.inputs import freeze_file, resolve_python_module_sources
from msplatform.execution.native_source_guard import guard_store_manifests
from msplatform.execution.owner import current_managed_native_store, run_managed_stage
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.execution.stage_policy import read_stage_policy
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import file_record, record_path, require_completed_terminal_publication
from msplatform.results.rf_numerical_convergence import read_comparison_inputs


def compare_recorded_runs(baseline_manifest: Path, refined_manifest: Path, contract: Path,
                          particle_count_policy: Path, *, comsol_numerics: Path | None = None,
                          simion_numerics: Path | None = None) -> dict:
    """Read exact records, then use the same scientific decision and independent census."""
    return evaluate_numerical_convergence(read_comparison_inputs(baseline_manifest,
        refined_manifest, contract, particle_count_policy, comsol_numerics=comsol_numerics,
        simion_numerics=simion_numerics))


def _portable_inputs(session, solver, records, package, limits):
    """Use the sole existing portable-input copier; this process owns no research run."""
    manifests = {name: json.loads(record_path(record).read_text(encoding="utf-8-sig"))
                 for name, record in zip(("baseline", "refined"), records)}
    runtime_roles = {name: sorted(key for key in manifest["inputs"]
        if key.startswith("frozen_python_code_") or key == "frozen_python_package_support")
        for name, manifest in manifests.items()}
    if runtime_roles["baseline"] != runtime_roles["refined"]:
        raise ValueError("Source frozen-Python input role inventories differ.")
    required = ["particle_table", "consumed_particle_table", "source_ion11", "source_canonical10",
        "particle_bundle_metadata", "particle_source_family", "particle_source_distribution",
        "resolved_design", "interface_contract"]
    required += ["mode", "numerical_contract"] if solver == "SIMION" else ["scientific_mode", "comsol_solver_numerics"]
    required += runtime_roles["baseline"]
    outputs = dict(particle_state="particle_state.csv", solver_summary="solver_summary.json")
    if solver == "SIMION":
        outputs["pa_core_inventory"] = "SHA256SUMS.csv"
    receipt = session.declare_file(session.input_dir/"portable_closures.json", "required_evidence")
    request = session.declare_file(session.input_dir/"portable_closure_request.json", "required_evidence")
    destinations = {name: session.artifact_run_dir/"inputs"/(name+"_source") for name in ("baseline", "refined")}
    write_json_atomic(request, dict(package=str(package), receipt=str(receipt), sources=[dict(
        name=name, manifest=str(record_path(record)), destination=str(destinations[name]),
        required_inputs=required, required_outputs=outputs) for name, record in zip(("baseline", "refined"), records)]))
    session.add_input("portable_closure_request", file_record(request, "required_evidence"))
    # This is the existing I/O implementation, not a second comparison controller.
    literal = "'"+str(request).replace("'", "''")+"'"
    script = "$ErrorActionPreference='Stop';Set-StrictMode -Version Latest;$spec=Get-Content -LiteralPath "+literal+" -Raw|ConvertFrom-Json -AsHashtable;"+r"""
. (Join-Path $spec.package 'execution/resources/run_artifact_support.ps1')
. (Join-Path $spec.package 'execution/resources/analysis_run_lifecycle.ps1')
$closures=[ordered]@{}
foreach($source in $spec.sources){
 $closures[$source.name]=Copy-PortableRunManifestClosure -SourceManifest $source.manifest -Destination $source.destination -RequiredInputRoles $source.required_inputs -RequiredOutputRoles $source.required_outputs -BundleMetadataInputRole particle_bundle_metadata
}
Write-RunJson -Path $spec.receipt -Value $closures -Depth 100
"""
    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    with ExitStack() as held:
        selected_records = []
        for manifest in manifests.values():
            selected_records.extend([manifest["run_config"], *[manifest["inputs"][name] for name in required]])
            selected_records.extend(record for record in manifest["outputs"]
                if Path(record["path"]).name.lower() in {name.lower() for name in outputs.values()})
        for record in selected_records:
            held.enter_context(guarded_file_identity(record_path(record),
                expected_bytes=record["bytes"], expected_sha256=record["sha256"]))
        for manifest in manifests.values():
            bundle_path = record_path(manifest["inputs"]["particle_bundle_metadata"])
            bundle = json.loads(bundle_path.read_text(encoding="utf-8-sig"))
            for artifact in bundle["artifacts"]:
                path = (bundle_path.parent/artifact["relative_path"]).resolve()
                if not path.is_relative_to(bundle_path.parent) or path == bundle_path.parent:
                    raise ValueError("Bundle artifact path escapes its root")
                held.enter_context(guarded_file_identity(path, expected_bytes=path.stat().st_size,
                    expected_sha256=artifact["sha256"]))
        try:
            operation = session.run_process("portable-source-records", executable=session.context.powershell_executable,
                arguments=["-NoProfile", "-NonInteractive", "-EncodedCommand", encoded], role="GATE",
                stage="postprocess", limits=limits)
            if operation["observation"]["exit_code"]:
                raise RuntimeError("RF portable input closure failed; see recorded process stderr")
        except Exception as failure:
            if session.writers_stopped:
                failure.failure_output_paths = [session.declare_file(path, "required_evidence")
                    for directory in destinations.values() for path in directory.rglob("*") if path.is_file()]
            raise
    closures = json.loads(receipt.read_text(encoding="utf-8-sig"))
    for label, closure in closures.items():
        for index, name in enumerate(closure["files"], 1):
            session.add_input(f"{label}_source_{index:03d}", file_record(Path(name), "required_evidence"))
        session.add_input(label+"_manifest", file_record(Path(closure["manifest"]), "required_evidence"))
    session.add_input("portable_closure_receipt", file_record(receipt, "required_evidence"))
    return closures


def _action(session, *, solver, records, source_assets, contracts, package, limits):
    current_managed_native_store()["required_source_assets"].update(source_assets)
    implementations = resolve_python_module_sources((
        "msplatform.applications.rf_numerical_convergence", "msplatform.results.rf_numerical_convergence",
        "msplatform.components.rf_multipole.numerical_convergence", "msplatform.analysis.particle_state_comparison",
        "msplatform.components.rf_multipole.particle_source_binding",
        "msplatform.components.rf_multipole.paired_particle_source_bundle",
        "msplatform.components.rf_multipole.source_validation", "msplatform.adapters.simion.rf_ion11_source"))
    code = [*implementations.values(),
        package/"execution/resources/run_artifact_support.ps1", package/"execution/resources/analysis_run_lifecycle.ps1"]
    with ExitStack() as held:
        for path in dict.fromkeys([*code, *contracts.values()]):
            record = file_record(path, "required_evidence")
            held.enter_context(guarded_file_identity(path, expected_bytes=record["bytes"], expected_sha256=record["sha256"]))
        (session.input_dir/"implementation").mkdir()
        for index, path in enumerate(dict.fromkeys(code)):
            record = freeze_file(path, session.input_dir/"implementation"/f"{index:03d}_{path.name}", retention_role="required_evidence")
            session.add_input(f"executed_implementation_{index:03d}", record)
        selected = {}
        for name, path in contracts.items():
            record = freeze_file(path, session.input_dir/path.name, retention_role="required_evidence")
            selected[name] = record_path(record)
            session.add_input(name, record)
        closures = _portable_inputs(session, solver, records, package, limits)
        baseline, refined = (Path(closures[name]["manifest"]) for name in ("baseline", "refined"))
        compared = compare_recorded_runs(baseline, refined, selected["contract"], selected["particle_count_policy"],
            comsol_numerics=selected["comsol_numerics"], simion_numerics=selected["simion_numerics"])
        report = compared["result"]
        if report["solver"] != solver:
            raise ValueError("Declared same-solver comparison differs from its source solver")
        config = json.loads(session.run_config.read_text(encoding="utf-8-sig"))
        config.update(schema_version=2, role="rf_quadrupole_same_solver_numerical_convergence_run_config",
            parameters=dict(solver=solver, baseline_run_id=json.loads(baseline.read_text(encoding="utf-8-sig"))["run_id"],
                            refined_run_id=json.loads(refined.read_text(encoding="utf-8-sig"))["run_id"]))
        write_json_atomic(session.run_config, config)
        comparison, census = (session.declare_file(session.result_dir/name, "required_evidence")
            for name in ("same_solver_numerical_convergence.json", "particle_event_census.csv"))
        comparison.write_text(json.dumps(report, indent=2)+"\n", encoding="utf-8")
        with census.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=compared["census_fields"])
            writer.writeheader()
            writer.writerows(compared["census_rows"])
        summary = dict(schema_version=2, role="rf_quadrupole_same_solver_numerical_convergence_summary",
            status="success" if report["status"] == "PASS" else "failed", execution_status="success",
            decision_status=report["status"], solver=solver, numerical_parameter=report["numerical_parameter"],
            comparison="results/same_solver_numerical_convergence.json", census="results/particle_event_census.csv")
        return dict(status=summary["status"], summary=summary, output_paths=[comparison, census],
            required_output_paths=[comparison, census], retention_preserve_paths=[], manifest_extra_fields={})


def run_numerical_convergence(solver, baseline_manifest: Path, refined_manifest: Path, *,
                              context, artifact_store, run_id):
    if solver not in {"simion", "comsol"}:
        raise ValueError("numerical convergence requires explicit simion or comsol")
    if not all(isinstance(path, Path) and path.name == "run_manifest.json" for path in (baseline_manifest, refined_manifest)):
        raise TypeError("RF convergence requires two explicit run_manifest.json Paths")
    for path in (baseline_manifest, refined_manifest):
        require_completed_terminal_publication(path)
        manifest = json.loads(path.read_text(encoding="utf-8-sig"))
        if (manifest.get("role") != "simulation_run_manifest" or manifest.get("project") != "rf_multipole_ion_optics"
                or manifest.get("status") != "success"):
            raise ValueError("RF convergence source manifest identity differs")
    package = Path(str(files("msplatform"))).resolve()
    contracts = dict(contract=package/"components/rf_multipole/variants/quadrupole/config/same_solver_numerical_convergence.json",
        comsol_numerics=package/"components/rf_multipole/variants/quadrupole/config/comsol_solver_numerics.json",
        simion_numerics=package/"components/rf_multipole/variants/quadrupole/config/simion_solver_numerics.json",
        particle_count_policy=package/"contracts/particle_count_policy.json")
    stage, policy = read_stage_policy(context, "rf_same_solver_convergence")
    records = [file_record(path, "required_evidence") for path in (baseline_manifest, refined_manifest)]
    with guard_store_manifests(artifact_store, records) as source_assets:
        return run_managed_stage(context, artifact_store=artifact_store, run_id=run_id,
            descriptor=dict(project="rf_multipole_ion_optics", mode="same_solver_numerical_convergence", software=["Python 3.11", "PowerShell 7"]),
            payload=dict(calculation="rf_same_solver_convergence", solver=solver, source_manifests=records),
            committed_new_bytes=stage["limits"]["transient_run_directory_bytes"], commitment_inputs=[policy],
            retention=stage["artifact_retention"], expected_operation_ids=("portable-source-records",), operation_dependencies={},
            action=partial(_action, solver=solver.upper(), records=records, source_assets=source_assets,
                           contracts=contracts, package=package, limits=stage["limits"]),
            action_record=file_record(Path(__file__).resolve(), "required_evidence"), completion_api=no_particle_batch_completion_api)
