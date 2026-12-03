"""OA axis-field and paired trajectory comparison mathematics."""
from __future__ import annotations
from typing import Any, Mapping, Sequence
import numpy as np
import pandas as pd
from msplatform.analysis.field_comparison import merge_complete_samples, normalized_rms_difference_pct


def region_metrics(frame: pd.DataFrame) -> dict[str, float | int | None]:
    comsol = frame["COMSOL_Ez_V_per_m"].to_numpy()
    simion = frame["SIMION_Ez_V_per_m"].to_numpy()
    difference = simion - comsol
    normalized = normalized_rms_difference_pct(comsol, simion)
    near_zero = np.abs(comsol) <= normalized["numerical_zero_floor_V_per_m"]
    return {
        "points": int(len(frame)),
        "comsol_mean_Ez_V_per_m": float(np.mean(comsol)),
        "simion_mean_Ez_V_per_m": float(np.mean(simion)),
        "mean_difference_V_per_m": float(np.mean(difference)),
        "rms_difference_V_per_m": float(np.sqrt(np.mean(difference**2))),
        "maximum_absolute_difference_V_per_m": float(np.max(np.abs(difference))),
        "relative_to_comsol_rms_pct": normalized[
            "relative_to_reference_rms_pct"
        ],
        "symmetric_normalized_rms_difference_pct": normalized[
            "symmetric_scale_pct"
        ],
        "near_zero_reference_points": int(np.count_nonzero(near_zero)),
        "numerical_zero_floor_V_per_m": normalized[
            "numerical_zero_floor_V_per_m"
        ],
    }


def compute_axis_field_comparison(comsol: pd.DataFrame, simion: pd.DataFrame, geometry: dict) -> tuple[pd.DataFrame, dict]:
    required = {"region", "sample_index", "x_mm", "y_mm", "z_mm", "Ez_V_per_m"}
    for label, frame in (("COMSOL", comsol), ("SIMION", simion)):
        missing = required - set(frame.columns)
        if missing:
            raise ValueError(f"{label} field CSV misses columns: {sorted(missing)}")
    merged = merge_complete_samples(
        comsol,
        simion,
        keys=["region", "sample_index"],
        left_label="COMSOL",
        right_label="SIMION",
        suffixes=("_COMSOL", "_SIMION"),
    )
    for coordinate in ("x_mm", "y_mm", "z_mm"):
        error = np.max(
            np.abs(
                merged[f"{coordinate}_COMSOL"].to_numpy()
                - merged[f"{coordinate}_SIMION"].to_numpy()
            )
        )
        if error > 1.0e-8:
            raise ValueError(f"Field sample {coordinate} mismatch: {error} mm")
    merged = merged.rename(
        columns={
            "x_mm_COMSOL": "x_mm",
            "y_mm_COMSOL": "y_mm",
            "z_mm_COMSOL": "z_mm",
            "Ez_V_per_m_COMSOL": "COMSOL_Ez_V_per_m",
            "Ez_V_per_m_SIMION": "SIMION_Ez_V_per_m",
        }
    )
    merged["SIMION_minus_COMSOL_Ez_V_per_m"] = (
        merged["SIMION_Ez_V_per_m"] - merged["COMSOL_Ez_V_per_m"]
    )
    merged["relative_difference_pct"] = np.nan
    for _, indices in merged.groupby("region", sort=False).groups.items():
        comsol_values = merged.loc[indices, "COMSOL_Ez_V_per_m"].to_numpy()
        simion_values = merged.loc[indices, "SIMION_Ez_V_per_m"].to_numpy()
        normalized = normalized_rms_difference_pct(comsol_values, simion_values)
        floor = normalized["numerical_zero_floor_V_per_m"]
        valid = np.abs(comsol_values) > floor
        relative = np.full(comsol_values.shape, np.nan)
        relative[valid] = (
            100.0
            * (simion_values[valid] - comsol_values[valid])
            / comsol_values[valid]
        )
        merged.loc[indices, "relative_difference_pct"] = relative

    metrics = {
        region: region_metrics(frame)
        for region, frame in merged.groupby("region", sort=False)
    }
    reflectron = merged[merged["region"] == "reflectron"]
    reflectron_boundaries_mm = np.asarray(
        [
            geometry["L_flight"],
            geometry["L_flight"] + geometry["L_stage1"],
            geometry["L_flight"] + geometry["L_reflectron"],
        ]
    )
    boundary_distance = np.min(
        np.abs(
            reflectron["z_mm"].to_numpy()[:, None]
            - reflectron_boundaries_mm[None, :]
        ),
        axis=1,
    )
    reflectron_interior = reflectron[boundary_distance > 0.30]
    metrics["reflectron_interior"] = region_metrics(reflectron_interior)
    metrics["reflectron_interior"]["excluded_boundary_distance_mm"] = 0.30

    return merged, metrics


