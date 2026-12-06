"""One Store application for preregistered RF same-solver comparisons."""
from __future__ import annotations

from contextlib import ExitStack
from functools import partial
from importlib.resources import files
import json
from pathlib import Path
from typing import Any

from msplatform.components.rf_multipole.numerical_convergence import evaluate_numerical_convergence
from msplatform.components.rf_multipole.particle_source_binding import resolve_binding
from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.execution.inputs import resolve_python_module_sources
from msplatform.io.manifest_records import freeze_file
from msplatform.io.rf_transport_observations import prepared_state_name
from msplatform.execution.native_source_guard import guard_store_manifests
from msplatform.execution.owner import current_managed_native_store, run_managed_stage
from msplatform.execution.portable_run_inputs import copy_portable_run_inputs
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.execution.stage_policy import read_stage_policy
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import file_record, record_path, require_completed_terminal_publication
from msplatform.results.rf_numerical_convergence import read_comparison_inputs
from msplatform.results.rf_particle_event_census import write_particle_event_census


def _config_input_path(config: dict[str, Any], name: str) -> Path:
    value = Path(config["inputs"][name])
    if value.is_absolute():
        return value.resolve()
    return (Path(config["project_root"]) / value).resolve()


def _recompute_source_binding(
    config: dict[str, Any],
    expected_representation: str,
    policy_path: Path,
) -> dict[str, Any]:
    required = {
        "particle_table",
        "consumed_particle_table",
        "source_ion11",
        "source_canonical10",
        "particle_bundle_metadata",
        "particle_source_family",
        "particle_source_distribution",
        "resolved_design",
    }
    if not required.issubset(config.get("inputs", {})):
        raise ValueError("run config lacks paired particle source inputs")
    consumed = _config_input_path(config, "particle_table")
    if consumed != _config_input_path(config, "consumed_particle_table"):
        raise ValueError("run config particle_table is not the consumed source")
    binding = resolve_binding(
        _config_input_path(config, "particle_bundle_metadata"),
        _config_input_path(config, "particle_source_family"),
        _config_input_path(config, "particle_source_distribution"),
        _config_input_path(config, "resolved_design"),
        str(config["operating_point"]),
        int(config["particles"]),
        expected_representation,
        consumed,
        policy_path=policy_path,
    )
    for representation in ("ion11", "canonical10"):
        if Path(binding[f"{representation}_path"]) != _config_input_path(config, f"source_{representation}"):
            raise ValueError(f"run config {representation} authority differs from the paired bundle")
    if binding["representation_equivalence"] != "PASS":
        raise ValueError("paired particle representation equivalence failed")
    provenance = config.get("provenance", {})
    scalar_fields = (
        "source_sample_family_sha256",
        "source_family_sha256",
        "distribution_sha256",
        "latent_sha256",
        "coordinate_mapping_version",
        "operating_point_id",
        "particle_count",
        "representation",
        "consumed_sha256",
        "ion11_sha256",
        "canonical10_sha256",
        "canonical_table_format",
        "canonical_states_sha256",
        "ordered_particle_ids_sha256",
        "representation_equivalence",
    )
    for field in scalar_fields:
        if str(provenance.get(field)) != str(binding[field]):
            raise ValueError(f"run provenance differs from recomputed {field}")
    for field in (
        "n1000_parent",
        "ion11_n1000_parent",
        "canonical10_n1000_parent",
    ):
        if provenance.get(field) != binding[field]:
            raise ValueError(f"run provenance differs from recomputed {field}")
    return binding


def compare_recorded_runs(baseline_manifest: Path, refined_manifest: Path, contract: Path,
                          particle_count_policy: Path, *, comsol_numerics: Path | None = None,
                          simion_numerics: Path | None = None,
                          original_manifests: dict[str, dict[str, Any]] | None = None) -> dict:
    """Read exact records, then use the same scientific decision and independent census."""
    return evaluate_numerical_convergence(read_comparison_inputs(baseline_manifest,
        refined_manifest, contract, particle_count_policy, admit_source_binding=_recompute_source_binding,
        comsol_numerics=comsol_numerics,
        simion_numerics=simion_numerics, original_manifests=original_manifests))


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
    configs = {name: json.loads(record_path(manifest["run_config"], base_dir=record_path(record).parent).read_text(encoding="utf-8-sig"))
               for (name, manifest), record in zip(manifests.items(), records, strict=True)}
    state_names = {prepared_state_name(config) for config in configs.values()}
    if len(state_names) != 1:
        raise ValueError("Same-solver source runs use different RF particle state formats")
    outputs = dict(particle_state=state_names.pop(), solver_summary="solver_summary.json")
    if solver == "SIMION":
        outputs["transport_summary"] = "summary.json"
    specs = [dict(name=name, manifest=record, required_inputs=required, required_outputs=outputs,
                  bundle_metadata_input_role="particle_bundle_metadata")
             for name, record in zip(("baseline", "refined"), records, strict=True)]
    return copy_portable_run_inputs(session, specs, package=package, limits=limits)


def _action(session, *, solver, records, source_assets, contracts, package, limits):
    current_managed_native_store()["required_source_assets"].update(source_assets)
    implementations = resolve_python_module_sources((
        "msplatform.applications.rf_numerical_convergence", "msplatform.results.rf_numerical_convergence",
        "msplatform.results.rf_particle_event_census", "msplatform.io.rf_transport_observations",
        "msplatform.results.rf_prepared_field_lineage",
        "msplatform.io.scientific_parquet", "msplatform.io.release_state_table",
        "msplatform.contracts.rf_pa_identity",
        "msplatform.execution.portable_run_inputs", "msplatform.io.manifest_records",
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
            comsol_numerics=selected["comsol_numerics"], simion_numerics=selected["simion_numerics"],
            original_manifests=dict(zip(("baseline", "refined"), records, strict=True)))
        report = compared["result"]
        if report["solver"] != solver:
            raise ValueError("Declared same-solver comparison differs from its source solver")
        config = json.loads(session.run_config.read_text(encoding="utf-8-sig"))
        config.update(schema_version=2, role="rf_quadrupole_same_solver_numerical_convergence_run_config",
            parameters=dict(solver=solver, baseline_run_id=json.loads(baseline.read_text(encoding="utf-8-sig"))["run_id"],
                            refined_run_id=json.loads(refined.read_text(encoding="utf-8-sig"))["run_id"]))
        write_json_atomic(session.run_config, config)
        comparison, census = (session.declare_file(session.result_dir/name, "required_evidence")
            for name in ("same_solver_numerical_convergence.json", "particle_event_census.parquet"))
        comparison.write_text(json.dumps(report, indent=2)+"\n", encoding="utf-8")
        census_product = write_particle_event_census(session.result_dir, compared["census_fields"], compared["census_rows"])
        summary = dict(schema_version=2, role="rf_quadrupole_same_solver_numerical_convergence_summary",
            status="success" if report["status"] == "PASS" else "failed", execution_status="success",
            decision_status=report["status"], solver=solver, numerical_parameter=report["numerical_parameter"],
            comparison="results/same_solver_numerical_convergence.json", census="results/particle_event_census.parquet",
            census_product=census_product)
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
