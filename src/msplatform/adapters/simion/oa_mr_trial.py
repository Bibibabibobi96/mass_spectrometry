"""SIMION Fly2 and operating-point Lua transport for admitted OA-MR trials."""
from __future__ import annotations
import json
import shutil
from msplatform.execution.run_paths import project_native_run_path
from typing import Any
from msplatform.adapters.simion.lua_serialization import (
    _lua_vector,
)
from msplatform.contracts.machine_contracts import ModelContractError
from msplatform.components.multi_reflection_tof.operating_authority import (
    finite as _finite,
)


def _single_center_source_fly2(
    *, mass_th: float, charge_state: int, source_slow_energy_per_charge_v: float,
    focus_y_mm: float, release_z_mm: float,
) -> str:
    """Render the real +y slow-energy release used before -z acceleration."""
    return (
        "particles {\n  coordinates = 0,\n  standard_beam {\n"
        f"    n = 1,\n    tob = 0,\n    mass = {mass_th:.17g},\n    charge = {charge_state},\n"
        f"    ke = {source_slow_energy_per_charge_v * abs(charge_state):.17g},\n"
        "    cwf = 1,\n    color = 0,\n"
        "    direction = vector(0, 1, 0),\n"
        "    position = circle_distribution {\n"
        f"      center = vector(0, {focus_y_mm:.17g}, {release_z_mm:.17g}),\n"
        "      normal = vector(0, 0, -1),\n      radius = 0,\n      fill = true\n"
        "    }\n  }\n}\n"
    )


def native_corridor_priority_lua(cache_manifest: dict[str, Any] | None) -> str:
    """Render the existing role contract using only this frozen bank's channels."""
    groups = ""
    if cache_manifest is not None:
        try:
            recipes = cache_manifest["identity"]["basis_namespace"]["response_recipe"]["response_recipes"]
        except (KeyError, TypeError) as exc:
            raise ModelContractError("native bank manifest has no response recipes") from exc
        if not isinstance(recipes, list) or len(recipes) != 8:
            raise ModelContractError("native bank must declare eight response recipes")
        by_id, used = {}, set()
        for entry in recipes:
            if not isinstance(entry, dict):
                raise ModelContractError("native bank response recipe must be an object")
            local_id, physical = entry.get("local_id"), entry.get("physical_ids")
            if (type(local_id) is not int or not 1 <= local_id <= 8 or local_id in by_id
                    or not isinstance(physical, list) or not physical
                    or any(type(value) is not int or not 1 <= value <= 20 for value in physical)
                    or len(set(physical)) != len(physical) or used.intersection(physical)):
                raise ModelContractError("native bank response local IDs or physical groups are invalid or ambiguous")
            by_id[local_id] = physical
            used.update(physical)
        groups = "  corridor_voltage_groups = { " + ", ".join(_lua_vector(by_id[index]) for index in range(1, 9)) + " },\n"
    return (
        "-- Generated run-local Workbench priority contract; do not edit.\n"
        "return {\n  schema_version = 1,\n"
        "  role = 'mrtof_native_corridor_iob_priority_contract',\n"
        "  priority_rule = 'slot_order_is_only_a_build_contract; persisted_priority_is_accepted_only_after_wb_find_at_overlap_probes',\n"
        "  api_note = 'SIMION 2020 has no documented instance.priority setter in the supported Lua API; builder probes candidate fields and otherwise verifies actual winners with wb.find_at',\n"
        "  instances = {\n"
        "    { role = 'global_fallback', priority_number = 1 },\n"
        "    { role = 'native_corridor', priority_number = 2 },\n"
        "    { role = 'accelerator', priority_number = 3 },\n"
        "    { role = 'detector', priority_number = 4 },\n"
        "  },\n" + groups + "}\n"
    )



