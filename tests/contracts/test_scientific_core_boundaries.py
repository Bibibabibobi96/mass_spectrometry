"""Check the installed platform's directed domains and strict scientific core."""
from __future__ import annotations

import ast
from importlib.util import resolve_name
from pathlib import Path
import sys
import tomllib
import unittest

from packaging.requirements import Requirement
from msplatform.components import PROVIDER_DEPENDENCIES, validate_provider_dependencies


REPO_ROOT = Path(__file__).resolve().parents[2]
CORE_ROOT = REPO_ROOT / "src/msplatform"
SCIENTIFIC_DOMAINS = {"analysis", "assembly", "contracts", "io", "particle_release"}
PROVIDER_DOMAINS = {"rf_multipole", "orthogonal_accelerator",
                    "single_reflection_tof",
                    "apertured_tube_electron_impact_ion_source", "transverse_helical_filament_wehnelt_electron_gun",
                    "dual_cone_tandem_quadrupole", "multi_reflection_tof",
                    "ion_processor"}
# The retired composite package still contains joint science and author
# resources. Its code remains covered by the installed scientific boundary.
COMPONENT_SCIENCE_ONLY = {"single_reflection_oa_tof"}
# Provider dispatch belongs to components; neutral Assembly data may not import
# individual providers merely because this shared traversal exists.
COMPONENT_INFRASTRUCTURE = {"model", "catalog", "geometry_members", "shape_query", "registry", "cad_geometry"}
DOMAIN_IMPORTS = {
    **{name: SCIENTIFIC_DOMAINS for name in SCIENTIFIC_DOMAINS},
    "gas": {"gas", "contracts", "io"},
    "physics": {"physics", "contracts"},
    "recipes": {"recipes", "inputs", "physics", "io", "assembly", "components", "contracts", "particle_release"},
    "fields": {"fields"},
    # Explicit Species validation is a neutral contract consumed by the SI
    # tracer; execution and workflow dependencies remain forbidden here.
    "tracing": {"tracing", "fields", "physics", "contracts", "analysis", "results"},
    "storage": {"storage"},
    "cli": {"cli", "compute", "inputs", "recipes", "tracing", "workflows", "backends", "results", "storage", "execution", "io"},
    "__main__": {"cli"},
    "analysis": SCIENTIFIC_DOMAINS | {"gas"},
    "assembly": SCIENTIFIC_DOMAINS | {"components"},
    "components": SCIENTIFIC_DOMAINS | {"gas", "components"},
    "backends": SCIENTIFIC_DOMAINS | {"gas", "physics", "components", "backends", "adapters", "execution", "results", "storage"},
    "execution": SCIENTIFIC_DOMAINS | {"execution", "results", "storage"},
    "results": SCIENTIFIC_DOMAINS | {"results"},
    "workflows": SCIENTIFIC_DOMAINS | {"gas", "workflows", "components", "backends", "execution", "inputs", "results"},
    "examples": SCIENTIFIC_DOMAINS | {"examples"},
    "adapters": {"adapters", "components", "contracts", "io"},
    "applications": SCIENTIFIC_DOMAINS | {
        "applications", "adapters", "components", "execution", "inputs", "results", "storage", "visualization",
    },
    "inputs": SCIENTIFIC_DOMAINS | {"inputs", "components"},
    "capabilities": SCIENTIFIC_DOMAINS | {"capabilities", "components", "backends", "execution", "examples", "applications"},
    "compute": {"compute", "analysis", "applications", "components", "contracts", "fields", "inputs",
                "io", "recipes", "results", "storage", "tracing", "visualization"},
    "visualization": {"analysis", "visualization"},
}
HOST_MODULES = {"ctypes", "winreg", "subprocess", "multiprocessing"}
PATH_LOADERS = {"importlib.util.spec_from_file_location", "importlib.machinery.SourceFileLoader",
                "importlib.machinery.SourcelessFileLoader", "importlib.machinery.ExtensionFileLoader",
                "imp.load_source", "imp.load_module", "zipimport.zipimporter", "runpy.run_path", "runpy.run_module"}
ENVIRONMENT_PROBES = {"os.getenv", "os.environ", "os.name", "sys.path", "sys.platform",
                      "shutil.which", "importlib.util.find_spec"}
SOLIDWORKS_HOST_ADAPTERS = {
    "msplatform.adapters.solidworks.session",
    "msplatform.adapters.solidworks.resolved_geometry",
    "msplatform.adapters.solidworks.installation",
}
SOLIDWORKS_VIEWER_WORKER = "msplatform.adapters.solidworks.viewer_worker"
OA_IDEAL_COMPONENT_CONSUMERS = {
    "axial_focusability", "ideal_time_of_flight", "ideal_root_solver", "ideal_source_comparison", "ideal_source_working_points",
    "ideal_acceptance_linear_design", "three_zone_numerics", "three_zone_oracle", "three_zone_robustness",
    "three_zone_resolved_design",
}
OA_IDEAL_ACCELERATOR_API = {
    "components.orthogonal_accelerator.three_zone_ideal_theory": {
        "TheoryDomainError", "AffineSource", "OuterGeometry", "ThreeZoneState", "derive_three_zone_state",
        "source_energy_per_charge", "source_coordinate_for_energy", "derive_first_order_focus_drift",
        "exact_accelerator_normalized_time_from_state", "compute_accelerator_time_derivatives",
    },
}
OA_IDEAL_APPLICATIONS = frozenset({
    "oa_axial_focusability", "oa_ideal_publication", "oa_ideal_source", "oa_ideal_worker",
    "oa_ideal_worker_context", "oa_ideal_case", "oa_ideal_acceptance", "oa_ideal_slope",
    "oa_ideal_replay", "oa_three_zone_design", "oa_three_zone_oracle", "oa_two_zone_benchmark",
    "oa_three_zone_response", "oa_three_zone_search", "oa_three_zone_robustness",
})

STORE_WORKFLOW_COORDINATORS = {
    "msplatform.workflows.parameterized_geometry_smoke",
    "msplatform.workflows.rf_campaign_analysis",
    "msplatform.workflows.ideal_field_diagnostic",
    "msplatform.workflows.field_idealization_sweep",
    "msplatform.workflows.historical_field_diagnostic",
    "msplatform.workflows.oa_focus_component",
    "msplatform.workflows.mr_study_store",
    "msplatform.workflows.mr_native_condition",
    "msplatform.workflows.oa_focus_mr_runtime_receipt",
    "msplatform.workflows.rf_native_transport",
    "msplatform.workflows.ion_processor.gui_replay",
    "msplatform.workflows.oa_candidate.prepare_candidate_run",
    "msplatform.workflows.oa_candidate.radial_compaction",
    "msplatform.workflows.paired_accelerator_pulse.store_workflow",
    "msplatform.workflows.rf_mass_filter.research",
    "msplatform.workflows.oa_mr.store_workflow",
    "msplatform.workflows.rf_field_checkpoint_smoke",
    "msplatform.workflows.rf_campaign_status",
    "msplatform.workflows.oa_recorded_release_diagnostics",
    "msplatform.workflows.oa_tof_design.run_campaign",
    "msplatform.applications.oa_ideal_source",
}

