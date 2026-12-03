"""Installed MATLAB and launcher sources for COMSOL backend operations.

MATLAB reserves a folder named ``resources`` and will not add it to its search
path. Executable sources therefore use the ordinary ``matlab`` directory.
See https://www.mathworks.com/help/matlab/ref/genpath.html (checked 2026-11-09
against the installed R2025b runtime).
"""
from importlib.resources import files
from pathlib import Path

NATIVE_RESOURCES = frozenset({
    "solve_round_rod_field_screen.m",
    "assembly_mesh_identity.m",
    "assembly_geometry_stage.m", "build_assembly_reference_geometry.m",
    "validate_assembly_reference_selections.m", "classify_assembly_reference_faces.m",
    "assembly_electrostatic_model.m", "verify_assembly_electrostatic_bindings.m",
    "solve_assembly_stationary.m", "read_assembly_stationary_solution.m",
    "solve_assembly_pulse_basis.m", "trace_assembly_particles.m",
    "export_comsol_stationary_field_samples.m", "read_rf_saved_stationary_solution.m",
    "export_assembly_world_scalar_field.m", "sample_scalar_grid_blocks.m",
    "build_and_solve_axisymmetric_gas_flow.m", "run_axisymmetric_gas_flow.m",
    "build_wehnelt_model.m", "phase1_geometry_coil_transverse.m",
    "phase2_electrostatics_coil_transverse.m", "phase4_thermal_emission_coil_transverse.m",
    "load_wehnelt_contract.m", "apply_wehnelt_contract_parameters.m",
    "wehnelt_contract_parameter_bindings.m", "verify_wehnelt_contract_parameters.m",
    "verify_wehnelt_model.m",
    "ms_stage1_ei_source.m", "load_ei_source_contract.m", "comsolstartup.m",
    "verify_ei_source_model.m", "verify_ei_source_parameter_bindings.m", "ei_source_unit_text.m",
    "add_comsol_size_feature.m", "configure_comsol_mesh.m", "read_comsol_mesh_size_controls.m",
    "build_multipole_enclosure.m", "classify_finite_particle_terminal.m",
    "configure_comsol_segment_hybrid_mesh.m", "configure_comsol_stationary_solver.m",
    "create_comsol_grounded_connector.m", "create_multipole_round_rods.m",
    "create_multipole_segmented_round_rods.m", "export_finite_3d_particle_outputs.m",
    "extract_rf_particle_records.m", "plan_rf_exact_birth_releases.m",
    "reextract_finite_3d_transport.m", "solve_finite_3d_transport.m",
    "validate_finite_extraction_context.m", "validate_finite_source_start.m",
    "visit_rf_particle_windows.m", "compare_rf_gui_observations.m",
    "prepare_interface_readiness_run.m",
    "interface_readiness/run_release_construction_gate.m", "mass_filter_reference/run_scan.m",
    "solve_deterministic_rf_quadrupole_particles.m",
    "build_accelerator_grids.m",
    "build_and_export_paired_accelerator_field.m",
    "build_sectioned_geometry.m",
    "solve_mr_corridor_field.m",
    "classify_corridor_conductor_voltage.m",
    "export_corridor_scalar_field.m",
    "export_axis_field_profiles.m", "export_selected_particle_trajectories.m",
    "export_accelerator_transverse_field_uniformity.m",
    "export_accelerator_vector_field_samples.m",
    "oatof_build_accelerator_geometry.m",
    "update_corridor_workpoint_voltages.m",
    "run_paired_accelerator_pulse.m", "oatof_read_cartesian_release.m", "oatof_cpt_solver_policy.m",
    "load_oatof_contract.m", "oatof_paths.m", "configure_oatof_segmented_output.m",
    "oatof_extract_detector_arrivals.m", "oatof_detector_arrival_reducer.m",
    "reextract_oatof_saved_solution.m", "oatof_postprocess_saved_solution.m",
    "oatof_export_detector_events.m", "oatof_particle_plot_view.m",
    "oatof_create_result_nodes.m", "oatof_validate_candidate_solution.m",
    "workspace_paths.m", "resolve_path_identity.m",
})

LAUNCHER_RESOURCES = frozenset({
    "run_comsol_r2025b.ps1", "resolve_comsol_64.ps1",
    "livelink_environment.ps1", "livelink_failure_classification.ps1",
})


def native_resource_path(name: str) -> Path:
    """Return one registered installed MATLAB or launcher resource."""
    if name not in NATIVE_RESOURCES | LAUNCHER_RESOURCES:
        raise ValueError(f"unsupported COMSOL native resource: {name}")
    directory = "launcher" if name in LAUNCHER_RESOURCES else "matlab"
    resource = files("msplatform.adapters.comsol").joinpath(directory, name)
    if not resource.is_file():
        raise FileNotFoundError(f"installed COMSOL native resource is missing: {name}")
    return Path(str(resource))


def native_resource_directory() -> Path:
    """Return the installed directory containing the complete MATLAB closure."""
    resource = files("msplatform.adapters.comsol").joinpath("matlab")
    if not resource.is_dir():
        raise FileNotFoundError("installed COMSOL native resource directory is missing")
    return Path(str(resource))


def native_resource_text(name: str) -> str:
    """Read one registered UTF-8 resource without executing it."""
    return native_resource_path(name).read_text(encoding="utf-8")
