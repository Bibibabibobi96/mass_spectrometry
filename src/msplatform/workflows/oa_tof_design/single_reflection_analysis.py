"""Implementation of the canonical oa-TOF peak-analysis workflow.

Examples
--------
Analyze one CSV or GUI-exported XLSX::

    python -m msplatform.workflows.oa_tof_design.single_reflection_analysis single INPUT --mass 524 --output OUTPUT

"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from msplatform.analysis.peak_metrics import (
    bootstrap_resolution_difference,
    compare_peak_shapes,
    compute_detector_metrics,
    compute_peak_metrics,
    compute_paired_tof_delta_source_metrics,
    compute_source_mapping_metrics,
)
from msplatform.io.file_identity import file_sha256
from msplatform.results.paired_source_mapping import write_paired_source_mapping
from msplatform.compute import oa_peak_analysis


SOURCE_COLUMNS = {
    "initial_x_mm",
    "initial_y_mm",
    "initial_z_mm",
    "initial_energy_eV",
}




def _plot_source_mapping_comparison(
    left_frame: pd.DataFrame,
    right_frame: pd.DataFrame,
    source_frame: pd.DataFrame,
    left_arrays: dict[str, np.ndarray],
    right_arrays: dict[str, np.ndarray],
    left_metrics: dict[str, Any],
    right_metrics: dict[str, Any],
    left_label: str,
    right_label: str,
    output: Path,
) -> None:
    figure, axes = plt.subplots(1, 2, figsize=(13.5, 5.8), constrained_layout=True)
    z = source_frame["initial_z_mm"].to_numpy()
    energy = source_frame["initial_energy_eV"].to_numpy()
    left_tof = left_frame["tof_us"].to_numpy()
    right_tof = right_frame["tof_us"].to_numpy()
    left_mean = float(np.mean(left_tof))
    right_mean = float(np.mean(right_tof))

    axes[0].scatter(
        z,
        1.0e3 * (left_tof - left_mean),
        c=energy,
        cmap="viridis",
        marker="o",
        s=22,
        alpha=0.45,
        label=f"{left_label} particles",
    )
    axes[0].scatter(
        z,
        1.0e3 * (right_tof - right_mean),
        c=energy,
        cmap="viridis",
        marker="x",
        s=24,
        alpha=0.55,
        label=f"{right_label} particles",
    )
    axes[0].plot(
        left_arrays["z_plot_mm"],
        1.0e3 * (left_arrays["z_quadratic_fit_tof_us"] - left_mean),
        linewidth=2.2,
        label=f"{left_label} quadratic fit",
    )
    axes[0].plot(
        right_arrays["z_plot_mm"],
        1.0e3 * (right_arrays["z_quadratic_fit_tof_us"] - right_mean),
        linewidth=2.2,
        label=f"{right_label} quadratic fit",
    )
    axes[0].set(
        xlabel="Initial z [mm]",
        ylabel="TOF - solver mean [ns]",
        title=(
            "Initial-z transfer mapping\n"
            f"vertices: {left_label}={left_metrics['quadratic_vertex_z_mm']:.4f} mm, "
            f"{right_label}={right_metrics['quadratic_vertex_z_mm']:.4f} mm"
        ),
    )
    axes[0].legend(fontsize=8)
    axes[0].grid(True, alpha=0.3)

    difference_ns = 1.0e3 * (right_tof - left_tof)
    fit_difference_ns = 1.0e3 * (
        right_arrays["z_quadratic_fit_tof_us"]
        - left_arrays["z_quadratic_fit_tof_us"]
    )
    points = axes[1].scatter(z, difference_ns, c=energy, cmap="viridis", s=24, alpha=0.65)
    axes[1].plot(
        left_arrays["z_plot_mm"],
        fit_difference_ns,
        color="black",
        linewidth=2.2,
        label=f"quadratic fit: {right_label} - {left_label}",
    )
    axes[1].axhline(float(np.mean(difference_ns)), color="red", linestyle="--", label="mean difference")
    axes[1].set(
        xlabel="Initial z [mm]",
        ylabel=f"{right_label} - {left_label} TOF [ns]",
        title="Paired solver TOF difference",
    )
    axes[1].legend(fontsize=8)
    axes[1].grid(True, alpha=0.3)
    figure.colorbar(points, ax=axes[1], label="Initial energy [eV]")
    output.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(output, dpi=220, facecolor="white")
    plt.close(figure)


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


def analyze_simion_recording(
    input_path: Path,
    output_dir: Path,
    nominal_mass_Da: float,
    expected_particles: int,
    expected_pa_instance: int,
    expected_detector_z_mm: float,
    detector_radius_mm: float,
    detector_center_x_mm: float = oa_peak_analysis.DEFAULT_DETECTOR_CENTER_X_MM,
    detector_center_y_mm: float = oa_peak_analysis.DEFAULT_DETECTOR_CENTER_Y_MM,
    column_overrides: dict[str, str] | None = None,
    declared_event: str | None = None,
    program_state: str = "on",
    export_detected_observations: bool = False,
) -> dict[str, Any]:
    result = oa_peak_analysis.analyze_single(
        input_path,
        output_dir,
        nominal_mass_Da,
        label="SIMION GUI Data Recording",
        detector_center_x_mm=detector_center_x_mm,
        detector_center_y_mm=detector_center_y_mm,
        column_overrides=column_overrides,
        declared_event=declared_event,
        export_detected_observations=export_detected_observations,
    )
    frame, import_metadata = oa_peak_analysis.read_particle_table(
        input_path,
        detector_center_x_mm,
        detector_center_y_mm,
        column_overrides=column_overrides,
        declared_event=declared_event,
    )
    audit = audit_simion_recording(
        frame,
        import_metadata,
        expected_particles,
        expected_pa_instance,
        expected_detector_z_mm,
        detector_radius_mm,
        program_state,
    )
    oa_peak_analysis.write_json(output_dir / "recording_audit.json", audit)
    result["recording_audit"] = audit
    result["status"] = audit["status"]
    oa_peak_analysis.write_json(output_dir / "metrics.json", result)
    return result


def _plot_comparison(
    left_metrics: dict[str, Any],
    left_spectra: dict[str, np.ndarray],
    right_metrics: dict[str, Any],
    right_spectra: dict[str, np.ndarray],
    comparison: dict[str, Any],
    comparison_spectra: dict[str, np.ndarray],
    left_label: str,
    right_label: str,
    output: Path,
) -> None:
    figure, axes = plt.subplots(2, 2, figsize=(12.5, 8.0), constrained_layout=True)
    axes[0, 0].plot(left_spectra["mass_grid_Da"], left_spectra["mass_density_normalized"], label=left_label)
    axes[0, 0].plot(right_spectra["mass_grid_Da"], right_spectra["mass_density_normalized"], label=right_label)
    axes[0, 0].set(
        xlabel="Nominal-relative apparent mass [Da]",
        ylabel="Normalized intensity", title="Nominal-relative mass peaks",
    )
    axes[0, 0].legend()

    grid = comparison_spectra["standardized_grid"]
    left_density = comparison_spectra["left_density_normalized"]
    right_density = comparison_spectra["right_density_normalized"]
    axes[0, 1].plot(grid, left_density, label=left_label)
    axes[0, 1].plot(grid, right_density, label=right_label)
    axes[0, 1].set(
        xlabel="(TOF-mean)/sample std",
        ylabel="Normalized intensity",
        title=f"Shape overlap={comparison['standardized_kde_overlap']:.3f}",
    )
    axes[0, 1].legend()

    axes[1, 0].plot(grid, left_density - right_density, color="black")
    axes[1, 0].axhline(0, color="0.4", linestyle="--")
    axes[1, 0].set(
        xlabel="(TOF-mean)/sample std",
        ylabel=f"{left_label} - {right_label}",
        title="Signed standardized-shape difference",
    )

    quantiles = np.linspace(0.01, 0.99, 99)
    left_quantiles = np.quantile(comparison_spectra["left_standardized_tof"], quantiles)
    right_quantiles = np.quantile(comparison_spectra["right_standardized_tof"], quantiles)
    axes[1, 1].scatter(right_quantiles, left_quantiles, s=12)
    axes[1, 1].plot([-3, 3], [-3, 3], "k--")
    axes[1, 1].set_aspect("equal", adjustable="box")
    paired_correlation = comparison["paired_standardized_tof_correlation"]
    relationship_text = (
        f"paired r={paired_correlation:.4f}"
        if paired_correlation is not None
        else "independent samples"
    )
    axes[1, 1].set(
        xlim=(-3, 3),
        ylim=(-3, 3),
        xlabel=f"{right_label} standardized TOF quantile",
        ylabel=f"{left_label} standardized TOF quantile",
        title=f"KS={comparison['standardized_ks_distance']:.3f}; {relationship_text}",
    )
    for axis in axes.flat:
        axis.grid(True, alpha=0.3)
    figure.suptitle(
        f"Peak comparison: R={left_metrics['mass_resolution']:.1f} vs {right_metrics['mass_resolution']:.1f}"
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(output, dpi=200, facecolor="white")
    plt.close(figure)


def _plot_detector_comparison(
    left_frame: pd.DataFrame,
    right_frame: pd.DataFrame,
    left_metrics: dict[str, float],
    right_metrics: dict[str, float],
    left_label: str,
    right_label: str,
    paired: bool,
    output: Path,
) -> None:
    left_x = left_frame["detector_x_mm"].to_numpy(dtype=float)
    left_y = left_frame["detector_y_mm"].to_numpy(dtype=float)
    right_x = right_frame["detector_x_mm"].to_numpy(dtype=float)
    right_y = right_frame["detector_y_mm"].to_numpy(dtype=float)
    extent = 1.08 * max(
        1.0,
        float(np.max(np.abs(np.concatenate((left_x, left_y, right_x, right_y))))),
    )

    figure, axes = plt.subplots(1, 3, figsize=(15.5, 5.2), constrained_layout=True)
    datasets = (
        (axes[0], left_x, left_y, left_metrics, left_label, "tab:blue"),
        (axes[1], right_x, right_y, right_metrics, right_label, "tab:orange"),
    )
    for axis, x, y, metrics, label, color in datasets:
        axis.scatter(x, y, s=22, alpha=0.75, color=color, edgecolors="none")
        axis.scatter(
            metrics["impact_centroid_x_mm"],
            metrics["impact_centroid_y_mm"],
            marker="x",
            s=90,
            linewidths=2.0,
            color="black",
            label="centroid",
        )
        axis.set_title(
            f"{label}\nRMS radius={metrics['impact_rms_radius_mm']:.3f} mm"
        )
        axis.legend(loc="upper right")

    axes[2].scatter(
        left_x,
        left_y,
        s=26,
        alpha=0.65,
        color="tab:blue",
        label=left_label,
    )
    axes[2].scatter(
        right_x,
        right_y,
        s=24,
        alpha=0.65,
        facecolors="none",
        edgecolors="tab:orange",
        linewidths=1.0,
        label=right_label,
    )
    if paired:
        for left_x_value, left_y_value, right_x_value, right_y_value in zip(
            left_x, left_y, right_x, right_y, strict=True
        ):
            axes[2].plot(
                (left_x_value, right_x_value),
                (left_y_value, right_y_value),
                color="0.65",
                linewidth=0.35,
                alpha=0.55,
                zorder=0,
            )
        axes[2].set_title("Paired landing displacement")
    else:
        axes[2].set_title("Landing overlay")
    axes[2].legend(loc="upper right")

    for axis in axes:
        axis.axhline(0.0, color="0.75", linewidth=0.8)
        axis.axvline(0.0, color="0.75", linewidth=0.8)
        axis.set(
            xlim=(-extent, extent),
            ylim=(-extent, extent),
            xlabel="Detector local x [mm]",
            ylabel="Detector local y [mm]",
        )
        axis.set_aspect("equal", adjustable="box")
        axis.grid(True, alpha=0.25)
    figure.suptitle("Detector-plane landing comparison")
    output.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(output, dpi=200, facecolor="white")
    plt.close(figure)


def analyze_comparison(
    left_path: Path,
    right_path: Path,
    output_dir: Path,
    nominal_mass_Da: float,
    left_label: str = "left",
    right_label: str = "right",
    paired_particle_ids_required: bool = False,
    bootstrap_resamples: int = 0,
    bootstrap_seed: int = 20260715,
    contract_path: Path = oa_peak_analysis.DEFAULT_CONTRACT,
) -> dict[str, Any]:
    if bootstrap_resamples > 0 and not paired_particle_ids_required:
        raise ValueError("Paired bootstrap requires explicit paired_particle_ids_required=True")
    contract, settings = oa_peak_analysis.load_contract(contract_path)
    left_frame, left_import = oa_peak_analysis.read_particle_table(left_path)
    right_frame, right_import = oa_peak_analysis.read_particle_table(right_path)
    if paired_particle_ids_required and not np.array_equal(
        left_frame["particle_id"].to_numpy(), right_frame["particle_id"].to_numpy()
    ):
        raise ValueError("Paired comparison requires identical ordered particle_id values")
    if paired_particle_ids_required and (
        left_import["particle_id_generated"] or right_import["particle_id_generated"]
    ):
        raise ValueError("Paired comparison forbids generated particle_id values")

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
    source_frame: pd.DataFrame | None = None
    if paired_particle_ids_required and SOURCE_COLUMNS.issubset(right_frame.columns):
        source_frame = right_frame
    elif paired_particle_ids_required and SOURCE_COLUMNS.issubset(left_frame.columns):
        source_frame = left_frame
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
    result = {
        "schema_version": int(contract["schema_version"]),
        "status": "PASS",
        "nominal_mass_Da": nominal_mass_Da,
        "left": {
            "label": left_label,
            "path": str(left_path.resolve()),
            "sha256": file_sha256(left_path),
            "import": left_import,
            "metrics": left_metrics,
        },
        "right": {
            "label": right_label,
            "path": str(right_path.resolve()),
            "sha256": file_sha256(right_path),
            "import": right_import,
            "metrics": right_metrics,
        },
        "comparison": comparison,
        "settings": settings.to_dict(),
        "runtime": oa_peak_analysis.runtime_provenance(contract_path),
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    result["source_mapping_product"] = None
    if source_frame is not None and left_source_arrays is not None and right_source_arrays is not None:
        paired_observations = pd.DataFrame(
            {
                "particle_id": left_frame["particle_id"].to_numpy(),
                "initial_x_mm": source_frame["initial_x_mm"].to_numpy(),
                "initial_y_mm": source_frame["initial_y_mm"].to_numpy(),
                "initial_z_mm": source_frame["initial_z_mm"].to_numpy(),
                "initial_energy_eV": source_frame["initial_energy_eV"].to_numpy(),
                f"{left_label}_tof_us": left_frame["tof_us"].to_numpy(),
                f"{right_label}_tof_us": right_frame["tof_us"].to_numpy(),
                f"{right_label}_minus_{left_label}_tof_ns": paired_tof_delta_ns,
            }
        )
        result["source_mapping_product"] = write_paired_source_mapping(
            output_dir, paired_observations, left_label=left_label, right_label=right_label,
            provenance={"sample_relationship": comparison["sample_relationship"],
                        "left": result["left"], "right": result["right"],
                        "nominal_mass_Da": nominal_mass_Da,
                        "source_label": right_label if source_frame is right_frame else left_label})
    oa_peak_analysis.write_json(output_dir / "comparison_metrics.json", result)
    pd.DataFrame(
        {
            "standardized_grid": comparison_spectra["standardized_grid"],
            f"{left_label}_density": comparison_spectra["left_density"],
            f"{right_label}_density": comparison_spectra["right_density"],
            f"{left_label}_intensity_normalized": comparison_spectra["left_density_normalized"],
            f"{right_label}_intensity_normalized": comparison_spectra["right_density_normalized"],
        }
    ).to_csv(output_dir / "comparison_spectra.csv", index=False)
    _plot_comparison(
        left_metrics,
        left_spectra,
        right_metrics,
        right_spectra,
        comparison,
        comparison_spectra,
        left_label,
        right_label,
        output_dir / "peak_shape_comparison.png",
    )
    if detector_comparison is not None:
        if paired_landing:
            detector_particles = pd.DataFrame(
                {
                    "particle_id": left_frame["particle_id"].to_numpy(),
                    f"{left_label}_detector_x_mm": left_frame[
                        "detector_x_mm"
                    ].to_numpy(),
                    f"{left_label}_detector_y_mm": left_frame[
                        "detector_y_mm"
                    ].to_numpy(),
                    f"{right_label}_detector_x_mm": right_frame[
                        "detector_x_mm"
                    ].to_numpy(),
                    f"{right_label}_detector_y_mm": right_frame[
                        "detector_y_mm"
                    ].to_numpy(),
                }
            )
            detector_particles["paired_landing_distance_mm"] = np.hypot(
                right_frame["detector_x_mm"].to_numpy()
                - left_frame["detector_x_mm"].to_numpy(),
                right_frame["detector_y_mm"].to_numpy()
                - left_frame["detector_y_mm"].to_numpy(),
            )
        else:
            detector_particles = pd.concat(
                (
                    left_frame[["particle_id", "detector_x_mm", "detector_y_mm"]]
                    .assign(solver=left_label),
                    right_frame[["particle_id", "detector_x_mm", "detector_y_mm"]]
                    .assign(solver=right_label),
                ),
                ignore_index=True,
            )
        detector_particles.to_csv(
            output_dir / "detector_landing_particles.csv", index=False
        )
        _plot_detector_comparison(
            left_frame,
            right_frame,
            left_metrics["detector"],
            right_metrics["detector"],
            left_label,
            right_label,
            paired_landing,
            output_dir / "detector_landing_comparison.png",
        )
    if (
        source_frame is not None
        and left_source_arrays is not None
        and right_source_arrays is not None
    ):
        pd.DataFrame(
            {
                "initial_z_mm": left_source_arrays["z_plot_mm"],
                f"{left_label}_quadratic_fit_tof_us": left_source_arrays[
                    "z_quadratic_fit_tof_us"
                ],
                f"{right_label}_quadratic_fit_tof_us": right_source_arrays[
                    "z_quadratic_fit_tof_us"
                ],
                f"{right_label}_minus_{left_label}_fit_tof_ns": 1.0e3
                * (
                    right_source_arrays["z_quadratic_fit_tof_us"]
                    - left_source_arrays["z_quadratic_fit_tof_us"]
                ),
            }
        ).to_csv(output_dir / "source_mapping_fits.csv", index=False)
        _plot_source_mapping_comparison(
            left_frame,
            right_frame,
            source_frame,
            left_source_arrays,
            right_source_arrays,
            left_source,
            right_source,
            left_label,
            right_label,
            output_dir / "source_mapping_comparison.png",
        )
    return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    def add_column_mapping_arguments(command_parser: argparse.ArgumentParser) -> None:
        command_parser.add_argument("--particle-id-column")
        command_parser.add_argument("--tof-column")
        command_parser.add_argument("--event-column")
        command_parser.add_argument("--pa-instance-column")
        command_parser.add_argument("--x-column")
        command_parser.add_argument("--y-column")
        command_parser.add_argument("--z-column")
        command_parser.add_argument("--declared-event")

    single = subparsers.add_parser("single", help="Analyze one CSV or XLSX particle table")
    single.add_argument("input", type=Path)
    single.add_argument("--mass", type=float, required=True, dest="nominal_mass_Da")
    single.add_argument("--output", type=Path, required=True)
    single.add_argument("--label")
    single.add_argument("--detector-center-x-mm", type=float, default=oa_peak_analysis.DEFAULT_DETECTOR_CENTER_X_MM)
    single.add_argument("--detector-center-y-mm", type=float, default=oa_peak_analysis.DEFAULT_DETECTOR_CENTER_Y_MM)
    single.add_argument("--export-detected-observations", action="store_true",
                        help="Explicitly export selected detector observations as self-describing Parquet")
    add_column_mapping_arguments(single)

    recording = subparsers.add_parser(
        "simion-recording", help="Analyze and strictly audit a SIMION GUI export"
    )
    recording.add_argument("input", type=Path)
    recording.add_argument("--mass", type=float, required=True, dest="nominal_mass_Da")
    recording.add_argument("--output", type=Path, required=True)
    recording.add_argument("--expected-particles", type=int, required=True)
    recording.add_argument("--expected-pa-instance", type=int, required=True)
    recording.add_argument("--expected-detector-z-mm", type=float, required=True)
    recording.add_argument("--detector-radius-mm", type=float, required=True)
    recording.add_argument("--detector-center-x-mm", type=float, default=oa_peak_analysis.DEFAULT_DETECTOR_CENTER_X_MM)
    recording.add_argument("--detector-center-y-mm", type=float, default=oa_peak_analysis.DEFAULT_DETECTOR_CENTER_Y_MM)
    recording.add_argument("--program-state", choices=("on", "off"), default="on")
    recording.add_argument("--export-detected-observations", action="store_true")
    add_column_mapping_arguments(recording)

    compare = subparsers.add_parser("compare", help="Compare two solver particle tables")
    compare.add_argument("left", type=Path)
    compare.add_argument("right", type=Path)
    compare.add_argument("--mass", type=float, required=True, dest="nominal_mass_Da")
    compare.add_argument("--output", type=Path, required=True)
    compare.add_argument("--left-label", default="left")
    compare.add_argument("--right-label", default="right")
    compare.add_argument("--require-paired-particle-ids", action="store_true")
    compare.add_argument("--bootstrap-resamples", type=int, default=0)
    compare.add_argument("--bootstrap-seed", type=int, default=20260715)

    return parser


def main(argv: list[str] | None = None) -> int:
    arguments = build_parser().parse_args(argv)
    column_overrides = {
        canonical: value
        for canonical, value in {
            "particle_id": getattr(arguments, "particle_id_column", None),
            "tof_us": getattr(arguments, "tof_column", None),
            "event": getattr(arguments, "event_column", None),
            "pa_instance": getattr(arguments, "pa_instance_column", None),
            "detector_x_mm": getattr(arguments, "x_column", None),
            "detector_y_mm": getattr(arguments, "y_column", None),
            "detector_z_mm": getattr(arguments, "z_column", None),
        }.items()
        if value is not None
    }
    try:
        if arguments.command == "single":
            result = oa_peak_analysis.analyze_single(
                arguments.input,
                arguments.output,
                arguments.nominal_mass_Da,
                arguments.label,
                arguments.detector_center_x_mm,
                arguments.detector_center_y_mm,
                column_overrides=column_overrides,
                declared_event=arguments.declared_event,
                export_detected_observations=arguments.export_detected_observations,
            )
        elif arguments.command == "simion-recording":
            result = analyze_simion_recording(
                arguments.input,
                arguments.output,
                arguments.nominal_mass_Da,
                arguments.expected_particles,
                arguments.expected_pa_instance,
                arguments.expected_detector_z_mm,
                arguments.detector_radius_mm,
                arguments.detector_center_x_mm,
                arguments.detector_center_y_mm,
                column_overrides=column_overrides,
                declared_event=arguments.declared_event,
                export_detected_observations=arguments.export_detected_observations,
                program_state=arguments.program_state,
            )
        elif arguments.command == "compare":
            result = analyze_comparison(
                arguments.left,
                arguments.right,
                arguments.output,
                arguments.nominal_mass_Da,
                arguments.left_label,
                arguments.right_label,
                arguments.require_paired_particle_ids,
                arguments.bootstrap_resamples,
                arguments.bootstrap_seed,
            )
        else:
            raise AssertionError(f"unsupported command: {arguments.command}")
    except Exception as error:  # CLI gate must return a nonzero status with a concise cause.
        print(f"STATUS=FAIL\nERROR={type(error).__name__}: {error}", file=sys.stderr)
        return 1
    print(f"STATUS={result['status']}")
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
