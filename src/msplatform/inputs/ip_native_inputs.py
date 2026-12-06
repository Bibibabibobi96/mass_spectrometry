"""Admit explicit IP physical, source, clock and native numerical inputs."""
from __future__ import annotations

import math
from typing import Any

from msplatform.components.ion_processor import observation_contracts
from msplatform.components.ion_processor.gas_regions import project_ip_baseline
from msplatform.components.ion_processor.native_geometry import native_projection, select_physical_design
from msplatform.components.ion_processor.timing import derive_native_timing
from msplatform.components.ion_processor.coordinates import transform_from_config
from msplatform.particle_release.release import validate_release_spec


def require_independent_ip_release(config: dict[str, Any]) -> None:
    """Active standalone IP cannot consume a detached predecessor population."""
    if "injected_source" in config or config.get("source_profile") == "upstream":
        raise ValueError("IP requires an independent local particle release")


def validate_native_config(config: dict[str, Any]) -> dict[str, Any] | None:
    """Reject malformed scientific inputs before solver startup."""
    config = dict(config, baseline=project_ip_baseline(config["gas_environment"], config["baseline"]))
    baseline, numerics, source, acceptance = (config[k] for k in ("baseline", "numerics", "source", "acceptance"))
    expected = {
        "geometry": "guide_length_mm hp_length_mm lp_length_mm r0_mm guide_r0_mm guide_order hp_center_mm lp_center_mm extraction_slit_length_mm extraction_slit_width_mm extraction_end_y_mm boundary_radius_mm",
        "electric": "rf_frequency_hz rf_peak_to_peak_v guide_rf_peak_to_peak_v rf_quench_delay_cycles rf_quench_alignment lift_v",
        "gas": "temperature_k mass_amu hp_pressure_pa lp_pressure_pa cross_section_m2 mean_free_path_mm",
        "schedule": "capture_end_us transfer_end_us lift_end_us extraction_start_us terminal_us",
        "clock": "epoch_us frame_id rf_phase_rad",
    }
    if set(baseline) - {"electrode_contours", "physical_design_selection"} != {"schema_version", "native_geometry", *expected} or baseline["schema_version"] != 2:
        raise ValueError("unsupported baseline schema/fields")
    for section, fields in expected.items():
        if set(baseline[section]) != set(fields.split()):
            raise ValueError(f"unknown or missing {section} fields")
        for key, value in baseline[section].items():
            if section == "electric" and key == "rf_quench_alignment":
                if not isinstance(value, str) or value not in {"requested_time", "next_cosine_zero"}:
                    raise ValueError("unsupported electric.rf_quench_alignment")
            elif key == "frame_id":
                if not isinstance(value, str) or not value:
                    raise ValueError("frame_id must be nonempty")
            elif isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise ValueError(f"invalid finite number {section}.{key}")
            elif section == "gas" and key in {"hp_pressure_pa", "lp_pressure_pa"} and value < 0:
                raise ValueError(f"negative pressure {section}.{key}")
            elif key not in {"epoch_us", "rf_phase_rad", "mean_free_path_mm", "hp_pressure_pa", "lp_pressure_pa"} and value <= 0:
                raise ValueError(f"nonpositive physical input {section}.{key}")
    nkeys = "schema_version dt_us trajectory_quality sample_interval_us extraction_sample_interval_us seed rf_steps_per_period solver_timeout_s hs1_steps_per_mfp native_grid_mm refine_convergence_v native_aux_segments collision_rng_policy".split()
    if set(numerics) != set(nkeys) or numerics["schema_version"] != 1:
        raise ValueError("unsupported numerics schema/fields")
    if numerics["collision_rng_policy"] != "per_global_particle_seed_v1":
        raise ValueError("unsupported collision RNG policy")
    for key, value in numerics.items():
        if key == "collision_rng_policy":
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
            raise ValueError(f"invalid numerics.{key}")
    for key in ("dt_us", "sample_interval_us", "extraction_sample_interval_us", "rf_steps_per_period", "solver_timeout_s", "hs1_steps_per_mfp"):
        if numerics[key] <= 0:
            raise ValueError(f"nonpositive numerics.{key}")
    for key in ("seed", "rf_steps_per_period", "trajectory_quality"):
        if numerics[key] != int(numerics[key]):
            raise ValueError(f"numerics.{key} must be integer")
    g, s, e = (baseline[k] for k in ("geometry", "schedule", "electric"))
    if not (0 < s["capture_end_us"] < s["transfer_end_us"] < s["lift_end_us"] == s["extraction_start_us"] < s["terminal_us"]):
        raise ValueError("stage times must be ordered, with lift ending at extraction")
    if not (g["guide_length_mm"] < g["hp_center_mm"] < g["guide_length_mm"] + g["hp_length_mm"] < g["lp_center_mm"] < sum(g[k] for k in ("guide_length_mm", "hp_length_mm", "lp_length_mm"))):
        raise ValueError("trap centers must lie inside their segments")
    if g["guide_order"] != 4 or baseline["gas"]["mean_free_path_mm"] != -1:
        raise ValueError("this version supports ideal octupole and HS1 automatic MFP")
    if numerics["dt_us"] > 1e6 / e["rf_frequency_hz"] / numerics["rf_steps_per_period"]:
        raise ValueError("time step exceeds declared RF resolution")
    if baseline["clock"]["epoch_us"] != 0:
        raise ValueError("single-cohort workflow begins at instrument epoch zero")
    timing = derive_native_timing(baseline)
    if "native_timing" in config and config["native_timing"] != timing:
        raise ValueError("native timing differs from its scientific compiler")
    transform_from_config(config)
    if "injected_source" not in config:
        validate_release_spec(source)
    observation_contracts.validate_source_profile(config)
    if not 1 <= numerics["seed"] <= 2**31-2 or numerics["seed"]+source["particle_count"]-1 > 2**31-2:
        raise ValueError("per-particle seed exceeds project conservative integer envelope")
    if source["frame_id"] != baseline["clock"]["frame_id"] or ("injected_source" not in config and source["common_time_of_birth_s"] != 0):
        raise ValueError("source frame/clock mismatch")
    if source["particle_count"] and source["species"]["charge_state"] <= 0:
        raise ValueError("positive ions are required for this polarity schedule")
    akeys = "schema_version minimum_capture_fraction minimum_extraction_fraction max_hp_mean_kinetic_energy_ev max_pre_extraction_axial_sigma_mm minimum_extraction_mean_energy_ev maximum_extraction_mean_energy_ev".split()
    if set(acceptance) != set(akeys) or acceptance["schema_version"] != 1:
        raise ValueError("unsupported acceptance schema/fields")
    for key in akeys[1:]:
        value = acceptance[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
            raise ValueError(f"invalid acceptance.{key}")
    if any(acceptance[k] > 1 for k in ("minimum_capture_fraction", "minimum_extraction_fraction")):
        raise ValueError("fraction threshold outside (0,1]")
    if acceptance["minimum_extraction_mean_energy_ev"] > acceptance["maximum_extraction_mean_energy_ev"]:
        raise ValueError("extraction energy bounds must be ordered")
    if "shield_extraction_slit_width_mm" not in baseline["native_geometry"]:
        raise ValueError("current author inputs require an explicit shield extraction aperture")
    selected = None
    physical_selection = baseline.get("physical_design_selection")
    if physical_selection is None:
        if "physical_design_selection" in baseline:
            raise ValueError("explicit physical selection requires its original grid and staircase segments")
        native_projection(baseline, numerics)
    else:
        if not isinstance(physical_selection, dict) or set(physical_selection) != {"native_grid_mm", "native_aux_segments"}:
            raise ValueError("explicit physical selection requires its original grid and staircase segments")
        segments = numerics["native_aux_segments"]
        if (isinstance(segments, bool) or not isinstance(segments, (int, float)) or not math.isfinite(segments)
                or int(segments) != segments or segments < 10
                or segments != physical_selection["native_aux_segments"]):
            raise ValueError("numerical auxiliary segments must match the selected physical staircase")
        selected = select_physical_design(baseline, selection_grid_mm=physical_selection["native_grid_mm"],
                                                  auxiliary_segments=physical_selection["native_aux_segments"])
    point=config["native_operating_point"]
    point_keys="schema_version capture_hp_offset_v capture_lp_offset_v guide_offset_v hp_aux_capture_relative_v hp_aux_transfer_relative_v hp_transfer_offset_v lp_outer_relative_v lp_inner_relative_v entrance_lens_v end_lens_relative_v extraction_push_relative_v extraction_pull_relative_v extraction_shield_relative_v lift_v".split()
    if set(point)!=set(point_keys) or point["schema_version"]!=1:
        raise ValueError("unsupported native operating point")
    if any(isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) for v in point.values()):
        raise ValueError("native voltages must be finite")
    return selected
