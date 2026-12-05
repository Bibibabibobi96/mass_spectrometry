"""The sole installed source of SIMION templates and native Lua bodies."""
import hashlib
from importlib.resources import files
from pathlib import Path

GEM_TEMPLATES = {
    "flight_tube": "oatof_flight_tube_ground.gem",
    "reflectron": "oatof_reflectron_ideal_10_5.gem",
    "detector": "oatof_detector_ground.gem",
}

NATIVE_RESOURCES = frozenset({
    "native_terminal_recording.lua",
    "collision_hs1_gas.lua", "collision_sds_binding.lua", "rf_ip_gas_selection.lua", "rf_ip_tracing_hs1.lua",
    "mr_transport.lua", "mr_electrode_voltages.lua", "run_iob_flight.lua", "build_native_corridor_iob.lua",
    "mirror_cycle_counter.lua",
    "export_axis_basis.lua",
    "export_axis_field_profiles.lua", "export_accelerator_vector_field_samples.lua",
    "ip_runtime.lua", "ip_build_workbench.lua", "ip_probe_native_field.lua", "ip_extraction_force_audit.lua",
    "native_drive.lua", "generic_scalar_field.lua", "scalar_field_adapter.lua", "carrier_rf_pulse_scalar_field.lua", "split_scalar_field.lua", "ip_mr_scalar_field.lua", "compose_standalone_pa.lua",
    "dual_cone_gas_assisted_transport.lua",
    "audit_rf_field_family.lua", "refine_rf_field_family.lua", "audit_static_operating_pa.lua",
    "export_stationary_field_samples.lua",
    "oatof_analyzer_component.lua",
    "model_drive.lua", "rf_tracing.lua", "oa_focus_observer.lua",
    "build_model_iob.lua",
    "build_field_iob.lua",
    "raw_collision_pa.lua", "create_numerical_background.lua", "reopen_numerical_background.lua",
    "build_tracing_iob.lua",
    "voltage_waveforms.lua", "rf_drive.lua", "pulse_timing_hook.lua", "rf_oatof_frontend_hook.lua",
    'build_dirichlet_patch_operating_pa.lua', 'build_dirichlet_patch_basis.lua', 'export_detached_standalone_pa.lua', 'export_standalone_pa.lua', 'audit_frontend_working_fields.lua', 'audit_downstream_fields.lua',
    "gem2pa_geometry.lua", "build_frontend_geometry.lua", "build_geometry_iob.lua", "iob_core.lua", "build_iob.lua",
    "build_flight_tube_variant.lua", "build_detector_variant.lua", "build_reflectron_variant.lua",
    "build_oatof_iob.lua", "oatof_resolved.lua", "oatof_ideal_grounded.lua", "inspect_native_ideal_grid_rows.lua",
    "build_two_zone_pa.lua", "two_zone_accelerator.gem",
    "oatof_reflectron_ideal_10_5.gem",
    "export_paired_accelerator_field.lua", "paired_accelerator_pulse.lua", "scientific_event_csv.lua",
    "assemble_native_fast_adjust_family.lua", "iob_seed_placeholder_01.pa0",
    "scientific_event_reconciliation.lua", "simion_transport.lua", "build_simion_runtime_iob.lua", "inspect_builtin_quad_reference.lua",
    "inspect_simion_layout_template.lua", "multipole_layout_placeholder.gem", "quad_include.gem", "quad_monolithic.gem",
    "verify_iob_runtime_contract.lua", "verify_iob_runtime_contract.ps1", "verify_oatof_runtime.lua",
    "verify_oa_diagnostic_runtime.ps1", "build_oa_layout_placeholders.lua", "oa_layout_placeholder.gem",
    "ip_native_process_support.ps1", "component_focus_flight_action.ps1",
    "verify_native_corridor_family.lua", "verify_native_corridor_response_bank.lua", "verify_coarse_basis_bank.lua",
    "verify_native_analyzer_coarse_raw.lua", "run_ip_prism_local_case.lua", "ip_prism_local.lua",
    "build_component_focus_pa.lua", "verify_component_focus_pa.lua",
    "compare_static_fields_at_samples.lua", "ip_prism_lens_contact.lua", "build_component_basis.lua",
    "build_component_pa.lua", "remap_pa_electrode_ids.lua", "run_native_corridor_qualification.ps1",
    "run_native_corridor_response_bank.ps1", "run_native_analyzer_coarse_raw.ps1", "rf_field_checkpoint_smoke.ps1",
})