def write_trial_inputs(*, accelerator_pulse_mode, accelerator_pulse_requested, accelerator_pulse_time_lua, accelerator_safe_exit_only, private_scientific_event_locators, detector, endpoint_voltages, exit_plane_lua, field_lua, fly2, fly2_path, low_field_aperture, low_field_reference, mirror_voltages, p1, p1_acceptance, p1_plane, p2, phase_contract, priority_lua, prism_regions, regions, ring_voltages, runtime_fast_adjust_enable, sidecar_path, simion, stripe_biases, target_k, timeout, trajectory_profile, trajectory_recording):
    """Write admitted scientific values into the exact native trial inputs."""
    scientific_directory = sidecar_path.parent.resolve()
    from msplatform.adapters.simion.resources import native_resource_path
    writer_source = native_resource_path("scientific_event_csv.lua")
    writer_path = scientific_directory / "scientific_event_csv.lua"
    reconciliation_source = native_resource_path("scientific_event_reconciliation.lua")
    reconciliation_path = scientific_directory / "scientific_event_reconciliation.lua"
    writer_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(writer_source, writer_path)
    shutil.copyfile(reconciliation_source, reconciliation_path)
    scientific_event_output = dict(events_path=str(scientific_directory / "mrtof_events.csv"),
        trajectory_path=str(scientific_directory / "mrtof_trajectory.csv") if trajectory_recording else None,
        csv_writer_path=str(writer_path), reconciliation_path=str(reconciliation_path),
        environment_required=private_scientific_event_locators,
        events_environment_variable="MRTOF_SCIENTIFIC_EVENTS_PATH",
        trajectory_environment_variable="MRTOF_SCIENTIFIC_TRAJECTORY_PATH")
    locator_path = sidecar_path.with_suffix(".obs.lua")
    def locator_value(key, value):
        if value is None: return "nil"
        if isinstance(value,bool): return str(value).lower()
        return json.dumps(project_native_run_path(str(value)).replace(chr(92),"/") if key in {"events_path", "trajectory_path", "csv_writer_path", "reconciliation_path"} else str(value),ensure_ascii=False)
    locator_path.write_text("return {"+",".join(key+"="+locator_value(key, value) for key,value in scientific_event_output.items())+"}\n",encoding="utf-8",newline="\n")
    sidecar = (
        "-- Generated run-local finite-3D P1/P2 voltage trial; do not edit.\n"
        "local point_path=debug.getinfo(1,'S').source:sub(2)\n"
        "local scientific_output=assert(loadfile(point_path:gsub('%.lua$','.obs.lua')))()\n"
        f"return {{ schema_version = 2, role = 'mrtof_native_transport_controls', accelerator_provider = 'orthogonal_accelerator', scientific_event_output = scientific_output, "
        f"qualification = 'p1_p2_finite_3d_voltage_trial_only', mirror_voltages_v = {_lua_vector(mirror_voltages)}, "
        f"stripe_biases_v = {_lua_vector(stripe_biases)}, prism_voltages_v = {_lua_vector([p1, p2])}, "
        f"accelerator_voltages_v = {_lua_vector(endpoint_voltages)}, accelerator_ring_voltages_v = {_lua_vector(ring_voltages)}, "
        f"first_prism_l0 = {{ target_plane_z_mm = {p1_plane:.17g}, target_plane_x_mm = 0, target_plane_y_acceptance_mm = {_lua_vector([float(v) for v in p1_acceptance])} }}, "
        f"mirror_regions_project = {{ negative = {{ z_min_mm = {regions['negative'][0]:.17g}, z_max_mm = {regions['negative'][1]:.17g} }}, positive = {{ z_min_mm = {regions['positive'][0]:.17g}, z_max_mm = {regions['positive'][1]:.17g} }} }}, "
        f"prism_regions_project = {{ p1 = {{ y_min_mm = {prism_regions['p1'][0]:.17g}, y_max_mm = {prism_regions['p1'][1]:.17g}, z_min_mm = {prism_regions['p1'][2]:.17g}, z_max_mm = {prism_regions['p1'][3]:.17g} }}, p2 = {{ y_min_mm = {prism_regions['p2'][0]:.17g}, y_max_mm = {prism_regions['p2'][1]:.17g}, z_min_mm = {prism_regions['p2'][2]:.17g}, z_max_mm = {prism_regions['p2'][3]:.17g} }} }}, "
        f"p2_low_field_reference = {{ z_mm = {_finite(low_field_reference['reference_plane_project_z_mm'], 'P2 low-field reference z'):.17g}, x_min_mm = {_finite(low_field_aperture['x_mm'][0], 'P2 low-field x minimum'):.17g}, x_max_mm = {_finite(low_field_aperture['x_mm'][1], 'P2 low-field x maximum'):.17g}, y_min_mm = {_finite(low_field_aperture['y_mm'][0], 'P2 low-field y minimum'):.17g}, y_max_mm = {_finite(low_field_aperture['y_mm'][1], 'P2 low-field y maximum'):.17g} }}, "
        f"phase_origin_mirror_side = {phase_contract.origin_mirror_side}, return_mirror_side = {phase_contract.return_mirror_side}, "
        f"detector_box_mm = {_lua_vector([float(v) for v in detector['box']])}, detector_normal_project = '+z', "
        f"trajectory_quality = {float(trajectory_profile['trajectory_quality']):.17g}, maximum_step_us = {float(trajectory_profile['maximum_step_us']):.17g}, "
        f"trajectory_recording_enabled = {'true' if trajectory_recording else 'false'}, "
        f"trajectory_recording_mode = '{trajectory_recording['mode'] if trajectory_recording else 'every_step'}', "
        f"trajectory_recording_interval_us = {format(trajectory_recording['interval_us'], '.17g') if trajectory_recording and trajectory_recording['mode'] == 'fixed_interval' else 'nil'}, "
        f"full_path_timeout_us = {timeout:.17g}, nonaccelerator_scale = {_finite(simion['nonaccelerator_scale'], 'nonaccelerator scale'):.17g}, "
        f"target_drift_period_ratio = {target_k:.17g}, target_half_oscillation_count = {phase_contract.target_half_oscillation_count}, "
        f"runtime_fast_adjust_enable = {'true' if runtime_fast_adjust_enable else 'false'}, "
        f"accelerator_safe_exit_only = {'true' if accelerator_safe_exit_only else 'false'}, "
        f"{exit_plane_lua}"
        f"runtime_accelerator_field_gate_enable = {'true' if accelerator_pulse_requested else 'false'}, "
        f"accelerator_pulse_mode = '{accelerator_pulse_mode}', "
        f"{accelerator_pulse_time_lua}"
        f"{field_lua}"
        "flight_scope = 'complete_three_dimensional_static_return' }\n"
    )
    fly2_path.parent.mkdir(parents=True, exist_ok=True)
    sidecar_path.parent.mkdir(parents=True, exist_ok=True)
    fly2_path.write_text(fly2, encoding="utf-8", newline="\n")
    sidecar_path.write_text(sidecar, encoding="utf-8", newline="\n")
    priority_path = sidecar_path.parent / "native_corridor_priority_contract.lua"
    priority_path.write_text(priority_lua, encoding="utf-8", newline="\n")
    return scientific_event_output, locator_path, priority_path, writer_path, reconciliation_path
