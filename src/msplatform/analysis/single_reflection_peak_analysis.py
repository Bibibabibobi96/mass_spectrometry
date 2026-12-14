"""Scientific metrics for a normalized historical single-reflection export."""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from msplatform.analysis.peak_metrics import (
    AnalysisSettings, compute_detector_metrics, compute_nominal_mass_peak_metrics,
    compute_peak_metrics, compute_source_mapping_metrics, bootstrap_resolution_difference,
    compare_peak_shapes, compute_paired_tof_delta_source_metrics,
)

SOURCE_COLUMNS = {"initial_x_mm", "initial_y_mm", "initial_z_mm", "initial_energy_eV"}


def analyze_peak_frame(frame: pd.DataFrame, nominal_mass_Da: float,
                       settings: AnalysisSettings):
    """Compute the original peak, detector and optional source metrics."""
    metrics, spectra = compute_nominal_mass_peak_metrics(
        frame["tof_us"].to_numpy(), nominal_mass_Da, settings,
    )
    if {"detector_x_mm", "detector_y_mm"}.issubset(frame.columns):
        metrics["detector"] = compute_detector_metrics(
            frame["detector_x_mm"].to_numpy(), frame["detector_y_mm"].to_numpy()
        )
    source_arrays: dict[str, np.ndarray] | None = None
    if SOURCE_COLUMNS.issubset(frame.columns):
        source_metrics, source_arrays = compute_source_mapping_metrics(
            frame["tof_us"].to_numpy(), frame["initial_x_mm"].to_numpy(),
            frame["initial_y_mm"].to_numpy(), frame["initial_z_mm"].to_numpy(),
            frame["initial_energy_eV"].to_numpy(),
        )
        metrics["source_mapping"] = source_metrics
    return metrics, spectra, source_arrays


def audit_simion_recording(
    frame: pd.DataFrame,
    import_metadata: dict[str, Any],
    expected_particles: int,
    expected_pa_instance: int,
    expected_detector_z_mm: float,
    detector_radius_mm: float,
    program_state: str = "on",
    tolerance_mm: float = 1.0e-9,
) -> dict[str, Any]:
    """Strictly verify a GUI Data Recording export and its detector provenance."""

    if expected_particles <= 0 or detector_radius_mm <= 0 or tolerance_mm <= 0:
        raise ValueError("Recording expectations must be positive")
    identifiers = frame["particle_id"].to_numpy(dtype=np.int64)
    sequential = np.array_equal(
        np.sort(identifiers), np.arange(1, expected_particles + 1, dtype=np.int64)
    )
    has_detector_xy = {"detector_x_mm", "detector_y_mm"}.issubset(frame.columns)
    radius = (
        np.hypot(frame["detector_x_mm"], frame["detector_y_mm"])
        if has_detector_xy
        else np.asarray([], dtype=float)
    )
    has_z = "detector_z_mm" in frame
    z = frame["detector_z_mm"].to_numpy(dtype=float) if has_z else np.asarray([])
    has_instance = "pa_instance" in frame
    instances = (
        frame["pa_instance"].to_numpy(dtype=float)
        if has_instance
        else np.asarray([])
    )
    has_event = "event" in frame
    event_text = (
        frame["event"].astype(str).str.strip().str.lower()
        if has_event
        else pd.Series(dtype=str)
    )
    events_nonempty = bool(
        has_event and (~event_text.isin({"", "nan", "none", "null"})).all()
    )
    checks = {
        "program_was_enabled": program_state.strip().lower() == "on",
        "source_row_count_matches": import_metadata["source_rows"]
        == expected_particles,
        "detected_row_count_matches": len(frame) == expected_particles,
        "particle_ids_are_unique_sequential_1_to_n": sequential,
        "event_column_present_and_nonempty": events_nonempty,
        "pa_instance_column_present": has_instance,
        "all_pa_instances_match": bool(
            has_instance and np.all(instances == expected_pa_instance)
        ),
        "detector_z_column_present": has_z,
        "detector_plane_is_constant": bool(
            has_z and np.ptp(z) <= tolerance_mm
        ),
        "detector_plane_matches_expected": bool(
            has_z and np.all(np.abs(z - expected_detector_z_mm) <= tolerance_mm)
        ),
        "detector_xy_columns_present": has_detector_xy,
        "all_impacts_inside_detector_radius": bool(
            has_detector_xy and np.all(radius <= detector_radius_mm + tolerance_mm)
        ),
    }
    return {
        "status": "PASS" if all(checks.values()) else "FAIL",
        "checks": checks,
        "expected": {
            "particles": int(expected_particles),
            "pa_instance": int(expected_pa_instance),
            "detector_z_mm": float(expected_detector_z_mm),
            "detector_radius_mm": float(detector_radius_mm),
            "tolerance_mm": float(tolerance_mm),
        },
        "observed": {
            "operator_declared_program_state": program_state.strip().lower(),
            "source_rows": int(import_metadata["source_rows"]),
            "detected_rows": int(len(frame)),
            "particle_id_min": int(np.min(identifiers)),
            "particle_id_max": int(np.max(identifiers)),
            "detector_z_min_mm": float(np.min(z)) if has_z else None,
            "detector_z_max_mm": float(np.max(z)) if has_z else None,
            "maximum_impact_radius_mm": float(np.max(radius))
            if has_detector_xy
            else None,
            "events": sorted(event_text.unique().tolist())
            if has_event
            else [],
            "pa_instances": sorted(np.unique(instances).tolist())
            if has_instance
            else [],
        },
    }