def _phase_labels(
    time_us: np.ndarray,
    z_mm: np.ndarray,
    accelerator_exit_z_mm: float,
    reflectron_entrance_z_mm: float,
) -> np.ndarray:
    turn_index = int(np.argmax(z_mm))
    before_turn = np.arange(len(z_mm)) <= turn_index
    phases = np.full(len(z_mm), "reflectron", dtype=object)
    phases[before_turn & (z_mm <= accelerator_exit_z_mm)] = "accelerator"
    phases[before_turn & (z_mm > accelerator_exit_z_mm) & (z_mm < reflectron_entrance_z_mm)] = "outbound_drift"
    phases[(~before_turn) & (z_mm < reflectron_entrance_z_mm) & (z_mm > accelerator_exit_z_mm)] = "return_drift"
    phases[(~before_turn) & (z_mm <= accelerator_exit_z_mm)] = "detector_leg"
    return phases


def _crossing_time(
    time_us: np.ndarray, z_mm: np.ndarray, target_mm: float, direction: int
) -> float:
    delta = z_mm - target_mm
    products = delta[:-1] * delta[1:]
    indices = np.flatnonzero(products <= 0)
    if direction > 0:
        indices = indices[z_mm[indices + 1] >= z_mm[indices]]
    else:
        indices = indices[z_mm[indices + 1] <= z_mm[indices]]
    if not len(indices):
        return float("nan")
    index = int(indices[0] if direction > 0 else indices[-1])
    z0, z1 = z_mm[index : index + 2]
    t0, t1 = time_us[index : index + 2]
    if z1 == z0:
        return float(t0)
    return float(t0 + (target_mm - z0) * (t1 - t0) / (z1 - z0))


