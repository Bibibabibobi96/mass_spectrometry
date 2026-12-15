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
COMMON_SCIENTIFIC_DOMAINS = SCIENTIFIC_DOMAINS - {"assembly"}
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
COMPONENT_INFRASTRUCTURE = {"model", "catalog", "geometry_members", "shape_query", "registry", "cad_geometry",
                            "round_rod_geometry"}
ROUND_ROD_GEOMETRY = "msplatform.components.round_rod_geometry"
ROUND_ROD_GEOMETRY_IMPORTS = {ROUND_ROD_GEOMETRY, *(ROUND_ROD_GEOMETRY + "." + name for name in
    ("RoundRodGeometryError", "build_rod_array", "build_round_rod_array", "points_inside_rods"))}
DOMAIN_IMPORTS = {
    **{name: COMMON_SCIENTIFIC_DOMAINS for name in COMMON_SCIENTIFIC_DOMAINS},
    "gas": {"gas", "contracts", "io"},
    "physics": {"physics", "contracts"},
    "fields": {"fields"},
    # Explicit Species validation is a neutral contract consumed by the SI
    # tracer; execution and workflow dependencies remain forbidden here.
    "tracing": {"tracing", "fields", "physics", "contracts", "analysis", "results"},
    # Storage may interpret neutral contracts, but must not depend on execution.
    "storage": {"storage", "contracts", "io"},
    "cli": {"cli", "compute", "inputs", "tracing", "results", "storage", "execution", "io"},
    "__main__": {"cli"},
    "analysis": COMMON_SCIENTIFIC_DOMAINS | {"gas"},
    "assembly": SCIENTIFIC_DOMAINS | {"components"},
    "components": SCIENTIFIC_DOMAINS | {"gas", "components"},
    "execution": COMMON_SCIENTIFIC_DOMAINS | {"execution", "results", "storage"},
    "results": COMMON_SCIENTIFIC_DOMAINS | {"results"},
    "examples": SCIENTIFIC_DOMAINS | {"examples"},
    "adapters": {"adapters", "components", "contracts", "io"},
    "applications": SCIENTIFIC_DOMAINS | {
        "applications", "adapters", "components", "execution", "fields", "gas",
        "inputs", "physics", "results", "storage", "tracing", "visualization",
    },
    "inputs": SCIENTIFIC_DOMAINS | {"components", "inputs", "physics", "results"},
    "capabilities": SCIENTIFIC_DOMAINS | {"capabilities", "components"},
    "compute": {"compute", "analysis", "applications", "components", "contracts", "fields", "inputs",
                "io", "results", "storage", "tracing", "visualization"},
    "visualization": {"analysis", "visualization"},
}
WINDOWS_DIRECT_COPY = "msplatform.io._windows_unbuffered_copy"
HOST_MODULES = {"ctypes", "winreg", "subprocess", "multiprocessing"}
PATH_LOADERS = {"importlib.util.spec_from_file_location", "importlib.machinery.SourceFileLoader",
                "importlib.machinery.SourcelessFileLoader", "importlib.machinery.ExtensionFileLoader",
                "imp.load_source", "imp.load_module", "zipimport.zipimporter", "runpy.run_path", "runpy.run_module"}
ENVIRONMENT_PROBES = {"os.getenv", "os.environ", "os.name", "sys.path", "sys.platform",
                      "shutil.which", "importlib.util.find_spec"}

# Named technical seams remain limited to the members used by their current owners.
SIMION_FIELD_APPLICATION_EDGES = {
    "adapters.simion.assembly_fields": {"__file__", "FIELD_RESOURCES", "_copy_records", "plan_fields_execution"},
    "adapters.simion.downstream_fields_worker": {"DOWNSTREAM_RESOURCES", "run_downstream"},
    "adapters.simion.field_worker": {"__file__", "_run_rebias_operations", "run_field_workbench_operations", "run_member"},
    "adapters.simion.model_execution": {"validate_model_clock"},
}
SIMION_DOWNSTREAM_WORKER_EDGES = {
    "execution.context": {"ExecutionContext"},
    "execution.processes": {"inherited_host_token"},
    "execution.recorded_file_removal": {"write_json_atomic"},
}
SIMION_RF_APPLICATION_EDGES = {
    "adapters.simion.assembly_fields": {"_copy_records"},
    "adapters.simion.field_worker": {"__file__", "run_rf_field_lua"},
    "adapters.simion.model_execution": {"validate_model_clock", "_require_materializer"},
    "adapters.simion.native_surface_state": {"__file__"},
    "adapters.simion.rf_fields": {"__file__", "_domain_labels", "_field_contract", "_field_domains", "_mirror_oa",
                                  "_static_surface_mode", "plan_rf_fields", "rf_spatial_identity",
                                  "static_world_operating_identity", "static_world_voltage_vector",
                                  "STATIC_WORLD_OPERATING_REPRESENTATION"},
}
IP_MR_FIELD_APPLICATION_EDGES = {
    "adapters.simion.ip_mr_field_transport": {"_priority_projection", "execute_ip_mr_collision_preparation", "collision_preparation_source_paths"},
    "adapters.simion.model_execution": {"_protected_source"},
    "adapters.simion.native_surface_state": {"__file__"},
    "components.catalog": {"_from_provider"},
}
IP_MR_FIELD_TRANSPORT_EDGES = {

    "execution.resources": {"resource_path"},
    "execution.run_paths": {"project_run_path"},
}
OA_CALCULATION_EDGES = {
    "applications.oa_two_zone_comsol": {
        "components.single_reflection_oa_tof.particle_source": {"validate_particle_source"},
    },
    "applications.oa_two_zone_simion": {
        "adapters.simion.detector_census": {"analyze_simion_log"},
        "adapters.simion.oa_component_pa": {"compile_component_pa_plan"},
        "components.single_reflection_oa_tof.particle_source": {"validate_particle_source"},
    },
}