def compare_peak_frames(left_frame: pd.DataFrame, right_frame: pd.DataFrame,
                        nominal_mass_Da: float, settings: AnalysisSettings, *,
                        left_import: dict, right_import: dict,
                        left_label: str, right_label: str,
                        paired_particle_ids_required: bool = False,
                        bootstrap_resamples: int = 0, bootstrap_seed: int = 20260715):
    """Compute paired or independent peak comparisons without files or figures."""
    if bootstrap_resamples > 0 and not paired_particle_ids_required:
        raise ValueError("Paired bootstrap requires explicit paired_particle_ids_required=True")
    left_source = right_source = paired_tof_delta_ns = None
    if paired_particle_ids_required and not np.array_equal(
        left_frame["particle_id"].to_numpy(), right_frame["particle_id"].to_numpy()
    ):
        raise ValueError("Paired comparison requires identical ordered particle_id values")
    if paired_particle_ids_required and (
        left_import["particle_id_generated"] or right_import["particle_id_generated"]
    ):
        raise ValueError("Paired comparison forbids generated particle_id values")

    source_frame: pd.DataFrame | None = None
    if paired_particle_ids_required:
        shared = SOURCE_COLUMNS.intersection(left_frame.columns, right_frame.columns)
        complete = shared == SOURCE_COLUMNS
        for column in sorted(shared):
            left = left_frame[column].to_numpy(dtype=float, na_value=np.nan)
            right = right_frame[column].to_numpy(dtype=float, na_value=np.nan)
            comparable = np.isfinite(left) & np.isfinite(right)
            if np.any(left[comparable] != right[comparable]):
                raise ValueError(f"Paired comparison recorded initial conditions differ: {column}")
            complete = complete and bool(comparable.all())
        if complete:
            source_frame = right_frame

    left_metrics, left_spectra = compute_peak_metrics(
        left_frame["tof_us"].to_numpy(), nominal_mass_Da, settings,
        include_result_metadata=True,
    )
    right_metrics, right_spectra = compute_peak_metrics(
        right_frame["tof_us"].to_numpy(), nominal_mass_Da, settings,
        include_result_metadata=True,
    )
    comparison, comparison_spectra = compare_peak_shapes(
        left_frame["tof_us"].to_numpy(), right_frame["tof_us"].to_numpy(), settings,
        left_particle_ids=left_frame["particle_id"].to_numpy() if paired_particle_ids_required else None,
        right_particle_ids=right_frame["particle_id"].to_numpy() if paired_particle_ids_required else None,
    )
    paired_ids = np.array_equal(
        left_frame["particle_id"].to_numpy(), right_frame["particle_id"].to_numpy()
    )
    paired_landing = paired_particle_ids_required and paired_ids
    detector_columns = {"detector_x_mm", "detector_y_mm"}
    detector_comparison: dict[str, Any] | None = None
    if detector_columns.issubset(left_frame.columns) and detector_columns.issubset(
        right_frame.columns
    ):
        left_detector = compute_detector_metrics(
            left_frame["detector_x_mm"].to_numpy(),
            left_frame["detector_y_mm"].to_numpy(),
        )
        right_detector = compute_detector_metrics(
            right_frame["detector_x_mm"].to_numpy(),
            right_frame["detector_y_mm"].to_numpy(),
        )
        left_metrics["detector"] = left_detector
        right_metrics["detector"] = right_detector
        centroid_distance = float(
            np.hypot(
                right_detector["impact_centroid_x_mm"]
                - left_detector["impact_centroid_x_mm"],
                right_detector["impact_centroid_y_mm"]
                - left_detector["impact_centroid_y_mm"],
            )
        )
        detector_comparison = {
            "centroid_distance_mm": centroid_distance,
            "rms_radius_right_minus_left_mm": right_detector[
                "impact_rms_radius_mm"
            ]
            - left_detector["impact_rms_radius_mm"],
        }
        if paired_landing:
            paired_distance = np.hypot(
                right_frame["detector_x_mm"].to_numpy()
                - left_frame["detector_x_mm"].to_numpy(),
                right_frame["detector_y_mm"].to_numpy()
                - left_frame["detector_y_mm"].to_numpy(),
            )
            detector_comparison.update(
                {
                    "paired_mean_landing_distance_mm": float(
                        np.mean(paired_distance)
                    ),
                    "paired_rms_landing_distance_mm": float(
                        np.sqrt(np.mean(paired_distance**2))
                    ),
                    "paired_max_landing_distance_mm": float(
                        np.max(paired_distance)
                    ),
                }
            )
        comparison["detector_landing"] = detector_comparison
    comparison["sample_relationship"] = (
        "paired_fixed_particles" if paired_particle_ids_required else "independent_runs"
    )
    if paired_particle_ids_required:
        paired_tof_delta_ns = 1000.0 * (
            right_frame["tof_us"].to_numpy()
            - left_frame["tof_us"].to_numpy()
        )
        centered_delta_ns = paired_tof_delta_ns - np.mean(paired_tof_delta_ns)
        comparison["paired_tof_difference"] = {
            "mean_right_minus_left_ns": float(np.mean(paired_tof_delta_ns)),
            "rms_ns": float(np.sqrt(np.mean(paired_tof_delta_ns**2))),
            "mean_removed_rms_ns": float(
                np.sqrt(np.mean(centered_delta_ns**2))
            ),
            "max_abs_ns": float(np.max(np.abs(paired_tof_delta_ns))),
        }
    left_source_arrays: dict[str, np.ndarray] | None = None
    right_source_arrays: dict[str, np.ndarray] | None = None
    if source_frame is not None:
        source_arguments = (
            source_frame["initial_x_mm"].to_numpy(),
            source_frame["initial_y_mm"].to_numpy(),
            source_frame["initial_z_mm"].to_numpy(),
            source_frame["initial_energy_eV"].to_numpy(),
        )
        left_source, left_source_arrays = compute_source_mapping_metrics(
            left_frame["tof_us"].to_numpy(), *source_arguments
        )
        right_source, right_source_arrays = compute_source_mapping_metrics(
            right_frame["tof_us"].to_numpy(), *source_arguments
        )
        comparison["source_mapping"] = {
            f"{left_label}_corr_tof_initial_z": left_source["corr_tof_initial_z"],
            f"{right_label}_corr_tof_initial_z": right_source["corr_tof_initial_z"],
            f"{left_label}_corr_tof_initial_energy": left_source[
                "corr_tof_initial_energy"
            ],
            f"{right_label}_corr_tof_initial_energy": right_source[
                "corr_tof_initial_energy"
            ],
            f"{left_label}_source_z2_energy_xy_fit_r_squared": left_source[
                "source_z2_energy_xy_fit_r_squared"
            ],
            f"{right_label}_source_z2_energy_xy_fit_r_squared": right_source[
                "source_z2_energy_xy_fit_r_squared"
            ],
            f"{left_label}_metrics": left_source,
            f"{right_label}_metrics": right_source,
        }
        comparison["paired_tof_difference"]["source_mapping"] = (
            compute_paired_tof_delta_source_metrics(
                paired_tof_delta_ns, *source_arguments
            )
        )
        comparison.update(
            {
                "left_corr_tof_initial_z": left_source["corr_tof_initial_z"],
                "right_corr_tof_initial_z": right_source["corr_tof_initial_z"],
                "left_corr_tof_initial_energy": left_source[
                    "corr_tof_initial_energy"
                ],
                "right_corr_tof_initial_energy": right_source[
                    "corr_tof_initial_energy"
                ],
                "left_source_z2_energy_xy_fit_r_squared": left_source[
                    "source_z2_energy_xy_fit_r_squared"
                ],
                "right_source_z2_energy_xy_fit_r_squared": right_source[
                    "source_z2_energy_xy_fit_r_squared"
                ],
            }
        )
    if bootstrap_resamples > 0:
        if not paired_ids:
            raise ValueError("Bootstrap comparison requires identical ordered particle_id values")
        bootstrap = bootstrap_resolution_difference(
            left_frame["tof_us"].to_numpy(),
            right_frame["tof_us"].to_numpy(),
            nominal_mass_Da,
            resamples=bootstrap_resamples,
            seed=bootstrap_seed,
            settings=settings,
            left_particle_ids=left_frame["particle_id"].to_numpy(),
            right_particle_ids=right_frame["particle_id"].to_numpy(),
        )
        comparison["paired_bootstrap"] = bootstrap
        comparison.update(
            {
                "bootstrap_absolute_resolution_difference_pct_p2p5": bootstrap[
                    "absolute_resolution_difference_pct_p2p5"
                ],
                "bootstrap_absolute_resolution_difference_pct_median": bootstrap[
                    "absolute_resolution_difference_pct_median"
                ],
                "bootstrap_absolute_resolution_difference_pct_p97p5": bootstrap[
                    "absolute_resolution_difference_pct_p97p5"
                ],
            }
        )
    return (left_metrics, left_spectra, right_metrics, right_spectra, comparison, comparison_spectra, detector_comparison, paired_landing, source_frame, left_source_arrays, right_source_arrays, left_source, right_source, paired_tof_delta_ns)