def native_resource_path(name: str) -> Path:
    if name not in NATIVE_RESOURCES:
        raise ValueError(f"unsupported SIMION native resource: {name}")
    resource = files("msplatform.adapters.simion").joinpath("resources", name)
    if not resource.is_file():
        raise FileNotFoundError(f"installed SIMION native resource is missing: {name}")
    return Path(str(resource))


def gem_template_path(role: str, *, source_root: Path | None = None) -> Path:
    """Read the installed resource or an explicit contained frozen source tree.

    An explicit source tree is authoritative: absence never falls back to the
    installed package. Preserve its execution-alias spelling in native argv.
    """
    try:
        name = GEM_TEMPLATES[role]
    except (KeyError, TypeError) as error:
        raise ValueError(f"unsupported downstream GEM role: {role}") from error
    if source_root is None:
        resource = files("msplatform.adapters.simion").joinpath("resources", name)
    else:
        root = Path(source_root).absolute()
        canonical_root = root.resolve(strict=True)
        if not canonical_root.is_dir():
            raise ValueError("frozen SIMION source root must be a directory")
        resource = root / "src/msplatform/adapters/simion/resources" / name
        if not resource.resolve().is_relative_to(canonical_root):
            raise ValueError("SIMION GEM resource escapes the frozen snapshot")
    if not resource.is_file():
        origin = "installed" if source_root is None else "frozen"
        raise FileNotFoundError(f"{origin} SIMION GEM resource is missing: {name}")
    return Path(str(resource))


def gem_template_text(role: str) -> str:
    return gem_template_path(role).read_bytes().decode("utf-8")


STRUCTURAL_SEEDS = {1: (20856, '0b34d1277d4c65f62972e01a82d03705d1691113cbe87c52082d17abdf577917'), 2: (20884, '5a2ef00fd0b490f072af42ca7a23a944115e0f9e700f4a4355489d2a7c9dedb1'), 3: (20912, '358e4f0c9d2a5bac62bd366c4d9bed84e0f015021b51792c8eba0e2a75ae3321'), 4: (20940, '437d67349bccc25b63da2befe79b5c1b78448a150c768277515e6a2adf5f6daa'), 5: (20968, 'b881934c94008d2b3404595d08607e599e63ca712857453d10772a310362f606'), 6: (20996, '82ed6a52a260fea44e1598870da3638559f7a12a9cd5ebad73e0f0e94308a99c'), 7: (21024, '18183ab67963a4925d448df08858c1d9bc5f50a9fa15c7c1955a6bb418777564'), 8: (21052, 'aee23381e55ccf5239fc01ac4ead362b92329c1308d7a8ade82f4eaf38b98082'), 9: (21080, 'd36ea7190a390dc050267f3ab06787f5ab59716e2f25efd042ba8cb5a82d890f'), 10: (21108, '765203159b90480d2e8723c77f6b01af736ecb96245eab4d95a5042c53276e78')}


def structural_seed_path(instance_count: int) -> Path:
    """Read a registered structural template, never a solved field or author PA."""
    if type(instance_count) is not int or instance_count not in STRUCTURAL_SEEDS:
        raise ValueError(f"unsupported SIMION structural seed count: {instance_count}")
    name = f"{instance_count}_instance_seed.iob"
    resource = files("msplatform.adapters.simion").joinpath("resources", name)
    if not resource.is_file():
        raise FileNotFoundError(f"installed SIMION structural seed is missing: {name}")
    content = resource.read_bytes()
    if (len(content), hashlib.sha256(content).hexdigest()) != STRUCTURAL_SEEDS[instance_count]:
        raise ValueError(f"installed SIMION structural seed identity differs: {name}")
    return Path(str(resource))