CLI_OPERATION_EDGES = {
    "applications": {"oa_midgrid_comparison", "rf_stationary", "rf_stationary_samples", "rf_transport_analysis"},
    "applications.assembly": {"verify_assembly_plan_file", "write_assembly_plan"},
    # Read-only operator inventory (including explicitly selected history);
    # the CLI keeps parsing/rendering, not native PA or Store internals.
    "applications.artifact_layout_verification": {"run_layout_verification", "LayoutUsageError"},
    "applications.connection": {"verify_port_connection_file", "write_port_connection_validation"},
    "applications.mr_event_report": {"write_recorded_event_report"},
    "applications.oa_three_zone_design": {
        "write_working_point_design", "write_ideal_resolved_design", "write_c3_control_family",
        "write_c3_variant_design",
    },
    "applications.oa_recorded_axis": {"compare_recorded_axis_sources"},
    "applications.oa_recorded_c3": {"compare_recorded_c3_sources"},
    "applications.oa_recorded_locked_prediction": {"compare_recorded_locked_prediction"},
    "applications.oa_recorded_aperture": {
        "compare_recorded_full_flight_apertures", "compare_recorded_pre_pulse_apertures",
    },
    "applications.oa_design": {"prepare_oa_ion11_source"},
    "applications.oa_midgrid": {"evaluate_midgrid_point"},
    "applications.oa_focus_model": {"prepare_focus_design"},
    "applications.tracing": {"inspect_results"},
    # The sole explicit export owns source custody, destination and publication.
    "applications.results_export": {"export_csv"},
    "components.rf_multipole": {"stationary_field_sampling"},
    "components.single_reflection_oa_tof.field_diagnostics": {"OaDiagnosticSourceAnchor", "OaSweepSource"},
    "contracts.rf_stationary_samples": {"SAMPLE_COLUMNS", "StationaryFieldContractError"},
}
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
OA_JOINT_DESIGN_COMPONENT_EDGES = {
    "design_compilation": {
        "components.orthogonal_accelerator.accelerator_time_focus": {"accelerator_state", "focus_drift_mm"},
    },
    "finite_interval_design_compiler": {
        "components.orthogonal_accelerator.accelerator_time_focus": {
            "accelerator_state", "linear_phase_space_timing_coefficients", "match_finite_phase_space_interval",
        },
    },
}
CAPABILITY_ROOT_PLANNERS = {
    "compute.capability_planning": {"select_capability_plan"},
    "applications.capability_planning": {"select_native_capability_plan", "validate_native_trace_plan"},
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
    if parts[1] == "adapters" and len(parts) > 2 and parts[2] not in {"cadquery", "comsol", "simion"}:
        return f"undeclared installed adapter: {module}"
    return None


def _target_error(target: str, dependencies: set[str], source_domain: str, source_module: str) -> str | None:
    parts = target.split(".")
    if parts[0] == "msplatform":
        if source_module == ROUND_ROD_GEOMETRY:
            return f"neutral round-rod geometry must not depend on installed domain: {target}"
        if target.startswith(ROUND_ROD_GEOMETRY + ".") and target not in ROUND_ROD_GEOMETRY_IMPORTS:
            return f"undeclared round-rod geometry import: {target}"
        if error := _namespace_error(target):
            return error
        source_parts = source_module.split(".")
        if (len(source_parts) > 2 and source_parts[1] == "adapters"
                and len(parts) > 2 and parts[1] == "adapters"
                and {source_parts[2], parts[2]} == {"simion", "comsol"}):
            return f"adapter imports another technology: {target}"
        if source_module == "msplatform.cli" and _named_import_edge(target, CLI_OPERATION_EDGES):
            return None
        if source_module == "msplatform.adapters.simion.rf_stationary_samples" and target in {
                "msplatform.execution.run_paths", "msplatform.execution.run_paths.project_run_path"}:
            return None
        if source_module == "msplatform.adapters.simion.gas_runtime" and target in {
                "msplatform.gas.field", "msplatform.gas.field.GasField"}:
            return None
        if (len(parts) > 1 and source_domain in {"applications", "compute", "adapters", "inputs"}
                and parts[1] in {"backends", "workflows"}):
            return f"{source_domain} imports a retired execution or technology owner: {target}"
        if (source_module == "msplatform.applications.assembly_fields"
                and _named_import_edge(target, SIMION_FIELD_APPLICATION_EDGES)
                or source_module == "msplatform.adapters.simion.downstream_fields_worker"
                and _named_import_edge(target, SIMION_DOWNSTREAM_WORKER_EDGES)
                or source_module == "msplatform.applications.rf_fields"
                and _named_import_edge(target, SIMION_RF_APPLICATION_EDGES)
                or source_module == "msplatform.applications.ip_mr_fields"
                and _named_import_edge(target, IP_MR_FIELD_APPLICATION_EDGES)
                or source_module == "msplatform.adapters.simion.ip_mr_field_transport"
                and _named_import_edge(target, IP_MR_FIELD_TRANSPORT_EDGES)
                or _named_import_edge(target, OA_CALCULATION_EDGES.get(source_module.removeprefix("msplatform."), {}))):
            return None
        if source_module == "msplatform.applications.native_tracing" and target in {
                "msplatform.adapters.simion.assembly_fields", "msplatform.adapters.simion.assembly_fields.plan_fields_execution"}:
            return None
        if (source_domain == "assembly" and len(parts) > 2 and parts[:2] == ["msplatform", "components"]
                and parts[2] not in COMPONENT_INFRASTRUCTURE):
            oa_module = source_module.removeprefix("msplatform.assembly.models.oa_tof.")
            if (oa_module in OA_IDEAL_COMPONENT_CONSUMERS and _named_import_edge(target, OA_IDEAL_ACCELERATOR_API)
                    or _named_import_edge(target, OA_JOINT_DESIGN_COMPONENT_EDGES.get(oa_module, {}))):
                return None
            if source_module == "msplatform.assembly.models.mr_static_field" and target in {
                    "msplatform.components.multi_reflection_tof.voltage_authority",
                    "msplatform.components.multi_reflection_tof.voltage_authority.PS_GROUPS"}:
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
        allowed = DOMAIN_IMPORTS.get(source_domain, set())
        if source_domain == "applications" and parts[1:2] == ["adapters"] and len(parts) > 3:
            owner = CORE_ROOT.joinpath(*parts[1:4])
            if not (owner.is_dir() or owner.with_suffix(".py").is_file()):
                return f"application imports a missing installed adapter owner: {target}"
        if source_module == "msplatform.adapters.simion.detector_census" and target in {
                "msplatform.analysis.detector_census", "msplatform.analysis.detector_census.analyze_detector_census"}:
            return None
        stage_execution_edges = {
            "field_worker": {
                "execution.context": {"ExecutionContext"},
                "execution.processes": {"ProcessExecutionError", "run_observed_process", "inherited_host_token"},
                "execution.recorded_file_removal": {"write_json_atomic"},
                "execution.native_artifact_controls": {"current_native_artifact_scope", "protect_native_controls"},
                "execution.owner": {"current_managed_native_store"},
                "execution.run_paths": {"project_run_path"},

            },
            "geometry_execution": {

                "execution.resources": {"resource_path"},
                "execution.run_session": {"RunSession"},
            },
            "model_execution": {"execution.resources": {"resource_path"}},
        }
        if source_module.startswith("msplatform.adapters.simion."):
            stage = source_module.rsplit(".", 1)[-1]
            if _named_import_edge(target, stage_execution_edges.get(stage, {})):
                return None
        if source_module == "msplatform.adapters.simion.native_completion" and (
                target == "msplatform.execution" or ".".join(parts[:3]) in {
                    "msplatform.execution.retention", "msplatform.execution.artifact_retention"}):
            return None
        if source_module == "msplatform.adapters.simion.workbench_seed" and target in {
                "msplatform.execution.retention", "msplatform.execution.retention.classify_file",
                "msplatform.execution.retention.file_record", "msplatform.execution.retention.verify_record"}:
            return None
        if source_module.startswith("msplatform.adapters.comsol."):
            allowed = allowed | {"assembly", "execution", "physics", "results", "storage"}
        if source_module == "msplatform.compute.cad":
            allowed = allowed | {"assembly", "execution", "applications", "adapters"}
        if source_module == "msplatform.capabilities" and _named_import_edge(target, CAPABILITY_ROOT_PLANNERS):
            return None
        if source_module == "msplatform.compute.capability_planning":
            allowed = allowed - {"applications"}
        # The named OA model builds neutral SI field regions, without a tracer.
        if source_module == "msplatform.components.orthogonal_accelerator.ideal_field" and target in {
                "msplatform.fields", "msplatform.fields.FieldRegion",
                "msplatform.fields.PiecewiseUniformField"}:
            return None
        if len(parts) > 1 and parts[1] not in allowed:
            return f"{source_domain} imports a reverse dependency: {target}"
        return None
    if parts[0] in {"common", "projects", "integrations", "research", "presets"}:
        return f"scientific core imports a repository owner: {target}"
    if parts[0] in {"cadquery", "OCP"} and not source_module.startswith("msplatform.adapters.cadquery."):
        return f"{source_domain} imports optional CAD kernel: {target}"
    if parts[0] in {"win32com", "pythoncom", "pywintypes"}:
        return f"{source_domain} imports optional application machinery: {target}"
    if (parts[0] in HOST_MODULES and source_domain != "execution"
            and not (source_module in {"msplatform.io.file_identity", "msplatform.io.file_lock"} and parts[0] == "ctypes")
            and not (source_module == WINDOWS_DIRECT_COPY and target == "subprocess")):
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
                and not (name == "os.name" and module in {"msplatform.io.file_identity", "msplatform.io.file_lock", "msplatform.io.manifest_records", "msplatform.storage.store"})
                and not (module == WINDOWS_DIRECT_COPY and name == "os.name")
                and not (source_domain == "applications" and name == "os.environ")):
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
            if target in neutral or target in ROUND_ROD_GEOMETRY_IMPORTS:
                continue
            path = target.split(".")
            if (len(path) > 2 and path[:2] == ["msplatform", "components"] and path[2] != provider
                    and path[2] != "shape_query"):
                if path[2] not in declarations[provider]:
                    errors.append(f"{module}: undeclared provider dependency {provider} -> {path[2]}")
    return sorted(set(errors))


