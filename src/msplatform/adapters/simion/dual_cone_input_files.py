"""Materialize declared dual-cone SIMION input wires; no solver or Run owner."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from msplatform.adapters.simion.lua_serialization import lua_value
from msplatform.adapters.simion.dual_cone_grid import device_to_workbench_offsets

SDS_FILES = ("collision_sds.lua", "mbmr.dat", "textfilelib.lua", "arraylib.lua", "m_defs.dat")


def write_run_config(destination: Path, **options: Any) -> None:
    """Write the SIMION run configuration using the canonical native renderer."""
    destination.write_text(_render_run_config(**options), encoding="utf-8")


def _lua_string(value: str | Path) -> str:
    return "[[" + str(value).replace("]]", "] ]") + "]]"



def _render_run_config(
    *,
    mode: str,
    science: dict[str, Any],
    numerics: dict[str, Any],
    resolved: dict[str, Any],
    solver: Path,
    model_projection=None,
    placement=None,
    gas_runtime_metadata=None,
    source_particle_ids=None,
    native_exchange_dir: Path | None = None,
) -> str:
    def stage_record(name: str) -> str:
        stage = science["electric_field"][name]
        ids = stage["electrode_group_ids"]
        return (
            "{waveform="
            + _lua_string(stage["waveform"])
            + f",frequency_hz={stage['frequency_hz']:.15g},phase_rad={stage['phase_rad']:.15g}"
            + f",rf_amplitude_v={stage['rf_amplitude_v_zero_to_peak_per_group']:.15g}"
            + f",dc_amplitude_v={stage['dc_amplitude_v_per_group']:.15g}"
            + f",common_mode_v={stage['common_mode_offset_v']:.15g}"
            + f",electrode_1={int(ids['1'])},electrode_2={int(ids['2'])}}}"
        )

    trajectory = numerics["trajectory"]
    gas = science["gas"]
    collision_lua = solver / "collision_sds" / "collision_sds.lua"
    gas_lua = solver / "gas_field_runtime.lua"
    results = solver.parents[1] / "results" if native_exchange_dir is None else native_exchange_dir
    plate = resolved["geometry_mm"]["downstream_aperture_plate"]
    pa_cell_z = float(numerics["pa"]["cell_mm_xyz"]["z"])
    terminal_device_z = float(plate["downstream_observation_end_z_mm"]) - 0.5 * pa_cell_z
    from msplatform.adapters.simion.dual_cone_geometry import compile_geometry_grid
    grid = compile_geometry_grid(resolved, numerics)
    offset_x, offset_y, offset_z = device_to_workbench_offsets(numerics)
    if not 0 <= terminal_device_z + offset_z <= (grid["nz"] - 1) * grid["dz_mm"]:
        raise ValueError("observation plane lies outside the explicit PA grid")
    terminal_workbench_z = terminal_device_z + offset_z
    return "\n".join(
        [
            "return {",
            *(
                []
                if model_projection is None
                else [
                    f"  model_configuration={_lua_string(solver / 'model_drive_configuration.lua')},",
                    f"  model_consumer={_lua_string(solver / 'model_drive.lua')},",
                    f"  pulse_hook={_lua_string(solver / 'pulse_timing_hook.lua')},",
                    f"  waveforms={_lua_string(solver / 'voltage_waveforms.lua')},",
                ]
            ),
            *([] if placement is None else [
                "  device_placement=" + lua_value(placement) + ",",
                "  native_instance_index=1,",
                f"  pa_dx_mm={numerics['pa']['cell_mm_xyz']['x']:.17g},pa_dy_mm={numerics['pa']['cell_mm_xyz']['y']:.17g},pa_dz_mm={numerics['pa']['cell_mm_xyz']['z']:.17g},",
                f"  downstream_device_z_mm={terminal_device_z:.17g},",
            ]),
            f"  mode={_lua_string(mode)},",
            f"  rf_drive_kernel={_lua_string(solver / 'simion_rf_drive.lua')},",
            f"  collision_sds_lua={_lua_string(collision_lua)},",
            f"  gas_field_lua={_lua_string(gas_lua)},",
            *([] if source_particle_ids is None else [
                "  source_particle_ids=" + lua_value(source_particle_ids) + ",",
            ]),
            *([] if mode != "gas_assisted_transport" else [
                f"  collision_sds_binding_lua={_lua_string(solver / 'collision_sds_binding.lua')},",
                f"  gas_field_frame_id={_lua_string(gas_runtime_metadata['coordinate_frame']['frame_id'])},",
                f"  gas_outside_domain_policy={_lua_string(gas_runtime_metadata['sampling']['outside_domain_policy'])},",
            ]),
            f"  trajectory_csv={_lua_string(results / 'trajectory_samples.csv')},",
            f"  final_state_csv={_lua_string(results / 'particle_final_state.csv')},",
            f"  trajectory_sample_interval_us={trajectory['sample_interval_us']:.15g},",
            f"  stage_1={stage_record('stage_1')},",
            f"  stage_2={stage_record('stage_2')},",
            f"  first_cone_v={science['electric_field']['static_electrodes_v']['first_cone']:.15g},",
            f"  second_cone_v={science['electric_field']['static_electrodes_v']['second_cone']:.15g},",
            f"  downstream_aperture_plate_v={science['electric_field']['static_electrodes_v']['downstream_aperture_plate']:.15g},",
            f"  rf_steps_per_period={int(trajectory['rf_steps_per_period'])},",
            f"  maximum_time_us={trajectory['maximum_time_us']:.15g},"
            f"  maximum_step_us={trajectory['maximum_step_us']:.15g},",
            # Stop one half PA cell before the physical end so SDS does not
            # evaluate the gas field beyond its declared domain on the terminal step.
            f"  downstream_workbench_z_mm={terminal_workbench_z:.15g},",
            f"  device_x_offset_mm={offset_x:.15g},device_y_offset_mm={offset_y:.15g},device_z_offset_mm={offset_z:.15g},",
            f"  random_seed={int(trajectory['random_seed'])},",
            f"  collision_gas_mass_amu={gas['collision_gas_mass_amu']:.15g},",
            f"  collision_gas_diameter_nm={gas['collision_gas_diameter_nm']:.15g},",
            f"  diffusion_enabled={1 if gas['diffusion_enabled'] else 0},",
            "}",
            "",
        ]
    )