# The assembly field application protects the actual inputs, invokes the vendor
# operations and publishes the bundle. Keep its unresolved legacy source
# readers explicit until those readers leave the backend package.
SIMION_FIELD_APPLICATION_EDGES = {
    "adapters.simion.assembly_fields": {"__file__", "FIELD_RESOURCES", "_copy_records", "plan_fields_execution"},
    "adapters.simion.downstream_fields_worker": {"DOWNSTREAM_RESOURCES", "run_downstream"},
    "adapters.simion.field_worker": {"__file__", "_run_rebias_operations", "run_field_workbench_operations", "run_member"},
    "adapters.simion.model_execution": {"_clock_reference"},
    "backends.simion.field_bank": {"field_bank"},
    "backends.simion.field_closure": {"data_record", "downstream_identity", "load_field_model",
                                     "load_reflectron_response_records", "require_downstream_reuse"},
    "backends.simion.model": {"model_geometry", "require_prepared_model"},
    "backends.simion.native_plans": {"_plan_downstream_solve_with_assets", "plan_field_workbench"},
    "backends.simion.native_source_guard": {"guard_simion_native_source"},
    "backends.simion.reflectron_response_binding": {"plan_compensated_reflectron"},
}
SIMION_FIELD_PLANNER_EDGES = {
    "backends.simion.field_validation": {"interface_field_probes", "native_priority_occupancy_probes"},
    "backends.simion.frontend": {"native_frontend_instances"},
    "backends.simion.model": {"model_geometry", "require_prepared_model"},
    "backends.simion.native_plans": {"plan_solve_fields"},
}
SIMION_DOWNSTREAM_WORKER_EDGES = {
    "backends.simion.field_closure": {"downstream_identity"},
    "backends.simion.model": {"require_prepared_model"},
    "backends.simion.native_plans": {"_plan_downstream_solve_with_assets"},
    "execution.context": {"ExecutionContext"},
    "execution.processes": {"inherited_host_token"},
    "execution.recorded_file_removal": {"write_json_atomic"},
}
SIMION_RF_APPLICATION_EDGES = {
    "adapters.simion.assembly_fields": {"_copy_records"},
    "adapters.simion.field_worker": {"__file__", "run_rf_field_lua"},
    "adapters.simion.model_execution": {"_clock_reference", "_require_materializer"},
    "adapters.simion.native_surface_state": {"__file__"},
    "adapters.simion.rf_fields": {"__file__", "_domain_labels", "_field_contract", "_field_domains", "_mirror_oa",
                                  "_static_surface_mode", "plan_rf_fields", "rf_spatial_identity",
                                  "static_world_operating_identity", "static_world_voltage_vector",
                                  "STATIC_WORLD_OPERATING_REPRESENTATION"},
    "backends.simion.field_closure": {"__file__", "data_record", "require_rf_reuse", "require_static_world_reuse"},
    "backends.simion.model": {"model_geometry", "require_prepared_model"},
    "backends.simion.native_source_guard": {"_protect_field_source"},
    "backends.simion.source": {"lua_value"},
}
SIMION_RF_PLANNER_EDGES = {
    "backends.simion.field_closure": {"FieldModelSource"},
    "backends.simion.model": {"model_geometry", "require_prepared_model", "RF_IP_PHYSICS", "RF_PHYSICS"},
}
IP_MR_FIELD_APPLICATION_EDGES = {
    "adapters.simion.ip_mr_field_transport": {"_priority_projection", "execute_ip_mr_collision_preparation", "collision_preparation_source_paths", "__file__"},
    "adapters.simion.model_execution": {"_protected_source"},
    "adapters.simion.native_surface_state": {"__file__"},
    "backends.simion.field_closure": {"data_record", "load_field_model", "__file__"},
    "backends.simion.ip_mr_collision_lineage": {"plan_collision_conversions", "__file__"},
    "backends.simion.ip_mr_collision_priority": {"__file__"},
    "backends.simion.ip_mr_scalar_binding": {"resolve_ip_mr_scalar_basis", "__file__"},
    "backends.simion.model": {"require_prepared_model"},
    "backends.simion.scalar_sample_binding": {"_read", "_small_product", "__file__"},
    "components.catalog": {"_from_provider"},
}
IP_MR_FIELD_TRANSPORT_EDGES = {
    "backends.simion.ip_mr_collision_lineage": {"collision_conversion_result"},
    "backends.simion.ip_mr_collision_priority": {"compile_ip_mr_priority", "project_ip_mr_collision_iob"},
    "backends.simion.model": {"model_geometry"},
    "adapters.simion.iob_placement": {"rigid_iob_placement"},
    "backends.simion.source": {"lua_value"},
    "execution.inputs": {"freeze_file"},
    "execution.resources": {"resource_path"},
    "execution.run_paths": {"project_run_path"},
}
OA_CALCULATION_EDGES = {
    "compute.oa_two_zone_comsol": {
        "applications.oa_two_zone_comsol": {"solve_two_zone_model"},
    },
    "compute.oa_two_zone_simion": {
        "applications.oa_two_zone_simion": {"evaluate_two_zone_simion"},
    },
    "applications.oa_two_zone_comsol": {
        "components.single_reflection_oa_tof.particle_source": {"validate_particle_source"},
    },
    "applications.oa_two_zone_simion": {
        "adapters.simion.oa_two_zone_evaluation": {"TwoZoneNativeInputs", "build_runtime", "fly_n100"},
        "adapters.simion.detector_census": {"analyze_simion_log"},
        "backends.simion.pa_family_cache": {"select_pa_producer_transaction"},
        "backends.simion.simion_component_pa_plan": {"compile_component_pa_plan"},
        "components.single_reflection_oa_tof.functional_acceptance": {"assess_functional_transport"},
        "components.single_reflection_oa_tof.particle_source": {"validate_particle_source"},
    },
    "adapters.simion.oa_two_zone_evaluation": {
        "execution.recorded_file_removal": {"write_json_atomic"},
        "execution.run_paths": {"project_native_run_path"},
    },
    "workflows.oa_tof_design.design_inputs": {
        "compute.api": {"calculate"},
        "compute.oa_design": {"OaDesignRequest"},
    },
    "workflows.oa_tof_design.experiment_campaign": {
        "compute.api": {"calculate"},
        "compute.oa_acceptance": {"TransportAcceptanceRequest"},
        "compute.oa_two_zone_comsol": {"OaTwoZoneComsolRequest"},
        "compute.oa_two_zone_simion": {"OaTwoZoneSimionEvaluationRequest"},
        "storage": {"ArtifactStore"},
    },
}


def _named_import_edge(target: str, edges: dict[str, set[str]]) -> bool:
    relative = target.removeprefix("msplatform.")
    module, _, member = relative.rpartition(".")
    return relative in edges or member in edges.get(module, ())


def _qualified_name(node: ast.AST, aliases: dict[str, str]) -> str:
    if isinstance(node, ast.Name):
        return aliases.get(node.id, node.id)
    if isinstance(node, ast.Attribute):
        return _qualified_name(node.value, aliases) + "." + node.attr
    return ""


def _namespace_error(module: str) -> str | None:
    parts = module.split(".")
    if parts == ["msplatform"]:
        return None
    if len(parts) > 2 and parts[1] in {"cli", "__main__"} and parts != ["msplatform", "cli", "main"]:
        return f"undeclared installed entry point: {module}"
    if len(parts) < 2 or parts[0] != "msplatform" or parts[1] not in DOMAIN_IMPORTS:
        return f"undeclared installed domain: {module}"
    if (parts[1] == "components" and len(parts) > 2
            and parts[2] not in PROVIDER_DOMAINS | COMPONENT_SCIENCE_ONLY | COMPONENT_INFRASTRUCTURE):
        return f"undeclared component provider or infrastructure module: {module}"
    if parts[1] == "backends" and len(parts) > 2 and parts[2] not in {"simion", "comsol"}:
        return f"undeclared installed backend: {module}"
    if parts[1] == "adapters" and len(parts) > 2 and parts[2] not in {"cadquery", "solidworks", "comsol", "simion"}:
        return f"undeclared installed adapter: {module}"
    return None