class ScientificCoreBoundaryTests(unittest.TestCase):
    def test_windows_direct_copy_leaf_does_not_open_other_host_dependencies(self):
        leaf_only = "import subprocess\nimport os\nwindows = os.name == 'nt'"
        self.assertEqual(core_boundary_errors(leaf_only, WINDOWS_DIRECT_COPY, dependencies=set()), [])
        for module in ("msplatform.io.immutable_inventory", "msplatform.io.unrelated",
                       "msplatform.adapters.simion.pa_family_records"):
            with self.subTest(module=module):
                errors = core_boundary_errors(leaf_only, module, dependencies=set())
                self.assertTrue(any("imports host/process machinery: subprocess" in item for item in errors))
                self.assertTrue(any("probes host/search-path state: os.name" in item for item in errors))
        for forbidden in ("import winreg", "from subprocess import Popen", "import os; os.getenv('PATH')"):
            with self.subTest(forbidden=forbidden):
                self.assertTrue(core_boundary_errors(forbidden, WINDOWS_DIRECT_COPY, dependencies=set()))
        self.assertTrue(core_boundary_errors(
            "from msplatform.execution.cache_generation import generation_input",
            "msplatform.adapters.simion.standalone_pa_response_set", dependencies=set()))

    def test_capability_binding_hides_only_composition_dependencies(self):
        from msplatform.capabilities import capabilities

        def query(operation, **arguments):
            return capabilities(dict(schema_version=1, operation=operation, arguments=arguments))

        for operation, name, missing in (
            ("compile_geometry", "msplatform.applications.capability_planning.plan_simion_geometry", ["assembly", "numerics"]),
            ("prepare_model", "msplatform.applications.capability_planning.plan_simion_model",
             ["compiled", "components_resolved", "drive", "physics"]),
            ("solve_fields", "msplatform.applications.capability_planning.plan_simion_fields", ["model", "numerics"]),
            ("build_geometry", "msplatform.applications.capability_planning._plan_geometry_build",
             ["compiled", "run_directory", "seed_record", "native_path_resource"]),
        ):
            with self.subTest(operation=operation):
                result = query(operation)
                self.assertEqual((result["contract_status"], result["validator"], result["missing_arguments"]),
                                 ("insufficient_request", name, missing))
        for reserved in ("birth_authority_validator", "discovery_resolver", "neutral_field_admission",
                         "ip_mr_field_admission", "focus_authority_validator", "rf_ip_hs1_admission",
                         "ip_mr_hs1_admission", "neutral_ip_hs1_admission"):
            with self.subTest(reserved=reserved):
                forged = {reserved: lambda *_: self.fail("caller-supplied admission ran")}
                missing = query("trace", **forged)
                self.assertEqual((missing["contract_status"], missing["missing_arguments"]),
                                 ("insufficient_request", ["model"]))
                rejected = query("trace", model=object(), **forged)
                self.assertEqual(rejected["reason"], {"type": "ValueError",
                                 "message": "trace planning uses the registered producer admissions"})

    def test_reference_domains_preserve_dependency_direction(self):
        allowed = (
            ("msplatform.physics.reference", "from msplatform.contracts.particle_physics import AMU_KG"),
            ("msplatform.inputs.reference_trace_contract", "from msplatform.physics import CONSTANTS"),
            ("msplatform.tracing", "from msplatform.fields import FieldProvider"),
            ("msplatform.capabilities", "from msplatform.compute.capability_planning import select_capability_plan"),
            ("msplatform.compute.capability_planning", "from msplatform.tracing import preflight"),
            ("msplatform.applications.capability_planning",
             "from msplatform.adapters.simion.tracing_execution import plan_tracing_execution"),
            ("msplatform.applications.capability_planning",
             "from msplatform.applications.native_tracing_admission import validate_birth_authority"),
            ("msplatform.applications.native_tracing", "from msplatform.inputs.native_trace_request import NativeTraceRequest"),
            ("msplatform.components.orthogonal_accelerator.ideal_field",
             "from msplatform.fields import FieldRegion, PiecewiseUniformField"),
            ("msplatform.tracing", "from msplatform.physics import GasEnvironment"),
            ("msplatform.results.particle_data", "from msplatform.analysis.particle_census import partition_cohort"),
            ("msplatform.applications.reference_trace", "from msplatform.storage import ArtifactStore"),
            ("msplatform.applications.reflectron_compensation", "from msplatform.storage import ArtifactStore"),
            ("msplatform.storage.store", "import os; windows = os.name == 'nt'"),
            ("msplatform.storage.store", "from msplatform.io.file_lock import process_file_lock"),
            ("msplatform.storage.store", "from msplatform.contracts.native_process_receipt import validate_job_receipt"),
            ("msplatform.__main__", "from msplatform.cli import main"),
            ("msplatform.adapters.comsol.model_execution", "from msplatform.execution.owner import run_managed_stage"),
        )
        rejected = (
            ("msplatform.physics.reference", "from msplatform.storage import ArtifactStore"),
            ("msplatform.fields", "from msplatform.tracing import ParticleTracer"),
            ("msplatform.fields", "from msplatform.components.orthogonal_accelerator import ideal_field"),
            ("msplatform.capabilities", "from msplatform.tracing import ScipyParticleTracer"),
            ("msplatform.capabilities", "from msplatform.adapters.simion.tracing_execution import plan_tracing_execution"),
            ("msplatform.capabilities", "from msplatform.applications.native_tracing_admission import validate_birth_authority"),
            ("msplatform.applications.capability_planning", "from msplatform.compute.capability_planning import select_capability_plan"),
            ("msplatform.compute.capability_planning",
             "from msplatform.applications.native_tracing_admission import validate_birth_authority"),
            ("msplatform.compute.capability_planning",
             "from msplatform.applications.assembly_fields import admit_split_field_facts"),
            ("msplatform.compute.capability_planning",
             "from msplatform.assembly.models.oa_tof.split_geometry import split_geometry_facts_if_selected"),
            ("msplatform.compute.capability_planning",
             "from msplatform.adapters.simion.geometry_plan import plan_geometry_build"),
            ("msplatform.compute.capability_planning",
             "from msplatform.applications.simion_tracing_execution import execute_tracing"),
            ("msplatform.components.orthogonal_accelerator.ideal_field", "from msplatform.tracing import preflight"),
            ("msplatform.tracing", "from msplatform.compute.api import calculate"),
            ("msplatform.analysis.spectra.mass_spectrum", "from msplatform.results.mass_spectrum import write_mass_spectrum_tables"),
            ("msplatform.visualization.mass_spectrum", "from msplatform.storage import ArtifactStore"),
            ("msplatform.inputs.reference_trace_contract", "from msplatform.compute import reference_trace"),
            ("msplatform.results.particle_data", "from msplatform.storage import ArtifactStore"),
            ("msplatform.workflows.unrelated", "from msplatform.storage import ArtifactStore"),
            ("msplatform.analysis.reflectron_compensation", "from msplatform.storage import ArtifactStore"),
            ("msplatform.analysis.reflectron_compensation", "from msplatform.inputs.tracing_author import read_trace_author"),
            ("msplatform.storage.other", "import os; windows = os.name == 'nt'"),
            ("msplatform.storage.other", "from msplatform.execution.file_lock import process_file_lock"),
            ("msplatform.storage.store", "from msplatform.execution import recovery"),
            ("msplatform.storage.store", "from msplatform.execution.native_artifact_controls import validate_native_job_receipt"),
            ("msplatform.storage.store", "from msplatform.execution.native_artifact_controls import reconcile_native_receipt"),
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

    def test_joint_oa_design_only_consumes_its_named_physics_operations(self):
        source = "from msplatform.components.orthogonal_accelerator.accelerator_time_focus import focus_drift_mm"
        root = "msplatform.assembly.models.oa_tof."
        self.assertEqual(core_boundary_errors(source, root + "design_compilation", dependencies=set()), [])
        self.assertTrue(core_boundary_errors(source, root + "finite_interval_design_compiler", dependencies=set()))
        self.assertTrue(core_boundary_errors(source, "msplatform.assembly.unrelated", dependencies=set()))

    def test_shape_query_is_neutral_without_allowing_provider_imports(self):
        source = "from msplatform.components.shape_query import query_members"
        self.assertEqual(core_boundary_errors(source, "msplatform.assembly.example", dependencies=set()), [])
        provider = "from msplatform.components.orthogonal_accelerator.geometry_members import iter_geometry_members"
        self.assertTrue(any("provider-specific physics" in error for error in
                            core_boundary_errors(provider, "msplatform.assembly.example", dependencies=set())))
        dynamic = "import importlib; importlib.import_module(name)"
        self.assertTrue(any("unresolved dynamic import" in error for error in
                            core_boundary_errors(dynamic, "msplatform.adapters.comsol.example", dependencies=set())))

    def test_round_rod_geometry_is_a_neutral_leaf_not_a_provider_alias(self):
        consumer = "msplatform.components.rf_multipole.compile_design_request"
        allowed = "from msplatform.components.round_rod_geometry import build_rod_array"
        self.assertEqual(component_dependency_errors({consumer: allowed}, dict(PROVIDER_DEPENDENCIES)), [])
        invalid = "from msplatform.components.round_rod_geometry import private_alias"
        self.assertTrue(component_dependency_errors({consumer: invalid}, dict(PROVIDER_DEPENDENCIES)))
        self.assertTrue(core_boundary_errors(invalid, "msplatform.adapters.simion.example", dependencies=set()))
        provider = "from msplatform.components.ion_processor import guide_interface"
        self.assertTrue(core_boundary_errors(provider, ROUND_ROD_GEOMETRY, dependencies=set()))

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
            errors.extend(f"{path.relative_to(REPO_ROOT)}:{error}" for error in core_boundary_errors(
                path.read_text(encoding="utf-8"), module, is_package=path.name == "__init__.py",
                dependencies=selected_dependencies))
        self.assertEqual(errors, [])

    def test_gas_layer_has_only_explicit_pure_dependencies(self):
        self.assertEqual(core_boundary_errors("from msplatform.gas.field import prepare_gas_field",
                         "msplatform.components.dual_cone_tandem_quadrupole.gas_field", dependencies=set()), [])
        self.assertEqual(core_boundary_errors("from msplatform.gas.field import GasField",
                         "msplatform.adapters.simion.gas_runtime", dependencies=set()), [])
        self.assertTrue(core_boundary_errors("from msplatform.gas.field import prepare_gas_field",
                        "msplatform.inputs.ip_native_inputs", dependencies=set()))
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

    def test_retired_application_machinery_stays_forbidden(self):
        source = "import ctypes, os, pythoncom, winreg; value = os.environ['ProgramData']"
        for module in ("msplatform.adapters.solidworks.session", "msplatform.exporters.mr_cad_pose", "msplatform.exporters.step", "msplatform.exporters.operations"):
            with self.subTest(rejected=module):
                errors = core_boundary_errors(source, module, dependencies=set())
                self.assertTrue(any("imports optional application machinery" in error for error in errors))
                self.assertTrue(any("host/process machinery" in error for error in errors))
                self.assertTrue(any("host/search-path state" in error for error in errors))

    def test_technology_adapters_do_not_import_each_other(self):
        for module, source in (
            ("msplatform.adapters.comsol.example", "import msplatform.adapters.simion.field_worker"),
            ("msplatform.adapters.simion.example", "import msplatform.adapters.comsol.resources"),
            ("msplatform.adapters.simion.example", "from msplatform.adapters.comsol import resources"),
            ("msplatform.adapters.comsol.example", "import importlib; importlib.import_module('msplatform.adapters.simion.resources')"),
        ):
            with self.subTest(module=module, source=source):
                self.assertTrue(core_boundary_errors(source, module, dependencies=set()))
        for module, source in (
            ("msplatform.adapters.comsol.example", "from msplatform.adapters.comsol import resources"),
            ("msplatform.adapters.simion.example", "from msplatform.adapters.simion import resources"),
            ("msplatform.applications.example", "from msplatform.storage import ArtifactStore"),
        ):
            with self.subTest(module=module, source=source):
                self.assertEqual(core_boundary_errors(source, module, dependencies=set()), [])

    def test_retired_mr_restart_owner_has_no_environment_exemption(self):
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
        self.assertTrue(core_boundary_errors(source, module, dependencies=set()))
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

    def test_application_adapter_access_requires_the_actual_owner(self):
        module = "msplatform.applications.simion_operations"
        for child in ("prepared_model", "resources"):
            allowed = (
                f"import msplatform.adapters.simion.{child}; value = msplatform.adapters.simion.{child}.member",
                f"from msplatform.adapters.simion import {child} as adapter; value = adapter.member",
            )
            for source in allowed:
                with self.subTest(source=source):
                    self.assertEqual(core_boundary_errors(source, module, dependencies=set()), [])
        rejected = (
            "from msplatform.backends.simion import solve_fields",
            "from msplatform.workflows import simion_field_reference",
            "import msplatform.adapters.simion.resources; msplatform.adapters.simion.unrelated.solve_fields()",
            "import msplatform.adapters.simion.prepared_model; backend = msplatform.backends.simion; backend.solve_fields()",
        )
        for source in rejected:
            with self.subTest(source=source):
                self.assertTrue(core_boundary_errors(source, module, dependencies=set()))
        for domain in ("analysis", "components.orthogonal_accelerator", "adapters.simion.frontend", "results.model"):
            with self.subTest(domain=domain):
                errors = core_boundary_errors("from msplatform.applications import oa_focus_model",
                                              "msplatform." + domain, dependencies=set())
                self.assertTrue(any("reverse dependency" in error for error in errors))

    def test_native_trace_input_and_application_reject_reverse_layer_edges(self):
        for module in ("inputs.native_trace_request", "inputs.tracing_author", "inputs.native_trace_contract",
                       "inputs.oa_focus_request", "inputs.oa_mr", "inputs.mr_operations"):
            with self.subTest(module=module):
                source = CORE_ROOT.joinpath(*module.split(".")).with_suffix(".py").read_text(encoding="utf-8")
                self.assertEqual(core_boundary_errors(source, "msplatform." + module, dependencies={"jsonschema"}), [])
        for module in ("applications.oa_focus_adjustment", "applications.oa_focus_field_contrast", "applications.oa_mr",
                       "applications.mr_analysis", "applications.cad_execution"):
            with self.subTest(module=module):
                source = CORE_ROOT.joinpath(*module.split(".")).with_suffix(".py").read_text(encoding="utf-8")
                errors = core_boundary_errors(source, "msplatform." + module, dependencies={"numpy", "jsonschema"})
                self.assertFalse(any("msplatform.compute" in error for error in errors), errors)
        edges = (
            ("inputs.tracing_author", "from msplatform.compute.api import NativeTraceRequest"),
            ("inputs.native_trace_request", "from msplatform.applications.native_tracing import run_native_trace"),
            ("applications.native_tracing", "from msplatform.compute import native_trace"),
            ("applications.native_tracing", "from msplatform.compute.api import NativeTraceRequest"),
            ("applications.oa_focus_adjustment", "from msplatform.compute.api import calculate"),
            ("applications.oa_mr", "from msplatform.compute import oa_mr"),
            ("applications.mr_operating_point", "from msplatform.compute.api import calculate"),
            ("applications.cad_execution", "from msplatform.compute.cad import CadExportRequest"),
        )
        for module, source in edges:
            with self.subTest(module=module, source=source):
                errors = core_boundary_errors(source, "msplatform." + module, dependencies=set())
                self.assertTrue(any("reverse dependency" in error for error in errors), errors)

    def test_cli_csv_export_only_admits_the_public_operation(self):
        module = "msplatform.applications.results_export"
        allowed = f"from {module} import export_csv"
        self.assertEqual(core_boundary_errors(allowed, "msplatform.cli", dependencies=set()), [])
        for source, owner in (
            (f"from {module} import _claim_publication", "msplatform.cli"),
            (f"from {module} import _export_destination", "msplatform.cli"),
            ("from msplatform.adapters.simion.dual_cone_trajectory import read_terminal_rows", "msplatform.cli"),
            ("from msplatform.cli import main", module),
        ):
            with self.subTest(source=source, owner=owner):
                self.assertTrue(core_boundary_errors(source, owner, dependencies=set()))

    def test_retired_domains_are_rejected_even_without_imports(self):
        for module in ("msplatform.backends", "msplatform.backends.simion.geometry",
                       "msplatform.workflows", "msplatform.workflows.mr_design"):
            with self.subTest(module=module):
                self.assertTrue(core_boundary_errors("import math", module, dependencies=set()))

    def test_cli_layout_uses_only_the_named_inventory_action(self):
        module = "msplatform.applications.artifact_layout_verification"
        allowed = f"from {module} import run_layout_verification, LayoutUsageError"
        self.assertEqual(core_boundary_errors(allowed, "msplatform.cli", dependencies=set()), [])
        for source, owner in (
            (f"from {module} import verify_artifacts_root", "msplatform.cli"),
            (f"from {module} import verify_formal", "msplatform.cli"),
            (f"from {module} import add_layout_verification_arguments", "msplatform.cli"),
            ("from msplatform.adapters.simion.recorded_pa_layout import verify_common_pa_family_cache",
             "msplatform.cli"),
            ("from msplatform.cli import main", module),
        ):
            with self.subTest(source=source, owner=owner):
                self.assertTrue(core_boundary_errors(source, owner, dependencies=set()))

    def test_installed_outer_domains_follow_explicit_directions(self):
        allowed = (
            ("msplatform.cli", "from msplatform.io.strict_json import load_json_object"),
            ("msplatform.capabilities", "from msplatform.components.rf_multipole import design"),
            ("msplatform.capabilities", "from msplatform.applications.capability_planning import validate_native_trace_plan"),
            ("msplatform.capabilities", "from msplatform.applications.capability_planning import select_native_capability_plan"),
            ("msplatform.components.single_reflection_oa_tof.design",
             "from msplatform.components.orthogonal_accelerator import sectioned_geometry"),
            ("msplatform.execution.process", "import subprocess; import os; os.environ.get('PATH')"),
            ("msplatform.compute.capability_planning", "from msplatform.compute.cad import plan_step_export"),
            ("msplatform.adapters.cadquery.step", "from msplatform.components.rf_multipole import geometry_members"),
            ("msplatform.adapters.cadquery.step", "import cadquery; from OCP.Precision import Precision"),
            ("msplatform.applications.simion", "from msplatform.execution import run_session"),
            ("msplatform.applications.simion_model_execution", "from msplatform.execution import run_session"),
            ("msplatform.applications.simion_operations", "from msplatform.adapters.simion import prepared_model"),
            ("msplatform.results.artifacts", "from msplatform.io.manifest_records import verify_record"),
            ("msplatform.io.file_identity", "import ctypes; import os; supported = os.name == 'nt'"),
            ("msplatform.io.manifest_records", "import os; windows = os.name == 'nt'"),
        )
        for module, source in allowed:
            with self.subTest(module=module, source=source):
                self.assertEqual(core_boundary_errors(source, module, dependencies={"cadquery", "OCP", "pythoncom"}), [])
        rejected = (
            ("msplatform.cli", "from msplatform.adapters.comsol.wehnelt_model import build_wehnelt_model"),
            ("msplatform.adapters.simion.field_worker", "from msplatform.execution import unreviewed"),
            ("msplatform.io.strict_json", "from msplatform.cli import main"),
            ("msplatform.contracts.clock", "from msplatform.execution import recovery"),
            ("msplatform.results.artifacts", "from msplatform.execution import owner"),
            ("msplatform.results.component_exit_history", "from msplatform.assembly.ip_mr_connection import validate_component_exit_binding"),
            ("msplatform.analysis.example", "from msplatform.assembly import ip_mr_connection"),
            ("msplatform.contracts.example", "from msplatform.assembly import ip_mr_connection"),
            ("msplatform.execution.example", "from msplatform.assembly import ip_mr_connection"),
            ("msplatform.io.example", "from msplatform.assembly import ip_mr_connection"),
            ("msplatform.particle_release.example", "from msplatform.assembly import ip_mr_connection"),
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
            ("msplatform.compute.api", "from research.reference_trace import defaults"),
            ("msplatform.inputs.example", "import presets"),
            ("msplatform.applications.example", "import importlib; importlib.import_module('presets')"),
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
            ("msplatform.applications.unreviewed", "import subprocess"),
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