def _same_z_transverse(
    simion: pd.DataFrame, comsol: pd.DataFrame
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    output_z: list[np.ndarray] = []
    output_dx: list[np.ndarray] = []
    output_dy: list[np.ndarray] = []
    for before_turn in (True, False):
        sim_turn = int(np.argmax(simion["z_mm"].to_numpy()))
        com_turn = int(np.argmax(comsol["z_mm"].to_numpy()))
        sim = simion.iloc[: sim_turn + 1] if before_turn else simion.iloc[sim_turn:]
        com = comsol.iloc[: com_turn + 1] if before_turn else comsol.iloc[com_turn:]
        com = com.sort_values("z_mm").drop_duplicates("z_mm")
        z = sim["z_mm"].to_numpy()
        valid = (z >= com["z_mm"].min()) & (z <= com["z_mm"].max())
        z = z[valid]
        if not len(z):
            continue
        output_z.append(z)
        output_dx.append(
            sim.loc[sim.index[valid], "x_mm"].to_numpy()
            - np.interp(z, com["z_mm"], com["x_mm"])
        )
        output_dy.append(
            sim.loc[sim.index[valid], "y_mm"].to_numpy()
            - np.interp(z, com["z_mm"], com["y_mm"])
        )
    return np.concatenate(output_z), np.concatenate(output_dx), np.concatenate(output_dy)


def compute_trajectory_comparison(comsol: pd.DataFrame, simion: pd.DataFrame, arrivals: pd.DataFrame, *,
                                 arrivals_reference: Mapping[str, Any], particle_ids: Sequence[int],
                                 geometry: dict) -> tuple[dict, pd.DataFrame, list]:
    particle_ids = list(particle_ids)
    initial_columns = {"initial_x_mm", "initial_y_mm", "initial_z_mm"}
    if not initial_columns <= set(arrivals.columns):
        raise ValueError(f"Paired observation product misses {sorted(initial_columns)}")
    initial_rows = []
    for particle_id in particle_ids:
        source = arrivals.loc[particle_id]
        initial_rows.append(
            {
                "particle_id": particle_id,
                "time_us": 0.0,
                "x_mm": source["initial_x_mm"],
                "y_mm": source["initial_y_mm"],
                "z_mm": source["initial_z_mm"],
                "vx_mm_us": np.nan,
                "vy_mm_us": np.nan,
                "vz_mm_us": np.nan,
                "instance": 2,
                "event": "initial",
            }
        )
    simion = pd.concat([pd.DataFrame(initial_rows), simion], ignore_index=True)
    simion = simion.sort_values(["particle_id", "time_us"]).reset_index(drop=True)

    metrics: dict[str, object] = {"status": "PASS", "particles": {},
                                  "arrivals_product": dict(arrivals_reference)}
    merged_outputs: list[pd.DataFrame] = []
    plot_data = []
    for column, particle_id in enumerate(particle_ids):
        c = comsol[comsol["particle_id"] == particle_id].sort_values("time_us")
        s = simion[simion["particle_id"] == particle_id].sort_values("time_us")
        if c.empty or s.empty:
            raise ValueError(f"Particle {particle_id} is absent from one trajectory source")
        comsol_arrival = float(arrivals.loc[particle_id, "COMSOL_tof_us"])
        simion_arrival = float(arrivals.loc[particle_id, "SIMION_tof_us"])
        common_end = min(comsol_arrival, simion_arrival)
        dynamic = s[s["time_us"] <= common_end].copy()
        for coordinate in ("x_mm", "y_mm", "z_mm"):
            dynamic[f"COMSOL_{coordinate}"] = np.interp(
                dynamic["time_us"], c["time_us"], c[coordinate]
            )
            dynamic[f"delta_{coordinate}"] = (
                dynamic[coordinate] - dynamic[f"COMSOL_{coordinate}"]
            )
        dynamic["same_time_position_error_mm"] = np.sqrt(
            dynamic["delta_x_mm"] ** 2
            + dynamic["delta_y_mm"] ** 2
            + dynamic["delta_z_mm"] ** 2
        )
        dynamic["phase"] = _phase_labels(
            dynamic["time_us"].to_numpy(), dynamic["z_mm"].to_numpy(),
            geometry["accelerator_grid2_z"], geometry["L_flight"]
        )
        merged_outputs.append(dynamic)

        _, same_z_dx, same_z_dy = _same_z_transverse(s, c[c["time_us"] <= comsol_arrival])
        same_z_error = np.sqrt(same_z_dx**2 + same_z_dy**2)
        phase_metrics = {}
        for phase, group in dynamic.groupby("phase", sort=False):
            phase_metrics[str(phase)] = {
                "points": int(len(group)),
                "same_time_position_rms_mm": float(
                    np.sqrt(np.mean(group["same_time_position_error_mm"] ** 2))
                ),
                "same_time_position_max_mm": float(
                    group["same_time_position_error_mm"].max()
                ),
                "same_time_delta_z_mean_mm": float(group["delta_z_mm"].mean()),
            }

        c_dynamic = c[c["time_us"] <= comsol_arrival]
        milestones = {}
        for name, target, direction in (
            ("accelerator_exit_outbound", geometry["accelerator_grid2_z"], 1),
            ("reflectron_entrance_outbound", geometry["L_flight"], 1),
            ("reflectron_entrance_return", geometry["L_flight"], -1),
            ("detector_plane", geometry["detector_z"], -1),
        ):
            c_time = _crossing_time(
                c_dynamic["time_us"].to_numpy(), c_dynamic["z_mm"].to_numpy(),
                target, direction,
            )
            if name == "detector_plane":
                c_time = comsol_arrival
                s_time = simion_arrival
            else:
                s_time = _crossing_time(
                    s["time_us"].to_numpy(), s["z_mm"].to_numpy(), target, direction
                )
            milestones[name] = {
                "COMSOL_time_us": c_time,
                "SIMION_time_us": s_time,
                "SIMION_minus_COMSOL_ns": 1000.0 * (s_time - c_time),
            }

        simion_zmax = float(s["zmax_mm"].dropna().iloc[-1])
        metrics["particles"][str(particle_id)] = {
            "COMSOL_arrival_us": comsol_arrival,
            "SIMION_arrival_us": simion_arrival,
            "arrival_difference_ns": 1000.0 * (simion_arrival - comsol_arrival),
            "COMSOL_zmax_mm": float(c_dynamic["z_mm"].max()),
            "SIMION_zmax_mm": simion_zmax,
            "SIMION_minus_COMSOL_zmax_mm": simion_zmax - float(c_dynamic["z_mm"].max()),
            "same_z_transverse_rms_mm": float(np.sqrt(np.mean(same_z_error**2))),
            "same_z_transverse_max_mm": float(np.max(same_z_error)),
            "same_time_by_phase": phase_metrics,
            "milestones": milestones,
        }

        plot_data.append((particle_id, c_dynamic, s, dynamic))

    return metrics, pd.concat(merged_outputs, ignore_index=True), plot_data


def comparison_metrics(actual_us: np.ndarray, predicted_us: np.ndarray) -> dict[str, float]:
    error_us = actual_us - predicted_us
    actual_centered = actual_us - np.mean(actual_us)
    predicted_centered = predicted_us - np.mean(predicted_us)
    correlation = float(np.corrcoef(actual_us, predicted_us)[0, 1])
    slope, intercept = np.polyfit(predicted_us, actual_us, 1)
    calibrated_residual = actual_us - (intercept + slope * predicted_us)
    return {
        "actual_mean_us": float(np.mean(actual_us)),
        "predicted_mean_us": float(np.mean(predicted_us)),
        "bias_actual_minus_prediction_ns": float(np.mean(error_us) * 1.0e3),
        "absolute_rmse_ns": float(np.sqrt(np.mean(error_us**2)) * 1.0e3),
        "maximum_absolute_error_ns": float(np.max(np.abs(error_us)) * 1.0e3),
        "actual_sample_std_ns": float(np.std(actual_us, ddof=1) * 1.0e3),
        "predicted_sample_std_ns": float(np.std(predicted_us, ddof=1) * 1.0e3),
        "centered_rmse_ns": float(
            np.sqrt(np.mean((actual_centered - predicted_centered) ** 2)) * 1.0e3
        ),
        "particlewise_correlation": correlation,
        "best_fit_slope": float(slope),
        "best_fit_residual_std_ns": float(
            np.std(calibrated_residual, ddof=1) * 1.0e3
        ),
        "actual_min_us": float(np.min(actual_us)),
        "actual_max_us": float(np.max(actual_us)),
        "predicted_min_us": float(np.min(predicted_us)),
        "predicted_max_us": float(np.max(predicted_us)),
    }