def _target_error(target: str, dependencies: set[str], source_domain: str, source_module: str) -> str | None:
    parts = target.split(".")
    if parts[0] == "msplatform":
        if error := _namespace_error(target):
            return error
        if source_module == "msplatform.adapters.simion.gas_runtime" and target in {
                "msplatform.gas.field", "msplatform.gas.field.GasField"}:
            return None
        if (source_module == "msplatform.applications.assembly_fields"
                and _named_import_edge(target, SIMION_FIELD_APPLICATION_EDGES)
                or source_module == "msplatform.adapters.simion.assembly_fields"
                and _named_import_edge(target, SIMION_FIELD_PLANNER_EDGES)
                or source_module == "msplatform.adapters.simion.downstream_fields_worker"
                and _named_import_edge(target, SIMION_DOWNSTREAM_WORKER_EDGES)
                or source_module == "msplatform.applications.rf_fields"
                and _named_import_edge(target, SIMION_RF_APPLICATION_EDGES)
                or source_module == "msplatform.adapters.simion.rf_fields"
                and _named_import_edge(target, SIMION_RF_PLANNER_EDGES)
                or source_module == "msplatform.applications.ip_mr_fields"
                and _named_import_edge(target, IP_MR_FIELD_APPLICATION_EDGES)
                or source_module == "msplatform.adapters.simion.ip_mr_field_transport"
                and _named_import_edge(target, IP_MR_FIELD_TRANSPORT_EDGES)
                or _named_import_edge(target, OA_CALCULATION_EDGES.get(source_module.removeprefix("msplatform."), {}))):
            return None
        if source_module == "msplatform.workflows.simion_field_reference" and target in {
                "msplatform.adapters.simion.rf_fields", "msplatform.adapters.simion.rf_fields.plan_rf_fields"}:
            return None
        if source_module == "msplatform.backends.simion.operations" and target in {
                "msplatform.applications.assembly_fields", "msplatform.applications.assembly_fields.execute_fields",
                "msplatform.applications.ip_mr_fields", "msplatform.applications.ip_mr_fields.prepare_ip_mr_field_inputs",
                "msplatform.applications.ip_mr_fields.execute_ip_mr_sampled_fields",
                "msplatform.applications.ip_mr_fields.prepare_reused_ip_mr_collisions",
                "msplatform.applications.ip_mr_fields.execute_reused_ip_mr_collisions"}:
            return None
        if source_module in {"msplatform.capabilities", "msplatform.workflows.native_tracing"} and target in {
                "msplatform.adapters.simion.assembly_fields", "msplatform.adapters.simion.assembly_fields.plan_fields_execution"}:
            return None
        if source_domain == "applications" and parts[1:3] == ["backends", "simion"]:
            allowed_preparation = {
                "field_closure", "model", "model_view_preparation",
            }
            if source_module == "msplatform.applications.operations" and len(parts) > 3 and parts[3] in allowed_preparation:
                return None
            return f"applications import exceeds named SIMION model preparation: {target}"
        if (source_domain == "assembly" and len(parts) > 2 and parts[:2] == ["msplatform", "components"]
                and parts[2] not in COMPONENT_INFRASTRUCTURE):
            oa_module = source_module.removeprefix("msplatform.assembly.models.oa_tof.")
            if oa_module in OA_IDEAL_COMPONENT_CONSUMERS and _named_import_edge(target, OA_IDEAL_ACCELERATOR_API):
                return None
            if source_module == "msplatform.assembly.models.mr_static_field" and target in {
                    "msplatform.components.multi_reflection_tof.candidate_voltage",
                    "msplatform.components.multi_reflection_tof.candidate_voltage.PS_GROUPS"}:
                return None
            if source_module == "msplatform.assembly.models.oa_tof.accelerator_reflectron" and target in {
                    "msplatform.components.orthogonal_accelerator.accelerator_time_focus",
                    "msplatform.components.orthogonal_accelerator.accelerator_time_focus.AcceleratorState",
                    "msplatform.components.orthogonal_accelerator.accelerator_time_focus.PhysicsContractError",
                    "msplatform.components.orthogonal_accelerator.accelerator_time_focus.accelerator_state",
                    "msplatform.components.orthogonal_accelerator.accelerator_time_focus.normalized_time_to_plane_mm_sqrt_v",
                    "msplatform.components.single_reflection_tof.reflectron_theory",
                    "msplatform.components.single_reflection_tof.reflectron_theory.normalized_derivatives",
                    "msplatform.components.single_reflection_tof.reflectron_theory.normalized_flight_time_mm_sqrt_v",
                    "msplatform.components.single_reflection_tof.reflectron_theory.normalized_third_derivative"}:
                return None
            return f"assembly imports provider-specific physics instead of neutral component data: {target}"
        if (source_domain in {"cli", "compute"} and parts[1] == "inputs"
                and len(parts) > 2 and parts[2].startswith(("oa_ideal_", "oa_three_zone_", "oa_two_zone_benchmark"))):
            return None
        if source_domain in {"cli", "compute"} and parts[1] == "applications":
            if len(parts) > 2 and parts[2] in OA_IDEAL_APPLICATIONS:
                return None
        if source_module == "msplatform.workflows.oa_tof_design.analyze_paper1_c2_stage" and _named_import_edge(target, {
                "applications.oa_axial_focusability": {"load_c2_axial_source"},
        }):
            return None
        if source_module.removeprefix("msplatform.applications.") in OA_IDEAL_APPLICATIONS:
            if parts[1] in {"inputs", "storage"}:
                return None
            if source_module in {"msplatform.applications.oa_ideal_source", "msplatform.applications.oa_ideal_worker"} and _named_import_edge(target, {
                    "visualization.oa_ideal_source": {"export_comparison_figures"},
                    "components.orthogonal_accelerator": {"accelerator_time_focus", "three_zone_ideal_theory"},
                    "components.single_reflection_tof": {"reflectron_theory"},
            }):
                return None
            if source_module == "msplatform.applications.oa_ideal_source" and target == "msplatform.visualization":
                return None
            if source_module == "msplatform.applications.oa_axial_focusability" and _named_import_edge(target, {
                    "components.single_reflection_oa_tof.source_cohorts": {"assign_detector_blind_cohorts"},
            }):
                return None
        if source_module == "msplatform.storage.store" and target in {
                "msplatform.execution.file_lock", "msplatform.execution.file_lock.process_file_lock",
                "msplatform.execution.native_artifact_controls",
                "msplatform.execution.native_artifact_controls.validate_host_binding",
                "msplatform.execution.native_artifact_controls.validate_host_worker",
                "msplatform.execution.native_artifact_controls.validate_native_completion",
                "msplatform.execution.native_artifact_controls.validate_native_group_completion",
                "msplatform.execution.native_artifact_controls.reconcile_native_receipt"}:
            return None
        allowed = DOMAIN_IMPORTS.get(source_domain, set())
        if (source_domain in {"applications", "workflows"}
                and target in {"msplatform.adapters.simion.model_types",
                               "msplatform.adapters.simion.model_types.CompiledPreparedModel"}):
            return None
        if source_domain == "applications" and parts[1:3] == ["adapters", "simion"] and len(parts) > 3:
            owner = CORE_ROOT.joinpath(*parts[1:4])
            if not (owner.is_dir() or owner.with_suffix(".py").is_file()):
                return f"application imports a missing installed adapter owner: {target}"
        if (source_domain == "workflows" and parts[1:3] == ["adapters", "simion"]
                and (len(parts) == 3 or parts[3] in {
                    "resources", "gem_primitives", "lua_serialization", "native_completion",
                    "runtime_materialization", "standalone_pa_composition", "trajectory_quality", "workbench_seed"})):
            return None
        if source_module == "msplatform.workflows.ion_processor.preparation" and target in {
                "msplatform.adapters.simion.collision_hs1",
                "msplatform.adapters.simion.collision_hs1.adapt_hs1_for_repeat_fly"}:
            return None
        if source_module == "msplatform.workflows.paired_accelerator_static_field.store_workflow" and target in {
                "msplatform.adapters.simion.paired_static_sample_facts",
                "msplatform.adapters.simion.paired_static_sample_facts.read_sample_facts"}:
            return None
        if source_module == "msplatform.adapters.solidworks.saved_comsol_model" and target in {
                "msplatform.execution.run_paths", "msplatform.execution.run_paths.project_native_run_path"}:
            return None
        if source_module in {"msplatform.workflows.simion_field_reference", "msplatform.workflows.dual_cone_stages"} and target in {
                "msplatform.adapters.simion.model_execution", "msplatform.adapters.simion.model_execution._clock_reference"}:
            return None
        if source_module in {"msplatform.workflows.historical_field_diagnostic",
                             "msplatform.workflows.ideal_field_diagnostic",
                             "msplatform.workflows.oa_tof_design.radial_analysis",
                             "msplatform.workflows.oa_tof_design.solver_diagnostics",
                             "msplatform.compute.oa_simion_detector"} and target in {
                "msplatform.adapters.simion.detector_census",
                "msplatform.adapters.simion.detector_census.analyze_simion_log",
                "msplatform.adapters.simion.detector_census.read_detector_census"}:
            return None
        if source_module == "msplatform.adapters.simion.detector_census" and target in {
                "msplatform.analysis.detector_census", "msplatform.analysis.detector_census.analyze_detector_census"}:
            return None
        if source_module == "msplatform.workflows.mr_design.execution_contract" and target in {
                "msplatform.adapters.simion.refine_numerics",
                "msplatform.adapters.simion.refine_numerics.resolve_native_refine_numerics"}:
            return None
        simion_stage_dependencies = {
            "field_worker": {"field_audit", "field_identity", "native_plans"},
            "geometry_execution": {"compiler", "generic_geometry", "native_plans"},
            "model_execution": {"generic_geometry", "model", "native_plans", "native_source_guard"},
            "runtime_materialization": set(),
        }
        if source_module.startswith("msplatform.adapters.simion."):
            stage = source_module.rsplit(".", 1)[-1]
            if stage == "model_execution" and parts[1] == "results":
                return None
            if stage in simion_stage_dependencies and (
                    parts[1] == "execution" or parts[1:3] == ["backends", "simion"]
                    and len(parts) > 3 and parts[3] in simion_stage_dependencies[stage]):
                return None
        if source_module == "msplatform.adapters.simion.native_completion" and (
                target == "msplatform.execution" or ".".join(parts[:3]) in {
                    "msplatform.execution.retention", "msplatform.execution.artifact_retention"}):
            return None
        if source_module == "msplatform.adapters.simion.standalone_pa_response_set" and target in {
                "msplatform.execution.cache_generation", "msplatform.execution.cache_generation._flush_writable_source",
                "msplatform.execution.cache_generation.verify_immutable_payload_record"}:
            return None
        if source_module == "msplatform.workflows.oa_focus_mr_runtime_receipt" and target in {
                "msplatform.adapters.simion.standalone_pa_response_set",
                "msplatform.adapters.simion.standalone_pa_response_set.StandalonePaResponseSetError",
                "msplatform.adapters.simion.standalone_pa_response_set.validate_standalone_pa_response_set"}:
            return None
        if source_module == "msplatform.results.mr_reference" and ".".join(parts[:4]) in {
                "msplatform.components.multi_reflection_tof.candidate_contract",
                "msplatform.components.multi_reflection_tof.candidate_voltage"}:
            return None
        if source_module == "msplatform.adapters.simion.workbench_seed" and target in {
                "msplatform.execution.inputs", "msplatform.execution.inputs.freeze_file",
                "msplatform.execution.retention", "msplatform.execution.retention.classify_file",
                "msplatform.execution.retention.file_record", "msplatform.execution.retention.verify_record"}:
            return None
        if source_module == "msplatform.adapters.simion.scalar_fill" and (
                target in {"msplatform.assembly.scalar_interiors",
                           "msplatform.assembly.scalar_interiors.InvalidNodeClassifier"}
                or ".".join(parts[:4]) == "msplatform.backends.simion.collision_overlay"):
            return None
        if source_domain in {"cli", "capabilities", "workflows"} and parts[1:3] == ["adapters", "comsol"]:
            return None
        if source_module.startswith("msplatform.adapters.comsol."):
            allowed = allowed | {"assembly", "execution", "physics", "results", "storage"}
            # The field export still serializes validated samples for SIMION and
            # corridor recovery still consumes the mixed binding reader.
            temporary_backend_edges = {
                "assembly_field_export": {
                    "msplatform.backends.simion.scalar_sample_binding",
                },
                "corridor_field": {
                    "msplatform.backends.comsol.static_field_binding",
                },
                "ip_mr_scalar_basis": {
                    "msplatform.backends.simion.ip_model",
                    "msplatform.backends.simion.model",
                },
            }
            if parts[1:2] == ["backends"] and (
                    len(parts) == 3 and source_module.endswith(".assembly_field_export")
                    or ".".join(parts[:4]) in temporary_backend_edges.get(source_module.rsplit(".", 1)[-1], set())):
                return None
        if source_module == "msplatform.compute.cad":
            allowed = allowed | {"assembly", "execution", "applications", "adapters"}
        if source_module == "msplatform.compute.mr_cad_delivery" and (
                parts[:3] == ["msplatform", "adapters", "solidworks"]):
            return None
        if source_module == "msplatform.capabilities" and target in {
                "msplatform.compute.cad", "msplatform.compute.cad.plan_step_export"}:
            return None
        if source_module == "msplatform.compute.wehnelt_model" and target in {
                "msplatform.adapters.comsol.wehnelt_model",
                "msplatform.adapters.comsol.wehnelt_model.build_wehnelt_model"}:
            return None
        if source_module == "msplatform.compute.oa_peak_analysis" and target in {
                "msplatform.execution.context", "msplatform.execution.context.python_runtime_version"}:
            return None
        if source_module == "msplatform.compute.paired_static_field" and target in {
                "msplatform.workflows.paired_accelerator_static_field.store_workflow",
                "msplatform.workflows.paired_accelerator_static_field.store_workflow.execute_paired_static_field"}:
            return None
        if source_module in {"msplatform.workflows.oa_tof_design.single_reflection_analysis",
                             "msplatform.workflows.oa_tof_design.truncation_diagnostics"} and (
                parts[:3] == ["msplatform", "compute", "oa_peak_analysis"] or target == "msplatform.compute"):
            return None
        if source_module == "msplatform.compute.api" and target in {
                "msplatform.workflows.native_tracing",
                "msplatform.workflows.native_tracing.run_native_trace"}:
            return None
        if source_module == "msplatform.workflows.native_tracing" and target in {
                "msplatform.compute", "msplatform.compute.native_trace"}:
            return None
        if source_module == "msplatform.workflows.native_tracing" and target in {
                "msplatform.applications.comsol_tracing",
                "msplatform.applications.comsol_tracing.run_comsol_stages"}:
            return None
        if source_module == "msplatform.workflows.tracing" and target in {
                "msplatform.compute.native_trace", "msplatform.compute.native_trace.NativeTraceRequest"}:
            return None
        if source_module == SOLIDWORKS_VIEWER_WORKER and target in {
                "msplatform.execution.recorded_file_removal",
                "msplatform.execution.recorded_file_removal.write_json_atomic"}:
            return None
        if source_module == "msplatform.execution.historical_mass_spectrum_worker" and target in {
                "msplatform.compute.mass_spectrum", "msplatform.compute.mass_spectrum.analyze_mass_spectrum"}:
            return None
        # Trace consumers share Store admission without importing an execution entry.
        if source_module in {"msplatform.compute.reference_trace", "msplatform.cli",
                             "msplatform.workflows.reflectron_compensation",
                             "msplatform.workflows.native_tracing"} and target in {
                "msplatform.applications.tracing", "msplatform.applications.tracing.inspect_results"}:
            return None
        if source_module == "msplatform.applications.tracing" and target in {
                "msplatform.storage", "msplatform.storage.ArtifactStore"}:
            return None
        # Only the existing pure design document resolver may cross this interim adapter location.
        if source_module == "msplatform.compute.oa_design" and target in {
                "msplatform.adapters.simion.tof_geometry",
                "msplatform.adapters.simion.tof_geometry.resolve_oatof_contract_documents"}:
            return None
        if source_module == "msplatform.compute.oa_simion_inputs" and target in {
                "msplatform.backends.simion.oatof_inputs",
                "msplatform.backends.simion.oatof_inputs.render_static_input_package"}:
            return None
        if source_module == "msplatform.workflows.tracing" and target in {
                "msplatform.compute.api", "msplatform.compute.api.ReferenceTraceRequest",
                "msplatform.compute.api.calculate"}:
            return None
        if source_module == "msplatform.workflows.oa_candidate.radial_compaction":
            allowed = allowed | {"compute"}
        # The query delegates to the same pure reference preflight as execution.
        if source_module == "msplatform.capabilities" and target in {
                "msplatform.tracing", "msplatform.tracing.preflight"}:
            return None
        # The named OA model builds neutral SI field regions, without a tracer.
        if source_module == "msplatform.components.orthogonal_accelerator.ideal_field" and target in {
                "msplatform.fields", "msplatform.fields.FieldRegion",
                "msplatform.fields.PiecewiseUniformField"}:
            return None
        if source_module in STORE_WORKFLOW_COORDINATORS:
            allowed = allowed | {"storage"}
        # This public study author/result coordinator consumes the recipe and
        # Store APIs. Its numerical implementation remains in pure analysis.
        if source_module == "msplatform.workflows.reflectron_compensation":
            allowed = allowed | {"recipes", "storage"}
        if source_module in {"msplatform.workflows.tracing", "msplatform.workflows.native_tracing",
                             "msplatform.workflows.comsol_tracing", "msplatform.workflows.scalar_tracing"}:
            allowed = allowed | {"physics", "recipes", "fields", "tracing", "storage"}
        if len(parts) > 1 and parts[1] not in allowed:
            return f"{source_domain} imports a reverse dependency: {target}"
        return None
    if parts[0] in {"common", "projects", "integrations"}:
        return f"scientific core imports a repository owner: {target}"
    if parts[0] in {"cadquery", "OCP"} and not source_module.startswith("msplatform.adapters.cadquery."):
        return f"{source_domain} imports optional CAD kernel: {target}"
    if parts[0] in {"win32com", "pythoncom", "pywintypes"} and source_module not in SOLIDWORKS_HOST_ADAPTERS:
        return f"{source_domain} imports optional application machinery: {target}"
    if (parts[0] in HOST_MODULES and source_domain != "execution"
            and source_module not in SOLIDWORKS_HOST_ADAPTERS
            and not (source_module == "msplatform.io.file_identity" and parts[0] == "ctypes")
            and not (source_module == SOLIDWORKS_VIEWER_WORKER and parts[0] == "subprocess")):
        return f"{source_domain} imports host/process machinery: {target}"
    if parts[0] not in sys.stdlib_module_names | set(sys.builtin_module_names) | dependencies:
        return f"scientific core imports an undeclared dependency: {target}"
    return None


