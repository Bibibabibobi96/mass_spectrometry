"""Describe RF phase/time and transverse differences at recorded axial support."""
from __future__ import annotations

import numpy as np
from msplatform.analysis.transport_diagnostics import diagnostic_planes


def interpolate(track: dict[str, np.ndarray], z: np.ndarray, key: str) -> np.ndarray:
    if not np.all(np.isfinite(z)) or np.any(z < track["z"][0]) or np.any(z > track["z"][-1]):
        raise ValueError("diagnostic grid is outside an observed trajectory support interval")
    return np.interp(z, track["z"], track[key])


def analyze_phase_tracks(comsol: dict, simion: dict, resolved: dict, interface: dict) -> dict:
    geometry = resolved["geometry_mm"]
    planes = diagnostic_planes(resolved, interface)
    particle_ids = sorted(comsol)
    if particle_ids != sorted(simion):
        raise ValueError("COMSOL and SIMION trajectory particle IDs differ")
    step = 0.2
    z = np.arange(planes["first_common_plane"], planes["detector_front"] + 1e-9, step)
    period_us = 1e6 / resolved["drive"]["frequency_Hz"]

    dt, distance = [], []
    for particle_id in particle_ids:
        c_time = interpolate(comsol[particle_id], z, "time")
        s_time = interpolate(simion[particle_id], z, "time")
        dx = interpolate(comsol[particle_id], z, "x") - interpolate(simion[particle_id], z, "x")
        dy = interpolate(comsol[particle_id], z, "y") - interpolate(simion[particle_id], z, "y")
        dt.append(c_time - s_time)
        distance.append(np.hypot(dx, dy))
    dt = np.array(dt)
    distance = np.array(distance)
    phase_deg = dt / period_us * 360.0
    wrapped_phase_deg = (phase_deg + 180.0) % 360.0 - 180.0
    rod = (z >= geometry["rod_z_min"]) & (z <= geometry["rod_z_max"])
    plane_metrics: dict[str, dict[str, float]] = {}
    for name, plane in planes.items():
        index = int(np.argmin(np.abs(z - plane)))
        plane_metrics[name] = {
            "axial_z_mm": plane,
            "mean_delta_time_us": float(np.mean(dt[:, index])),
            "mean_wrapped_phase_deg": float(np.mean(wrapped_phase_deg[:, index])),
            "mean_transverse_distance_mm": float(np.mean(distance[:, index])),
        }
    abs_phase = np.abs(wrapped_phase_deg[:, rod]).ravel()
    rod_distance = distance[:, rod].ravel()
    if not abs_phase.size:
        raise ValueError("diagnostic grid contains no rod-region observations")
    correlation_status = "zero_variance" if np.ptp(abs_phase) == 0 or np.ptp(rod_distance) == 0 else "computed"
    correlation = float(np.corrcoef(abs_phase, rod_distance)[0, 1]) if correlation_status == "computed" else None
    if correlation is not None and not np.isfinite(correlation):
        raise ValueError("RF phase correlation is nonfinite")
    mean_distance = np.mean(distance, axis=0)
    onset: dict[str, float | None] = {}
    for threshold in (0.01, 0.05, 0.1, 0.2):
        indices = np.flatnonzero(mean_distance >= threshold)
        onset[f"mean_distance_ge_{threshold:g}_mm_z_mm"] = float(z[indices[0]]) if indices.size else None
    summary = {
        "status": "PASS",
        "schema_version": 1,
        "role": "observed_transport_phase_diagnostics",
        "rf_period_us": period_us,
        "rod_samples": int(abs_phase.size),
        "rod_abs_wrapped_phase_deg_mean": float(np.mean(abs_phase)),
        "rod_abs_wrapped_phase_deg_p95": float(np.percentile(abs_phase, 95)),
        "rod_phase_distance_pearson_r": correlation,
        "rod_phase_distance_correlation_status": correlation_status,
        "transverse_difference_onset": onset,
        "plane_metrics": plane_metrics,
        "interpretation": "Correlation is descriptive only; this diagnostic does not alter either field or trajectory.",
        "analysis_metadata": {
            "method_id": "observed_forward_track_linear_axial_grid_v1",
            "qualification": "descriptive_only",
            "observed_particle_ids": particle_ids,
            "sample_relationship": "same_recorded_ids__common_source_identity_unspecified",
            "mother_cohort": "unspecified",
            "frame": "unspecified",
            "clock": "unspecified",
            "units": {"axial_position": "mm", "transverse_distance": "mm", "time": "us", "phase": "degree"},
            "display_grid": {"step_mm": step, "first_mm": float(z[0]), "last_mm": float(z[-1]),
                             "count": int(z.size), "plane_selection": "nearest_display_grid_sample"},
            "observed_support_mm": {solver: {str(pid): [float(track["z"][0]), float(track["z"][-1])]
                                               for pid, track in tracks.items()}
                                    for solver, tracks in (("COMSOL", comsol), ("SIMION", simion))},

        },
    }
    return dict(summary=summary, z=z, dt=dt, abs_phase=abs_phase, rod_distance=rod_distance)