def _import_errors(tree: ast.AST, package: str, dependencies: set[str],
                   source_domain: str, source_module: str) -> tuple[list[str], dict[str, str], set[str]]:
    errors, aliases, imported = [], {}, set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            targets = [item.name for item in node.names]
            aliases.update({item.asname or item.name.split(".")[0]: item.name if item.asname
                            else item.name.split(".")[0] for item in node.names})
        elif isinstance(node, ast.ImportFrom):
            try:
                base = resolve_name("." * node.level + (node.module or ""), package) if node.level else node.module
            except ImportError:
                errors.append(f"{node.lineno}: relative import escapes the scientific namespace")
                continue
            targets = [base, *(f"{base}.{item.name}" for item in node.names)]
            if source_module == "msplatform.applications.operations" and base == "msplatform.backends.simion":
                targets = targets[1:]
            aliases.update({item.asname or item.name: f"{base}.{item.name}" for item in node.names})
        else:
            continue
        imported.update(targets)
        errors.extend(f"{node.lineno}: {error}" for target in targets
                      if (error := _target_error(target, dependencies, source_domain, source_module)))
    return errors, aliases, imported


def _dynamic_import_target(node: ast.Call, package: str) -> str:
    if not node.args or not isinstance(node.args[0], ast.Constant) or not isinstance(node.args[0].value, str):
        raise ValueError("unresolved dynamic import is not a supported scientific-core dependency")
    target = node.args[0].value
    if target.startswith("."):
        argument = node.args[1] if len(node.args) > 1 else next(
            (item.value for item in node.keywords if item.arg == "package"), None)
        if isinstance(argument, ast.Name) and argument.id == "__package__":
            base = package
        elif isinstance(argument, ast.Constant) and isinstance(argument.value, str):
            base = argument.value
        else:
            raise ValueError("relative dynamic import requires a declared package")
        try:
            return resolve_name(target, base)
        except ImportError as error:
            raise ValueError("relative dynamic import escapes the scientific namespace") from error
    return target


def _mr_numeric_thread_environment_access(node: ast.AST, module: str,
                                          parents: dict[ast.AST, ast.AST]) -> bool:
    """The named restart workflow retains four inherited numeric-worker knobs."""
    if module != "msplatform.workflows.mr_design":
        return False
    parent = parents.get(node)
    current, loop = parent, None
    while current is not None:
        if isinstance(current, ast.For) and loop is None:
            loop = current
        if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if current.name != "parallel_global_l0_family_search":
                return False
            break
        current = parents.get(current)
    if current is None or loop is None or not isinstance(loop.target, ast.Name) or not isinstance(loop.iter, ast.Tuple):
        return False
    keys = [item.value for item in loop.iter.elts if isinstance(item, ast.Constant)]
    if (len(loop.iter.elts) != 4 or len(keys) != 4
            or set(keys) != {"OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"}):
        return False
    if isinstance(parent, ast.Subscript) and parent.value is node:
        key = parent.slice
    elif (isinstance(parent, ast.Compare) and len(parent.ops) == 1 and isinstance(parent.ops[0], ast.NotIn)
          and parent.comparators == [node]):
        key = parent.left
    else:
        return False
    return isinstance(key, ast.Name) and key.id == loop.target.id


def core_boundary_errors(source: str, module: str, *, is_package: bool = False,
                         dependencies: set[str]) -> list[str]:
    """Check explicit imports and loaders; dynamic runtime behavior is tested separately."""
    tree = ast.parse(source)
    package = module if is_package else module.rpartition(".")[0]
    source_domain = module.split(".")[1] if "." in module else "namespace"
    errors, aliases, _ = _import_errors(tree, package, dependencies, source_domain, module)
    if error := _namespace_error(module):
        errors.append(error)
    parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            name = _qualified_name(node.value, aliases)
            if name:
                aliases[node.targets[0].id] = name
        name = _qualified_name(node, aliases)
        if (source_domain == "applications" and isinstance(node, (ast.Name, ast.Attribute))
                and name.startswith(("msplatform.backends.simion", "msplatform.adapters.simion"))):
            parent = parents.get(node)
            # A legal preparation member includes package-prefix attributes.
            # Check the full access, not those intermediate prefixes.
            if not (isinstance(parent, ast.Attribute) and parent.value is node):
                if error := _target_error(name, dependencies, source_domain, module):
                    errors.append(f"{node.lineno}: {error}")
        if (source_domain != "execution" and (name in ENVIRONMENT_PROBES or name.startswith("platform."))
                and not (name == "os.name" and module in {"msplatform.io.file_identity", "msplatform.io.manifest_records", "msplatform.storage.store"})
                and not ((source_domain == "applications" or module == SOLIDWORKS_VIEWER_WORKER) and name == "os.environ")
                and not (module in SOLIDWORKS_HOST_ADAPTERS and name == "os.environ")
                and not (name == "os.environ" and _mr_numeric_thread_environment_access(node, module, parents))):
            errors.append(f"{node.lineno}: scientific core probes host/search-path state: {name}")
        if not isinstance(node, ast.Call):
            continue
        name = _qualified_name(node.func, aliases)
        if name in PATH_LOADERS or name in {"exec", "eval"}:
            errors.append(f"{node.lineno}: scientific core loads executable code outside declared imports: {name}")
        if name in {"__import__", "importlib.__import__", "importlib.import_module"}:
            try:
                target = _dynamic_import_target(node, package)
            except ValueError as error:
                # The installed host adapter dispatches a regex-validated caller
                # module only after the managed bridge validates its grant.
                if module != "msplatform.execution.host_resource_python":
                    errors.append(f"{node.lineno}: {error}")
            else:
                if error := _target_error(target, dependencies, source_domain, module):
                    errors.append(f"{node.lineno}: {error}")
    return sorted(set(errors))


def component_dependency_errors(sources: dict[str, str], declarations: dict[str, tuple[str, ...]]) -> list[str]:
    """Check both the declared DAG and actual cross-provider Python imports."""
    try:
        validate_provider_dependencies(declarations)
    except ValueError as error:
        return [str(error)]
    errors = []
    for module, source in sources.items():
        parts = module.split(".")
        if len(parts) < 3 or parts[2] not in declarations:
            errors.append(f"undeclared component source: {module}")
            continue
        provider = parts[2]
        package = module.rpartition(".")[0]
        tree = ast.parse(source)
        _, aliases, targets = _import_errors(tree, package, set(), "components", module)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and _qualified_name(node.func, aliases) in {
                    "__import__", "importlib.__import__", "importlib.import_module"}:
                try:
                    targets.add(_dynamic_import_target(node, package))
                except ValueError as error:
                    errors.append(f"{module}: {error}")
        neutral = {'msplatform.components.registry', 'msplatform.components.registry.ProviderDescriptor',
                   'msplatform.components.registry.register_provider', 'msplatform.components.registry.provider_descriptor',
                   'msplatform.components.registry.project_descriptor', 'msplatform.components.registry.registered_providers',
                   'msplatform.components.model', 'msplatform.components.model.ResolvedComponent'}
        for target in targets:
            if target in neutral:
                continue
            path = target.split(".")
            if (len(path) > 2 and path[:2] == ["msplatform", "components"] and path[2] != provider
                    and path[2] != "shape_query"):
                if path[2] not in declarations[provider]:
                    errors.append(f"{module}: undeclared provider dependency {provider} -> {path[2]}")
    return sorted(set(errors))


class ScientificCoreBoundaryTests(unittest.TestCase):
    def test_reference_domains_preserve_dependency_direction(self):
        allowed = (
            ("msplatform.physics.reference", "from msplatform.contracts.particle_physics import AMU_KG"),
            ("msplatform.inputs.reference_trace_contract", "from msplatform.contracts.particle_physics import CONSTANTS"),
            ("msplatform.tracing", "from msplatform.fields import FieldProvider"),
            ("msplatform.capabilities", "from msplatform.tracing import preflight"),
            ("msplatform.components.orthogonal_accelerator.ideal_field",
             "from msplatform.fields import FieldRegion, PiecewiseUniformField"),
            ("msplatform.tracing", "from msplatform.physics import GasEnvironment"),
            ("msplatform.results.particle_data", "from msplatform.analysis.particle_census import partition_cohort"),
            ("msplatform.compute.reference_trace", "from msplatform.storage import ArtifactStore"),
            ("msplatform.workflows.reflectron_compensation", "from msplatform.recipes import load_recipe"),
            ("msplatform.workflows.reflectron_compensation", "from msplatform.storage import ArtifactStore"),
            ("msplatform.storage.store", "import os; windows = os.name == 'nt'"),
            ("msplatform.storage.store", "from msplatform.execution.file_lock import process_file_lock"),
            ("msplatform.__main__", "from msplatform.cli import main"),
            ("msplatform.cli", "from msplatform.adapters.comsol.wehnelt_model import build_wehnelt_model"),
            ("msplatform.adapters.comsol.model_execution", "from msplatform.execution.owner import run_managed_stage"),
        )
        rejected = (
            ("msplatform.physics.reference", "from msplatform.storage import ArtifactStore"),
            ("msplatform.fields", "from msplatform.tracing import ParticleTracer"),
            ("msplatform.fields", "from msplatform.components.orthogonal_accelerator import ideal_field"),
            ("msplatform.capabilities", "from msplatform.tracing import ScipyParticleTracer"),
            ("msplatform.components.orthogonal_accelerator.ideal_field", "from msplatform.tracing import preflight"),
            ("msplatform.tracing", "from msplatform.compute.api import calculate"),
            ("msplatform.analysis.spectra.mass_spectrum", "from msplatform.results.mass_spectrum import write_mass_spectrum_tables"),
            ("msplatform.visualization.mass_spectrum", "from msplatform.storage import ArtifactStore"),
            ("msplatform.inputs.reference_trace_contract", "from msplatform.compute import reference_trace"),
            ("msplatform.results.particle_data", "from msplatform.storage import ArtifactStore"),
            ("msplatform.workflows.unrelated", "from msplatform.storage import ArtifactStore"),
            ("msplatform.analysis.reflectron_compensation", "from msplatform.storage import ArtifactStore"),
            ("msplatform.analysis.reflectron_compensation", "from msplatform.recipes import load_recipe"),
            ("msplatform.storage.other", "import os; windows = os.name == 'nt'"),
            ("msplatform.storage.other", "from msplatform.execution.file_lock import process_file_lock"),
            ("msplatform.storage.store", "from msplatform.execution import recovery"),
            ("msplatform.cli.unreviewed", "import math"),
            ("msplatform.components.orthogonal_accelerator.ideal_field",
             "from msplatform.adapters.comsol import assembly_field_solution"),
            ("msplatform.adapters.comsol.model_execution", "from msplatform.applications.comsol_tracing import run_comsol_stages"),
            ("msplatform.adapters.solidworks.session", "from msplatform.execution.owner import run_managed_stage"),
        )
        for module, source in allowed:
            with self.subTest(module=module):
                self.assertEqual(core_boundary_errors(source, module, dependencies=set()), [])
        for module, source in rejected:
            with self.subTest(module=module):
                self.assertTrue(core_boundary_errors(source, module, dependencies=set()))

    def test_physical_member_dispatch_stays_in_components(self):
        source = "from msplatform.components.orthogonal_accelerator.geometry_members import iter_geometry_members"
        self.assertEqual(core_boundary_errors(source, "msplatform.components.geometry_members", dependencies=set()), [])
        errors = core_boundary_errors(source, "msplatform.assembly.geometry_members", dependencies=set())
        self.assertTrue(any("assembly imports provider-specific physics" in error for error in errors))

    def test_shape_query_is_neutral_without_allowing_provider_imports(self):
        source = "from msplatform.components.shape_query import query_members"
        self.assertEqual(core_boundary_errors(source, "msplatform.assembly.example", dependencies=set()), [])
        provider = "from msplatform.components.orthogonal_accelerator.geometry_members import iter_geometry_members"
        self.assertTrue(any("provider-specific physics" in error for error in
                            core_boundary_errors(provider, "msplatform.assembly.example", dependencies=set())))
        dynamic = "import importlib; importlib.import_module(name)"
        self.assertTrue(any("unresolved dynamic import" in error for error in
                            core_boundary_errors(dynamic, "msplatform.adapters.comsol.example", dependencies=set())))

    def test_component_imports_follow_the_declared_acyclic_provider_graph(self):
        sources = {".".join(path.relative_to(CORE_ROOT.parent).with_suffix("").parts):
                   path.read_text(encoding="utf-8")
                   for provider in PROVIDER_DOMAINS
                   for path in (CORE_ROOT / "components" / provider).rglob("*.py")
                   }
        self.assertEqual(component_dependency_errors(sources, dict(PROVIDER_DEPENDENCIES)), [])

    def test_neutral_data_models_do_not_import_providers_backends_or_execution(self):
        forbidden = ("msplatform.components.rf_multipole", "msplatform.components.orthogonal_accelerator",
                     "msplatform.components.single_reflection_oa_tof", "msplatform.backends", "msplatform.execution")
        for relative in ("components/model.py", "assembly/model.py"):
            with self.subTest(path=relative):
                module = "msplatform." + relative.removesuffix(".py").replace("/", ".")
                source = (CORE_ROOT / relative).read_text(encoding="utf-8")
                _, _, targets = _import_errors(ast.parse(source), module, set(), module.split(".")[1], module)
                self.assertFalse([target for target in targets if target.startswith(forbidden)])

    def test_neutral_registration_imports_do_not_allow_provider_edges(self):
        module = 'msplatform.components.rf_multipole.registration'
        for source in ('from msplatform.components.registry import ProviderDescriptor',
                       'from msplatform.components.model import ResolvedComponent'):
            with self.subTest(source=source):
                self.assertEqual(component_dependency_errors({module:source}, dict(PROVIDER_DEPENDENCIES)), [])
        for source in ('import msplatform.components.registry.unlisted',
                       'from msplatform.components.catalog import resolve_component',
                       'from msplatform.components.single_reflection_oa_tof import provider'):
            with self.subTest(source=source):
                self.assertTrue(component_dependency_errors({module:source}, dict(PROVIDER_DEPENDENCIES)))

    def test_declarative_cycles_and_undeclared_python_provider_edges_are_rejected(self):
        for graph in ({"rf": ("oa",), "oa": ("rf",)}, {"rf": ("missing",)}, {"rf": ("rf",)}):
            with self.subTest(graph=graph):
                self.assertTrue(component_dependency_errors({}, graph))
        for source in (
                "from msplatform.components.single_reflection_oa_tof import layout",
                "import msplatform.components.single_reflection_oa_tof.layout",
                "import importlib; importlib.import_module('msplatform.components.single_reflection_oa_tof')"):
            for module in ("msplatform.components.rf_multipole.design", "msplatform.components.rf_multipole.__init__"):
                with self.subTest(source=source, module=module):
                    self.assertTrue(component_dependency_errors({module: source}, dict(PROVIDER_DEPENDENCIES)))

    def test_current_scientific_implementations_have_no_repository_or_host_dependencies(self):
        project = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
        dependencies = {Requirement(value).name.replace("-", "_") for value in project["dependencies"]}
        # Pillow's distribution name differs from its public import namespace.
        if any(Requirement(value).name.casefold() == "pillow" for value in project["dependencies"]):
            dependencies.add("PIL")
        paths = sorted(CORE_ROOT.rglob("*.py"))
        self.assertTrue(paths, "scientific implementations must actually exist")
        errors = []
        for path in paths:
            parts = path.relative_to(CORE_ROOT.parent).with_suffix("").parts
            module = ".".join(parts[:-1] if path.name == "__init__.py" else parts)
            selected_dependencies = set(dependencies)
            if module.startswith("msplatform.adapters.cadquery."):
                cad_step = project.get("optional-dependencies", {}).get("cad-step", [])
                selected_dependencies.update(Requirement(value).name.replace("-", "_") for value in cad_step)
                if any(Requirement(value).name == "cadquery-ocp" for value in cad_step):
                    selected_dependencies.add("OCP")
            if (len(parts) > 1 and parts[1] == "applications") or module in SOLIDWORKS_HOST_ADAPTERS:
                cad = project.get("optional-dependencies", {}).get("cad", [])
                if any(Requirement(value).name == "pywin32" for value in cad):
                    selected_dependencies.update({"win32com", "pythoncom", "pywintypes"})
            errors.extend(f"{path.relative_to(REPO_ROOT)}:{error}" for error in core_boundary_errors(
                path.read_text(encoding="utf-8"), module, is_package=path.name == "__init__.py",
                dependencies=selected_dependencies))
        self.assertEqual(errors, [])

    def test_gas_layer_has_only_explicit_pure_dependencies(self):
        self.assertEqual(core_boundary_errors("from msplatform.gas.field import prepare_gas_field",
                         "msplatform.components.dual_cone_tandem_quadrupole.gas_field", dependencies=set()), [])
        self.assertEqual(core_boundary_errors("from msplatform.gas.field import GasField",
                         "msplatform.adapters.simion.gas_runtime", dependencies=set()), [])
        self.assertEqual(core_boundary_errors("from msplatform.gas.field import prepare_gas_field",
                         "msplatform.workflows.ion_processor.preparation", dependencies=set()), [])
        for source in ("from msplatform.contracts.gas import GasState",
                       "from msplatform.io.manifest_records import validate_file_record",
                       "from .thermodynamics import number_density_m3"):
            with self.subTest(source=source):
                self.assertEqual(core_boundary_errors(source, "msplatform.gas.field", dependencies=set()), [])
        self.assertEqual(core_boundary_errors("from msplatform.gas.field import sample_gas",
                         "msplatform.analysis.example", dependencies=set()), [])
        for source in ("from msplatform.components.orthogonal_accelerator import time_focus",
                       "from msplatform.backends.simion import operations",
                       "from msplatform.execution import owner", "from msplatform.workflows import dual_cone_stages",
                       "from msplatform.analysis import peak_metrics", "import subprocess",
                       "import os; value = os.getenv('GAS_DEFAULT')", "import projects.example"):
            with self.subTest(source=source):
                self.assertTrue(core_boundary_errors(source, "msplatform.gas.field", dependencies=set()))
        self.assertTrue(core_boundary_errors("from msplatform.gas.field import sample_gas",
                        "msplatform.contracts.example", dependencies=set()))

    def test_ordinary_relative_and_dynamic_reverse_dependencies_are_rejected(self):
        rejected = (
            "import common.ion_release.release", "from projects.example import source",
            "from integrations.runtime import owner", "from msplatform.runtime import owner",
            "from msplatform import runtime", "from .. import infrastructure",
            "from ... import common", "import undeclared_solver",
            "import importlib as lib; lib.import_module('tools.repository.file_identity')",
            "from importlib import import_module as load; load('projects.example')",
            "import importlib; load = importlib.import_module; load('integrations.runtime')",
            "__import__('common.ion_release.release')", "__import__(requested_module)",
            "import importlib; importlib.import_module('..runtime', __package__)",
            "import importlib; importlib.import_module('...common', __package__)",
            "try:\n import common.ion_release.release\nexcept ImportError:\n import numpy",
        )
        for source in rejected:
            with self.subTest(source=source):
                self.assertTrue(core_boundary_errors(source, "msplatform.analysis.example", dependencies={"numpy"}))

    def test_path_loaders_and_environment_fallbacks_are_rejected(self):
        rejected = (
            "from importlib.util import spec_from_file_location as load; load('x', file_path)",
            "import importlib.machinery as loaders; loaders.SourceFileLoader('x', file_path)",
            "import imp; imp.load_source('x', file_path)", "import zipimport; zipimport.zipimporter(file_path)",
            "import runpy; runpy.run_path(file_path)", "exec(source)",
            "import os; os.getenv('SIMION_HOME')", "from os import environ as env; root = env['HOME']",
            "import sys; sys.path.insert(0, checkout)", "import shutil; shutil.which('pwsh')",
            "import platform; platform.system()", "import subprocess", "import ctypes",
            "import sys; is_windows = sys.platform == 'win32'", "import os; is_windows = os.name == 'nt'",
            "from importlib.util import find_spec; find_spec('common')",
        )
        for source in rejected:
            with self.subTest(source=source):
                self.assertTrue(core_boundary_errors(source, "msplatform.analysis.example", dependencies=set()))

    def test_solidworks_host_access_is_limited_to_actual_adapters(self):
        source = "import ctypes, os, pythoncom, winreg; value = os.environ['ProgramData']"
        for module in SOLIDWORKS_HOST_ADAPTERS:
            with self.subTest(allowed=module):
                self.assertEqual(core_boundary_errors(source, module, dependencies={"pythoncom"}), [])
        for module in ("msplatform.exporters.mr_cad_pose", "msplatform.exporters.step", "msplatform.exporters.operations"):
            with self.subTest(rejected=module):
                errors = core_boundary_errors(source, module, dependencies=set())
                self.assertTrue(any("imports optional application machinery" in error for error in errors))
                self.assertTrue(any("host/process machinery" in error for error in errors))
                self.assertTrue(any("host/search-path state" in error for error in errors))

    def test_named_mr_restart_thread_environment_does_not_allow_host_or_search_path_probes(self):
        source = """
import os
def parallel_global_l0_family_search():
    thread_limits = {}
    for variable in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
        if variable not in os.environ:
            os.environ[variable] = "1"
        thread_limits[variable] = os.environ[variable]
"""
        module = "msplatform.workflows.mr_design"
        self.assertEqual(core_boundary_errors(source, module, dependencies=set()), [])
        for other in ("msplatform.workflows.other", "msplatform.analysis.example",
                      "msplatform.components.multi_reflection_tof.mirror_l0"):
            with self.subTest(module=other):
                self.assertTrue(core_boundary_errors(source, other, dependencies=set()))
        rejected = (
            source.replace("parallel_global_l0_family_search", "other_function"),
            source.replace('"OMP_NUM_THREADS"', '"PATH"'),
            source + '\n    value = os.environ["PATH"]\n',
            source + '\n    value = os.getenv("HOME")\n',
            source.replace("import os", "import os, sys") + '\n    sys.path.append(author_checkout)\n',
            'import os; value = os.environ["OMP_NUM_THREADS"]',
        )
        for invalid in rejected:
            with self.subTest(source=invalid):
                self.assertTrue(core_boundary_errors(invalid, module, dependencies=set()))

    def test_declared_third_party_and_canonical_relative_imports_are_allowed(self):
        source = """
from pathlib import Path
from ..contracts.particle_physics import AMU_KG
from . import helper
import numpy as np
from scipy import stats
import importlib as lib
lib.import_module('.helper', __package__)
"""
        self.assertEqual(core_boundary_errors(source, "msplatform.analysis.example", dependencies={"numpy", "scipy"}), [])

    def test_applications_child_import_does_not_authorize_simion_sibling_access(self):
        module = "msplatform.applications.operations"
        for namespace, child in (
                ("msplatform.backends.simion", "field_closure"),
                ("msplatform.backends.simion", "model"),
                ("msplatform.backends.simion", "model_view_preparation"),
                ("msplatform.adapters.simion", "resources"),
                ("msplatform.adapters.simion", "layout_registration")):
            allowed = (
                f"import {namespace}.{child}; value = {namespace}.{child}.member",
                f"import {namespace}.{child} as preparation; value = preparation.member",
                f"from {namespace} import {child} as preparation; value = preparation.member",
                f"import {namespace}.{child}; preparation = {namespace}.{child}; value = preparation.member",
            )
            for source in allowed:
                with self.subTest(source=source):
                    self.assertEqual(core_boundary_errors(source, module, dependencies=set()), [])
        rejected = (
            "import msplatform.backends.simion.model; track = msplatform.backends.simion.trace_particles; solve_fields = msplatform.backends.simion.solve_fields",
            "import msplatform.backends.simion.model; msplatform.backends.simion.trace_particles()",
            "import msplatform.backends.simion.model; backend = msplatform.backends.simion; backend.solve_fields()",
            "import msplatform.backends.simion.model as preparation; import msplatform.adapters.simion.resources; operation = msplatform.backends.simion.solve_fields",
            "import msplatform.backends.simion.model; operation = msplatform.backends.simion.trace_particles; operation()",
            "import msplatform.adapters.simion.resources; msplatform.adapters.simion.unrelated.solve_fields()",
        )
        for source in rejected:
            with self.subTest(source=source):
                errors = core_boundary_errors(source, module, dependencies=set())
                self.assertTrue(any("applications import exceeds named SIMION model preparation" in error
                                    or "application imports a missing installed adapter owner" in error
                                    for error in errors))
        reverse = "from msplatform.results.simion_layout_registration import validate_structure_report"
        errors = core_boundary_errors(reverse, "msplatform.adapters.simion.layout_registration", dependencies=set())
        self.assertTrue(any("reverse dependency" in error for error in errors))

    def test_installed_outer_domains_follow_explicit_directions(self):
        allowed = (
            ("msplatform.cli", "from msplatform.io.strict_json import load_json_object"),
            ("msplatform.capabilities", "from msplatform.components.rf_multipole import design"),
            ("msplatform.capabilities", "from msplatform.examples import load_example"),
            ("msplatform.backends.simion.geometry", "from msplatform.execution import recovery"),
            ("msplatform.components.single_reflection_oa_tof.design",
             "from msplatform.components.orthogonal_accelerator import sectioned_geometry"),
            ("msplatform.execution.process", "import subprocess; import os; os.environ.get('PATH')"),
            ("msplatform.capabilities", "from msplatform.compute.cad import plan_step_export"),
            ("msplatform.adapters.cadquery.step", "from msplatform.components.rf_multipole import geometry_members"),
            (SOLIDWORKS_VIEWER_WORKER, "from msplatform.execution.recorded_file_removal import write_json_atomic"),
            ("msplatform.adapters.cadquery.step", "import cadquery; from OCP.Precision import Precision"),
            ("msplatform.adapters.solidworks.session", "import pythoncom"),
            ("msplatform.compute.api", "from msplatform.applications.mr_cad_delivery import deliver_mr_cad"),
            ("msplatform.applications.mr_cad_worker", "from msplatform.execution import process_transport"),
            ("msplatform.applications.model_execution", "from msplatform.execution import owner"),
            ("msplatform.applications.ip_diagnostics", "from msplatform.visualization.ip_extraction_force_budget import build_force_budget_figure"),
            ("msplatform.visualization.ip_extraction_force_budget", "from msplatform.analysis.ip_extraction_force_budget import TERMS"),
            ("msplatform.applications.simion", "from msplatform.execution import run_session"),
            ("msplatform.applications.simion_model_execution", "from msplatform.execution import run_session"),
            ("msplatform.applications.operations", "from msplatform.backends.simion import model"),
            (SOLIDWORKS_VIEWER_WORKER, "import subprocess; import os; child = os.environ.copy()"),
            ("msplatform.results.artifacts", "from msplatform.io.manifest_records import verify_record"),
            ("msplatform.io.file_identity", "import ctypes; import os; supported = os.name == 'nt'"),
            ("msplatform.io.manifest_records", "import os; windows = os.name == 'nt'"),
        )
        for module, source in allowed:
            with self.subTest(module=module, source=source):
                self.assertEqual(core_boundary_errors(source, module, dependencies={"cadquery", "OCP", "pythoncom"}), [])
        rejected = (
            ("msplatform.io.strict_json", "from msplatform.cli import main"),
            ("msplatform.contracts.clock", "from msplatform.execution import recovery"),
            ("msplatform.results.artifacts", "from msplatform.execution import owner"),
            ("msplatform.results.artifacts", "import subprocess"),
            ("msplatform.analysis.example", "from msplatform.results import open_artifact"),
            ("msplatform.io.file_identity", "import subprocess"),
            ("msplatform.io.file_identity", "import winreg"),
            ("msplatform.io.file_identity", "import os; os.environ.get('PATH')"),
            ("msplatform.io.manifest_records", "import ctypes"),
            ("msplatform.io.other", "import os; os.name"),
            ("msplatform.assembly.layout", "from msplatform.components.rf_multipole import design"),
            ("msplatform.components.rf_multipole.design", "from msplatform.backends import simion"),
            ("msplatform.execution.process", "from msplatform.components import rf_multipole"),
            ("msplatform.execution.process", "from msplatform import capabilities"),
            ("msplatform.capabilities", "import subprocess"),
            ("msplatform.backends.simion.geometry", "import subprocess"),
            ("msplatform.execution.process", "import common.host_resource_scheduler"),
            ("msplatform.examples", "from msplatform import capabilities"),
            ("msplatform.unreviewed.entry", "import math"),
            ("msplatform.capabilities", "from msplatform.components import unreviewed"),
            ("msplatform.capabilities", "from msplatform.backends import unreviewed"),
            ("msplatform.contracts.clock", "import importlib; importlib.import_module('msplatform.execution')"),
            ("msplatform.execution.process", "import runpy; runpy.run_path(author_script)"),
            ("msplatform.analysis.example", "from msplatform.exporters import step"),
            ("msplatform.components.rf_multipole.design", "import cadquery"),
            ("msplatform.components.cad_geometry", "import cadquery"),
            ("msplatform.compute.cad", "from OCP.Precision import Precision"),
            ("msplatform.contracts.clock", "import pythoncom"),
            ("msplatform.exporters.step", "from msplatform import applications"),
            ("msplatform.exporters.unreviewed", "import math"),
            ("msplatform.applications.mr_cad_delivery", "from msplatform.compute.api import calculate"),
            ("msplatform.inputs.mr_operations", "from msplatform.applications.mr_cad_delivery import deliver_mr_cad"),
            ("msplatform.adapters.solidworks.mr_delivery", "from msplatform.execution import process_transport"),
            ("msplatform.applications.unreviewed", "import subprocess"),
            ("msplatform.visualization.ip_extraction_force_budget", "from msplatform.applications.ip_diagnostics import export_force_budget"),
            ("msplatform.analysis.ip_extraction_force_budget", "from msplatform.visualization.ip_extraction_force_budget import build_force_budget_figure"),
            (SOLIDWORKS_VIEWER_WORKER, "import ctypes"),
            (SOLIDWORKS_VIEWER_WORKER, "import multiprocessing"),
            (SOLIDWORKS_VIEWER_WORKER, "import sys; sys.path.append(author_checkout)"),
            (SOLIDWORKS_VIEWER_WORKER, "from msplatform.applications.assembly_fields import execute_fields"),
            ("msplatform.applications.operations", "from msplatform.backends.simion.operations import trace_particles"),
            ("msplatform.applications.operations", "import importlib; importlib.import_module('msplatform.backends.simion.operations')"),
            ("msplatform.applications.operations", "import msplatform.backends.simion as simion; simion.trace_particles()"),
            ("msplatform.applications.operations", "import msplatform.backends.simion as simion; simion.solve_fields()"),
            ("msplatform.applications.operations", "from msplatform.backends.simion import trace_particles"),
            ("msplatform.applications.operations", "import importlib; importlib.import_module('msplatform.backends.simion')"),
            ("msplatform.applications.operations", "__import__('msplatform.backends.simion', fromlist=['model'])"),
        )
        for module, source in rejected:
            with self.subTest(module=module, source=source):
                self.assertTrue(core_boundary_errors(source, module, dependencies={"cadquery", "OCP", "pythoncom"}))


if __name__ == "__main__":
    unittest.main()
