"""Canonical solver-independent oa-TOF peak metrics.

This module contains numerical definitions only.  File parsing, plotting and
workflow orchestration live in ``single_reflection_analysis.py`` so the metrics can be
tested without a GUI or artifact workspace.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from numbers import Integral, Real
import math
from statistics import mean
from typing import Any

import numpy as np


FWHM_FACTOR = 2.0 * np.sqrt(2.0 * np.log(2.0))


@dataclass(frozen=True)
class AnalysisSettings:
    """Versioned numerical settings mirrored by analysis_contract.json."""

    grid_points: int = 4001
    bandwidth_multiplier: float = 1.06
    mode_threshold_fraction: float = 0.10
    standardized_grid_min: float = -6.0
    standardized_grid_max: float = 6.0
    standardized_grid_points: int = 2001

    def __post_init__(self) -> None:
        for name in ("grid_points", "standardized_grid_points"):
            value = getattr(self, name)
            if isinstance(value, (bool, np.bool_)) or not isinstance(value, Integral) or value < 3:
                raise ValueError(f"{name} must be an integer of at least three")
        for name in (
            "bandwidth_multiplier", "mode_threshold_fraction",
            "standardized_grid_min", "standardized_grid_max",
        ):
            value = getattr(self, name)
            if isinstance(value, (bool, np.bool_)) or not isinstance(value, Real) or not np.isfinite(value):
                raise ValueError(f"{name} must be a finite real number")
        if self.bandwidth_multiplier <= 0:
            raise ValueError("bandwidth_multiplier must be positive")
        if not 0 <= self.mode_threshold_fraction <= 1:
            raise ValueError("mode_threshold_fraction must be between zero and one inclusive")
        if self.standardized_grid_min >= self.standardized_grid_max:
            raise ValueError("standardized_grid_min must be less than standardized_grid_max")

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["bandwidth_rule"] = (
            "bandwidth_multiplier*sample_standard_deviation*N^(-1/5)"
        )
        result["half_height_interpolation"] = "linear"
        return result


def _as_valid_sample(values: np.ndarray, name: str) -> np.ndarray:
    sample = np.asarray(values, dtype=float).reshape(-1)
    if sample.size < 3:
        raise ValueError(f"{name} requires at least three samples")
    if not np.all(np.isfinite(sample)):
        raise ValueError(f"{name} contains non-finite values")
    if np.std(sample, ddof=1) <= 0:
        raise ValueError(f"{name} has zero variance")
    return sample


def _kde_density(
    sample: np.ndarray,
    grid: np.ndarray,
    settings: AnalysisSettings,
) -> np.ndarray:
    from scipy import stats

    factor = settings.bandwidth_multiplier * sample.size ** (-1.0 / 5.0)
    estimator = stats.gaussian_kde(sample, bw_method=factor)
    return np.asarray(estimator(grid), dtype=float)


def _spectrum_grid(sample: np.ndarray, settings: AnalysisSettings) -> np.ndarray:
    sample_std = float(np.std(sample, ddof=1))
    sample_range = float(np.ptp(sample))
    padding = max(0.20 * sample_range, 4.0 * sample_std, np.finfo(float).eps)
    return np.linspace(
        float(np.min(sample)) - padding,
        float(np.max(sample)) + padding,
        settings.grid_points,
    )


def _linear_crossing(
    x1: float, y1: float, x2: float, y2: float, target: float
) -> float:
    if y2 == y1:
        return 0.5 * (x1 + x2)
    return x1 + (target - y1) * (x2 - x1) / (y2 - y1)


def half_height_width(
    grid: np.ndarray, density: np.ndarray
) -> tuple[float, float, float, int]:
    """Return direct FWHM, left/right crossings and the global peak index.

    The equal-length, finite 1D arrays need at least three points, a strictly
    increasing grid and nonnegative density with a positive maximum. The nearest
    half-height crossing on each side of the first global maximum is linearly
    interpolated; a missing crossing fails instead of reporting a truncated width.
    Width and crossings retain the units of the caller's grid.
    """

    if np.iscomplexobj(grid) or np.iscomplexobj(density):
        raise ValueError("grid and density must contain real values")
    grid = np.asarray(grid, dtype=float)
    density = np.asarray(density, dtype=float)
    if grid.ndim != 1 or density.ndim != 1:
        raise ValueError("grid and density must be one-dimensional")
    if grid.size != density.size or grid.size < 3:
        raise ValueError("grid and density must have equal length of at least three")
    if not np.all(np.isfinite(grid)) or not np.all(np.isfinite(density)):
        raise ValueError("grid and density must contain only finite values")
    if not np.all(grid[1:] > grid[:-1]):
        raise ValueError("grid must be strictly increasing")
    if np.any(density < 0) or not np.any(density > 0):
        raise ValueError("density must be nonnegative with a positive maximum")

    peak_index = int(np.argmax(density))
    half_height = 0.5 * float(density[peak_index])
    left_candidates = np.flatnonzero(density[: peak_index + 1] <= half_height)
    right_candidates = np.flatnonzero(density[peak_index:] <= half_height)
    if left_candidates.size == 0 or right_candidates.size == 0:
        missing = "both" if left_candidates.size == right_candidates.size == 0 else (
            "left" if left_candidates.size == 0 else "right"
        )
        raise ValueError(f"density grid does not bracket {missing} half-height crossing(s)")

    left_below = int(left_candidates[-1])
    right_below = peak_index + int(right_candidates[0])
    if left_below >= peak_index or right_below <= peak_index:
        raise ValueError("Degenerate half-height bracket")

    left = _linear_crossing(
        float(grid[left_below]),
        float(density[left_below]),
        float(grid[left_below + 1]),
        float(density[left_below + 1]),
        half_height,
    )
    right = _linear_crossing(
        float(grid[right_below - 1]),
        float(density[right_below - 1]),
        float(grid[right_below]),
        float(density[right_below]),
        half_height,
    )
    return right - left, left, right, peak_index


def _significant_mode_count(
    density: np.ndarray, threshold_fraction: float
) -> int:
    peak = float(np.max(density))
    local_maximum = (density[1:-1] > density[:-2]) & (
        density[1:-1] >= density[2:]
    )
    significant = density[1:-1] >= threshold_fraction * peak
    return int(np.count_nonzero(local_maximum & significant))


def _validate_equal_weights(weights: np.ndarray | None, count: int) -> float:
    """Validate equal positive relative weights and retain their actual sum."""
    if weights is None:
        return float(count)
    supplied = np.asarray(weights)
    if (supplied.shape != (count,) or supplied.dtype.kind not in "iuf"
            or any(isinstance(value, (bool, np.bool_)) for value in np.asarray(weights, dtype=object).flat)):
        raise ValueError("weights must be one real numeric value per sample, without booleans")
    values = supplied.astype(float)
    if not np.all(np.isfinite(values)) or np.any(values <= 0):
        raise ValueError("weights must be positive and finite")
    if not np.all(values == values[0]):
        raise ValueError("nonuniform weights are not supported by equal-particle KDE")
    with np.errstate(over="ignore"):
        weight_sum = float(values.sum())
    if not np.isfinite(weight_sum):
        raise ValueError("weight sum must be finite")
    return weight_sum


def _time_peak_metrics(
    tof: np.ndarray, settings: AnalysisSettings,
) -> tuple[dict[str, Any], dict[str, np.ndarray]]:
    from scipy import stats

    time_grid = _spectrum_grid(tof, settings)
    time_density = _kde_density(tof, time_grid, settings)
    width, left, right, peak_index = half_height_width(time_grid, time_density)
    mean = float(np.mean(tof))
    std = float(np.std(tof, ddof=1))
    standardized = (tof - mean) / std
    metrics = {
        "particles": int(tof.size),
        "mean_tof_us": mean,
        "std_tof_ns": std * 1.0e3,
        "direct_fwhm_tof_ns": width * 1.0e3,
        "gaussian_proxy_fwhm_tof_ns": FWHM_FACTOR * std * 1.0e3,
        "time_equivalent_resolution": mean / (2.0 * width),
        "tof_skewness": float(stats.skew(tof, bias=False)),
        "tof_excess_kurtosis": float(stats.kurtosis(tof, fisher=True, bias=False)),
        "significant_time_kde_modes": _significant_mode_count(
            time_density, settings.mode_threshold_fraction
        ),
        "tail_fraction_outside_3sigma": float(np.mean(np.abs(standardized) > 3.0)),
    }
    spectra = {
        "tof_us": tof,
        "time_grid_us": time_grid,
        "time_density": time_density,
        "time_density_normalized": time_density / np.max(time_density),
        "time_half_left_us": np.asarray(left),
        "time_half_right_us": np.asarray(right),
        "time_peak_us": np.asarray(time_grid[peak_index]),
    }
    return metrics, spectra


def _peak_result_metadata(
    method_id: str, mass_axis: dict[str, Any] | None,
    settings: AnalysisSettings, count: int, weight_sum: float,
) -> dict[str, Any]:
    # Projects bind validated clock evidence; a numerical TOF array proves none.
    return {
        "schema_version": 1,
        "method_id": method_id,
        "time_reference": {"kind": "caller_supplied_tof", "clock_qualification": "unspecified"},
        "weight_policy": "equal_positive_relative_weights",
        "sample_count": count,
        "weight_sum": weight_sum,
        "effective_sample_count": float(count),
        "sample_sigma_ddof": 1,
        "settings": settings.to_dict(),
        "units": {"tof": "us", "time_width": "ns", "time_density": "1/us"},
        "status": "computed",
        "scientific_qualification": "not_assessed",
        "mass_axis": mass_axis,
    }


def compute_time_peak_metrics(
    tof_us: np.ndarray,
    settings: AnalysisSettings | None = None,
    *,
    weights: np.ndarray | None = None,
) -> tuple[dict[str, Any], dict[str, np.ndarray]]:
    """Direct time KDE/FWHM without inventing a mass or a clock qualification.

    Samples are positive finite real TOFs in microseconds. Explicit weights must
    be positive, finite and equal; the sample sigma remains ddof=1. The project
    owns the common time reference and the detected population selection.
    """
    if np.iscomplexobj(tof_us):
        raise ValueError("tof_us must contain real values")
    if np.asarray(tof_us).ndim != 1:
        raise ValueError("tof_us must be one-dimensional")
    tof = _as_valid_sample(tof_us, "tof_us")
    if np.any(tof <= 0):
        raise ValueError("tof_us must be positive")
    weight_sum = _validate_equal_weights(weights, tof.size)
    settings = settings or AnalysisSettings()
    metrics, spectra = _time_peak_metrics(tof, settings)
    metrics["analysis_metadata"] = _peak_result_metadata(
        "common_gaussian_kde_time_v2", None, settings, int(tof.size), weight_sum
    )
    return metrics, spectra


def compute_peak_metrics(
    tof_us: np.ndarray,
    nominal_mass_Da: float,
    settings: AnalysisSettings | None = None,
    *,
    weights: np.ndarray | None = None,
    include_result_metadata: bool = False,
) -> tuple[dict[str, Any], dict[str, np.ndarray]]:
    """Retain the nominal mean-relative mass mapping and legacy metric values.

    This is not absolute mass calibration. The optional result metadata names
    the mapping without changing the frozen legacy result field set by default.
    """
    settings = settings or AnalysisSettings()
    if np.iscomplexobj(tof_us):
        raise ValueError("tof_us must contain real values")
    tof = _as_valid_sample(tof_us, "tof_us")
    if np.any(tof <= 0):
        raise ValueError("tof_us must be positive")
    if not np.isfinite(nominal_mass_Da) or nominal_mass_Da <= 0:
        raise ValueError("nominal_mass_Da must be positive")
    weight_sum = _validate_equal_weights(weights, tof.size)
    time_metrics, time_spectra = _time_peak_metrics(tof, settings)
    mean_tof_us = time_metrics["mean_tof_us"]
    apparent_mass = nominal_mass_Da * (tof / mean_tof_us) ** 2
    mass_grid = _spectrum_grid(apparent_mass, settings)
    mass_density = _kde_density(apparent_mass, mass_grid, settings)
    mass_fwhm_Da, mass_left, mass_right, mass_peak_index = half_height_width(mass_grid, mass_density)
    std_mass_Da = float(np.std(apparent_mass, ddof=1))
    mass_peak_Da = float(mass_grid[mass_peak_index])
    left_hwhm_Da = mass_peak_Da - mass_left
    right_hwhm_Da = mass_right - mass_peak_Da
    metrics: dict[str, Any] = {
        "particles": int(tof.size),
        "nominal_mass_Da": float(nominal_mass_Da),
        **{key: value for key, value in time_metrics.items()
           if key not in {"particles", "significant_time_kde_modes"}},
        "mean_apparent_mass_Da": float(np.mean(apparent_mass)),
        "std_apparent_mass_Da": std_mass_Da,
        "kde_peak_mass_Da": mass_peak_Da,
        "direct_fwhm_mass_Da": mass_fwhm_Da,
        "gaussian_proxy_fwhm_mass_Da": FWHM_FACTOR * std_mass_Da,
        "mass_resolution": float(nominal_mass_Da / mass_fwhm_Da),
        "left_hwhm_mass_Da": left_hwhm_Da,
        "right_hwhm_mass_Da": right_hwhm_Da,
        "hwhm_asymmetry_right_over_left": right_hwhm_Da / left_hwhm_Da,
        "significant_kde_modes": _significant_mode_count(mass_density, settings.mode_threshold_fraction),
        "direct_vs_gaussian_mass_fwhm_difference_pct": 100.0
        * (mass_fwhm_Da - FWHM_FACTOR * std_mass_Da) / (FWHM_FACTOR * std_mass_Da),
        "direct_mass_vs_time_resolution_difference_pct": 100.0
        * (nominal_mass_Da / mass_fwhm_Da - time_metrics["time_equivalent_resolution"])
        / (nominal_mass_Da / mass_fwhm_Da),
    }
    spectra = {
        **time_spectra,
        "apparent_mass_Da": apparent_mass,
        "mass_grid_Da": mass_grid,
        "mass_density": mass_density,
        "mass_density_normalized": mass_density / np.max(mass_density),
        "mass_half_left_Da": np.asarray(mass_left),
        "mass_half_right_Da": np.asarray(mass_right),
        "mass_peak_Da": np.asarray(mass_peak_Da),
    }
    if include_result_metadata:
        metrics["analysis_metadata"] = _peak_result_metadata("common_gaussian_kde_nominal_mass_v1", {
            "quantity": "mass", "unit": "Da", "mapping_method": "nominal_mean_relative_square_v1",
            "nominal_mass_amu": float(nominal_mass_Da), "reference_tof_us": mean_tof_us,
            "absolute_calibration": False,
        }, settings, int(tof.size), weight_sum)
    return metrics, spectra



def compute_nominal_mass_peak_metrics(
    tof_us: np.ndarray,
    nominal_mass_Da: float,
    settings: AnalysisSettings | None = None,
    *,
    weights: np.ndarray | None = None,
) -> tuple[dict[str, Any], dict[str, np.ndarray]]:
    """Return strict nominal-mass results with mandatory version-2 metadata.

    The numerical implementation and method identity are shared with the legacy
    API. The mass axis is mean-relative, not an absolute mass calibration.
    """
    if (isinstance(nominal_mass_Da, (bool, np.bool_))
            or not isinstance(nominal_mass_Da, Real)
            or not np.isfinite(nominal_mass_Da) or nominal_mass_Da <= 0):
        raise ValueError("nominal_mass_Da must be a finite positive real number")
    if np.asarray(tof_us).ndim != 1:
        raise ValueError("tof_us must be one-dimensional")
    metrics, spectra = compute_peak_metrics(
        tof_us, nominal_mass_Da, settings, weights=weights,
        include_result_metadata=True,
    )
    metrics["nominal_mass_resolution_fwhm"] = metrics.pop("mass_resolution")
    metadata = metrics["analysis_metadata"]
    metadata["schema_version"] = 2
    metadata["fwhm_definition"] = {
        "peak_selection": "first_global_kde_maximum",
        "crossings": "nearest_half_height_crossing_on_each_side",
        "interpolation": "linear",
        "resolution": "nominal_mass_Da / direct_fwhm_mass_Da",
    }
    return metrics, spectra


def compute_detector_metrics(
    detector_x_mm: np.ndarray, detector_y_mm: np.ndarray
) -> dict[str, float]:
    x = np.asarray(detector_x_mm, dtype=float).reshape(-1)
    y = np.asarray(detector_y_mm, dtype=float).reshape(-1)
    if x.size != y.size or x.size == 0:
        raise ValueError("detector x/y arrays must have equal nonzero length")
    if not np.all(np.isfinite(x)) or not np.all(np.isfinite(y)):
        raise ValueError("detector coordinates contain non-finite values")
    radius = np.hypot(x, y)
    return {
        "impact_centroid_x_mm": float(np.mean(x)),
        "impact_centroid_y_mm": float(np.mean(y)),
        "impact_rms_radius_mm": float(np.sqrt(np.mean(radius**2))),
        "impact_r95_mm": float(np.quantile(radius, 0.95, method="linear")),
        "impact_max_radius_mm": float(np.max(radius)),
    }


def _validate_paired_particle_ids(
    left_particle_ids: np.ndarray | None,
    right_particle_ids: np.ndarray | None,
    left_size: int,
    right_size: int,
) -> None:
    """Require explicit, unique, identically ordered integer cohort identities."""
    if left_particle_ids is None or right_particle_ids is None:
        raise ValueError("Paired analysis requires both left_particle_ids and right_particle_ids")
    # Preserve integers and mixed bool/int inputs without narrowing or coercion.
    left_ids = np.asarray(left_particle_ids, dtype=object)
    right_ids = np.asarray(right_particle_ids, dtype=object)
    for name, ids, size in (("left_particle_ids", left_ids, left_size),
                            ("right_particle_ids", right_ids, right_size)):
        if ids.ndim != 1 or ids.size != size:
            raise ValueError(f"{name} must be one-dimensional and match its TOF sample length")
        if any(isinstance(pid, (bool, np.bool_)) or not isinstance(pid, Integral) for pid in ids):
            raise ValueError(f"{name} must contain integer IDs, not bool or coerced values")
        if len(set(ids)) != ids.size:
            raise ValueError(f"{name} contains duplicate particle IDs")
    if not np.array_equal(left_ids, right_ids):
        raise ValueError("Paired analysis requires identical ordered particle IDs")


def compare_peak_shapes(
    left_tof_us: np.ndarray,
    right_tof_us: np.ndarray,
    settings: AnalysisSettings | None = None,
    *,
    left_particle_ids: np.ndarray | None = None,
    right_particle_ids: np.ndarray | None = None,
) -> tuple[dict[str, Any], dict[str, np.ndarray]]:
    """Compare standardized peak structure independently of absolute width.

    Without IDs only distribution statistics are returned; paired correlation is
    null. Supplying IDs requires both unique, integer arrays in identical order.
    Callers establish their common source provenance; no IDs are generated,
    sorted or intersected here.
    """

    from scipy import stats

    settings = settings or AnalysisSettings()
    left = _as_valid_sample(left_tof_us, "left_tof_us")
    right = _as_valid_sample(right_tof_us, "right_tof_us")
    paired = left_particle_ids is not None or right_particle_ids is not None
    if paired:
        _validate_paired_particle_ids(left_particle_ids, right_particle_ids, left.size, right.size)
    left_standardized = (left - np.mean(left)) / np.std(left, ddof=1)
    right_standardized = (right - np.mean(right)) / np.std(right, ddof=1)
    grid = np.linspace(
        settings.standardized_grid_min,
        settings.standardized_grid_max,
        settings.standardized_grid_points,
    )
    left_density = _kde_density(left_standardized, grid, settings)
    right_density = _kde_density(right_standardized, grid, settings)
    ks_result = stats.ks_2samp(left_standardized, right_standardized)
    paired_correlation: float | None = None
    if paired:
        paired_correlation = float(np.corrcoef(left_standardized, right_standardized)[0, 1])

    comparison = {
        "left_particles": int(left.size),
        "right_particles": int(right.size),
        "mean_tof_difference_right_minus_left_ns": float(
            (np.mean(right) - np.mean(left)) * 1.0e3
        ),
        "standardized_kde_overlap": float(
            np.trapezoid(np.minimum(left_density, right_density), grid)
        ),
        "standardized_ks_distance": float(ks_result.statistic),
        "standardized_ks_pvalue": float(ks_result.pvalue),
        "paired_standardized_tof_correlation": paired_correlation,
    }
    spectra = {
        "standardized_grid": grid,
        "left_density": left_density,
        "right_density": right_density,
        "left_density_normalized": left_density / np.max(left_density),
        "right_density_normalized": right_density / np.max(right_density),
        "left_standardized_tof": left_standardized,
        "right_standardized_tof": right_standardized,
    }
    return comparison, spectra


def _r_squared(observed: np.ndarray, fitted: np.ndarray) -> float:
    residual = float(np.sum((observed - fitted) ** 2))
    total = float(np.sum((observed - np.mean(observed)) ** 2))
    if total <= 0:
        raise ValueError("R-squared requires a nonconstant response")
    return 1.0 - residual / total


def _optional_r_squared(
    observed: np.ndarray, fitted: np.ndarray
) -> float | None:
    if float(np.sum((observed - np.mean(observed)) ** 2)) <= 0:
        return None
    return _r_squared(observed, fitted)


def _correlation(a: np.ndarray, b: np.ndarray) -> float | None:
    if np.std(a, ddof=1) <= 0 or np.std(b, ddof=1) <= 0:
        return None
    return float(np.corrcoef(a, b)[0, 1])


def compute_source_mapping_metrics(
    tof_us: np.ndarray,
    initial_x_mm: np.ndarray,
    initial_y_mm: np.ndarray,
    initial_z_mm: np.ndarray,
    initial_energy_eV: np.ndarray,
    z_bins: int = 10,
) -> tuple[dict[str, Any], dict[str, np.ndarray]]:
    """Quantify initial-condition to TOF mapping without solver-specific APIs."""

    tof = _as_valid_sample(tof_us, "tof_us")
    predictors = {
        "initial_x_mm": np.asarray(initial_x_mm, dtype=float).reshape(-1),
        "initial_y_mm": np.asarray(initial_y_mm, dtype=float).reshape(-1),
        "initial_z_mm": np.asarray(initial_z_mm, dtype=float).reshape(-1),
        "initial_energy_eV": np.asarray(initial_energy_eV, dtype=float).reshape(-1),
    }
    for name, values in predictors.items():
        if values.size != tof.size:
            raise ValueError(f"{name} length differs from tof_us")
        if not np.all(np.isfinite(values)):
            raise ValueError(f"{name} contains non-finite values")
    if z_bins < 2:
        raise ValueError("z_bins must be at least 2")

    x = predictors["initial_x_mm"]
    y = predictors["initial_y_mm"]
    z = predictors["initial_z_mm"]
    energy = predictors["initial_energy_eV"]
    xc, yc = x - np.mean(x), y - np.mean(y)
    zc, ec = z - np.mean(z), energy - np.mean(energy)

    linear_design = np.column_stack((np.ones(tof.size), xc, yc, zc, ec))
    linear_fit = linear_design @ np.linalg.lstsq(linear_design, tof, rcond=None)[0]
    quadratic_design = np.column_stack((linear_design, zc**2))
    quadratic_fit = quadratic_design @ np.linalg.lstsq(
        quadratic_design, tof, rcond=None
    )[0]
    z_only_design = np.column_stack((np.ones(tof.size), zc, zc**2))
    z_only_coefficients = np.linalg.lstsq(z_only_design, tof, rcond=None)[0]
    z_only_fit = z_only_design @ z_only_coefficients

    curvature = float(z_only_coefficients[2])
    vertex_z_mm = (
        float(np.mean(z) - z_only_coefficients[1] / (2.0 * curvature))
        if abs(curvature) > np.finfo(float).eps
        else None
    )
    vertex_inside = bool(
        vertex_z_mm is not None and np.min(z) <= vertex_z_mm <= np.max(z)
    )

    source_design = np.column_stack((np.ones(tof.size), z, z**2, energy, x, y))
    source_fit = source_design @ np.linalg.lstsq(source_design, tof, rcond=None)[0]
    metrics = {
        "particles": int(tof.size),
        "linear_all_predictors_r_squared": _r_squared(tof, linear_fit),
        "quadratic_z_plus_linear_predictors_r_squared": _r_squared(
            tof, quadratic_fit
        ),
        "z_only_quadratic_r_squared": _r_squared(tof, z_only_fit),
        "source_z2_energy_xy_fit_r_squared": _r_squared(tof, source_fit),
        "z_curvature_us_per_mm2": curvature,
        "quadratic_vertex_z_mm": vertex_z_mm,
        "vertex_inside_source": vertex_inside,
        "corr_tof_initial_x": _correlation(tof, x),
        "corr_tof_initial_y": _correlation(tof, y),
        "corr_tof_initial_z": _correlation(tof, z),
        "corr_tof_initial_energy": _correlation(tof, energy),
    }

    edges = np.linspace(float(np.min(z)), float(np.max(z)), z_bins + 1)
    indices = np.searchsorted(edges, z, side="right") - 1
    indices[z == edges[-1]] = z_bins - 1
    counts = np.zeros(z_bins, dtype=int)
    means = np.full(z_bins, np.nan)
    standard_deviations_ns = np.full(z_bins, np.nan)
    for index in range(z_bins):
        selected = tof[indices == index]
        counts[index] = selected.size
        if selected.size:
            means[index] = float(np.mean(selected))
        if selected.size > 1:
            standard_deviations_ns[index] = float(np.std(selected, ddof=1) * 1.0e3)

    z_plot = np.linspace(float(np.min(z)), float(np.max(z)), 401)
    zc_plot = z_plot - np.mean(z)
    arrays = {
        "z_bin_center_mm": 0.5 * (edges[:-1] + edges[1:]),
        "z_bin_particle_count": counts,
        "z_bin_mean_tof_us": means,
        "z_bin_std_tof_ns": standard_deviations_ns,
        "z_plot_mm": z_plot,
        "z_quadratic_fit_tof_us": z_only_coefficients[0]
        + z_only_coefficients[1] * zc_plot
        + z_only_coefficients[2] * zc_plot**2,
    }
    return metrics, arrays


def compute_paired_tof_delta_source_metrics(
    delta_tof_ns: np.ndarray,
    initial_x_mm: np.ndarray,
    initial_y_mm: np.ndarray,
    initial_z_mm: np.ndarray,
    initial_energy_eV: np.ndarray,
) -> dict[str, Any]:
    """Explain a paired cross-solver TOF difference from shared source coordinates."""

    delta = np.asarray(delta_tof_ns, dtype=float).reshape(-1)
    if delta.size < 3:
        raise ValueError("delta_tof_ns requires at least three samples")
    if not np.all(np.isfinite(delta)):
        raise ValueError("delta_tof_ns contains non-finite values")
    predictors = {
        "initial_x_mm": np.asarray(initial_x_mm, dtype=float).reshape(-1),
        "initial_y_mm": np.asarray(initial_y_mm, dtype=float).reshape(-1),
        "initial_z_mm": np.asarray(initial_z_mm, dtype=float).reshape(-1),
        "initial_energy_eV": np.asarray(initial_energy_eV, dtype=float).reshape(-1),
    }
    for name, values in predictors.items():
        if values.size != delta.size:
            raise ValueError(f"{name} length differs from delta_tof_ns")
        if not np.all(np.isfinite(values)):
            raise ValueError(f"{name} contains non-finite values")

    x = predictors["initial_x_mm"]
    y = predictors["initial_y_mm"]
    z = predictors["initial_z_mm"]
    energy = predictors["initial_energy_eV"]
    xc, yc = x - np.mean(x), y - np.mean(y)
    zc, ec = z - np.mean(z), energy - np.mean(energy)

    z_linear_design = np.column_stack((np.ones(delta.size), zc))
    z_linear_coefficients = np.linalg.lstsq(
        z_linear_design, delta, rcond=None
    )[0]
    z_quadratic_design = np.column_stack((z_linear_design, zc**2))
    z_quadratic_coefficients = np.linalg.lstsq(
        z_quadratic_design, delta, rcond=None
    )[0]
    full_design = np.column_stack(
        (np.ones(delta.size), zc, zc**2, ec, xc, yc)
    )

    return {
        "particles": int(delta.size),
        "mean_delta_tof_ns": float(np.mean(delta)),
        "sample_std_delta_tof_ns": float(np.std(delta, ddof=1)),
        "corr_delta_tof_initial_z": _correlation(delta, z),
        "z_linear_r_squared": _optional_r_squared(
            delta, z_linear_design @ z_linear_coefficients
        ),
        "z_quadratic_r_squared": _optional_r_squared(
            delta, z_quadratic_design @ z_quadratic_coefficients
        ),
        "z2_energy_xy_r_squared": _optional_r_squared(
            delta,
            full_design @ np.linalg.lstsq(full_design, delta, rcond=None)[0],
        ),
        "z_linear_slope_ns_per_mm": float(z_linear_coefficients[1]),
        "z_quadratic_curvature_ns_per_mm2": float(z_quadratic_coefficients[2]),
    }


def _bootstrap_resolution_batch(
    tof_batch_us: np.ndarray,
    nominal_mass_Da: float,
    settings: AnalysisSettings,
) -> np.ndarray:
    """Vectorized canonical direct-FWHM resolution for bootstrap batches."""

    means = np.mean(tof_batch_us, axis=1, keepdims=True)
    apparent_mass = nominal_mass_Da * (tof_batch_us / means) ** 2
    sample_std = np.std(apparent_mass, axis=1, ddof=1)
    sample_range = np.ptp(apparent_mass, axis=1)
    padding = np.maximum(0.20 * sample_range, 4.0 * sample_std)
    padding = np.maximum(padding, np.finfo(float).eps)
    lower = np.min(apparent_mass, axis=1) - padding
    upper = np.max(apparent_mass, axis=1) + padding
    fractions = np.linspace(0.0, 1.0, settings.grid_points)
    grids = lower[:, None] + (upper - lower)[:, None] * fractions[None, :]
    bandwidth = (
        settings.bandwidth_multiplier
        * sample_std
        * apparent_mass.shape[1] ** (-1.0 / 5.0)
    )
    result = np.full(apparent_mass.shape[0], np.nan)
    valid = np.isfinite(bandwidth) & (bandwidth > 0)
    valid_rows = np.flatnonzero(valid)
    if valid_rows.size == 0:
        return result
    scaled = (
        grids[valid_rows, :, None] - apparent_mass[valid_rows, None, :]
    ) / bandwidth[valid_rows, None, None]
    np.square(scaled, out=scaled)
    scaled *= -0.5
    np.exp(scaled, out=scaled)
    densities = np.mean(scaled, axis=2) / (
        np.sqrt(2.0 * np.pi) * bandwidth[valid_rows, None]
    )
    for local_row, row in enumerate(valid_rows):
        try:
            width, _, _, _ = half_height_width(grids[row], densities[local_row])
        except ValueError:
            continue
        result[row] = nominal_mass_Da / width
    return result


def bootstrap_resolution_distribution(
    tof_us: np.ndarray,
    nominal_mass_Da: float,
    resamples: int = 200,
    seed: int = 20260718,
    sample_size: int | None = None,
    replace: bool = True,
    settings: AnalysisSettings | None = None,
    batch_size: int = 16,
) -> dict[str, Any]:
    """Bootstrap direct-KDE resolution with an optional matched sample size.

    ``replace=False`` is intended for acceptance-cut diagnostics.  Every cut
    in one family can then be evaluated at the same retained particle count,
    preventing the canonical N-dependent KDE bandwidth from masquerading as
    a physical peak-width change.
    """

    settings = settings or AnalysisSettings()
    sample = _as_valid_sample(tof_us, "tof_us")
    if resamples <= 0 or batch_size <= 0:
        raise ValueError("resamples and batch_size must be positive")
    if sample_size is None:
        sample_size = sample.size
    if sample_size < 3:
        raise ValueError("sample_size must be at least three")
    if not replace and sample_size > sample.size:
        raise ValueError("sample_size cannot exceed the sample without replacement")

    rng = np.random.default_rng(seed)
    resolutions = np.full(resamples, np.nan)
    for start in range(0, resamples, batch_size):
        stop = min(start + batch_size, resamples)
        count = stop - start
        if replace:
            indices = rng.integers(0, sample.size, size=(count, sample_size))
        else:
            indices = np.empty((count, sample_size), dtype=np.int64)
            for row in range(count):
                indices[row] = rng.choice(sample.size, sample_size, replace=False)
        resolutions[start:stop] = _bootstrap_resolution_batch(
            sample[indices], nominal_mass_Da, settings
        )

    finite = resolutions[np.isfinite(resolutions)]
    if finite.size < 0.95 * resamples:
        raise ValueError(
            f"Only {finite.size}/{resamples} finite bootstrap replicates were obtained"
        )
    percentiles = np.percentile(finite, [2.5, 50.0, 97.5])
    return {
        "method": (
            "canonical direct KDE FWHM; matched-size subsampling without replacement"
            if not replace
            else "canonical direct KDE FWHM bootstrap with replacement"
        ),
        "seed": int(seed),
        "resamples_requested": int(resamples),
        "resamples_valid": int(finite.size),
        "sample_size": int(sample_size),
        "replacement": bool(replace),
        "resolution_p2p5": float(percentiles[0]),
        "resolution_median": float(percentiles[1]),
        "resolution_p97p5": float(percentiles[2]),
    }


def bootstrap_resolution_difference(
    left_tof_us: np.ndarray,
    right_tof_us: np.ndarray,
    nominal_mass_Da: float,
    resamples: int = 5000,
    seed: int = 20260715,
    settings: AnalysisSettings | None = None,
    batch_size: int = 16,
    *,
    left_particle_ids: np.ndarray,
    right_particle_ids: np.ndarray,
) -> dict[str, Any]:
    """Paired bootstrap CI for absolute cross-solver R difference percentage.

    Both original ID arrays are required and must be unique, integer and in
    identical order. Callers establish common source provenance. The same row
    indices resample both TOF arrays; the right resolution remains the denominator.
    """

    settings = settings or AnalysisSettings()
    left = _as_valid_sample(left_tof_us, "left_tof_us")
    right = _as_valid_sample(right_tof_us, "right_tof_us")
    if left.size != right.size:
        raise ValueError("Paired bootstrap requires equal particle counts")
    _validate_paired_particle_ids(left_particle_ids, right_particle_ids, left.size, right.size)
    if resamples <= 0 or batch_size <= 0:
        raise ValueError("resamples and batch_size must be positive")

    rng = np.random.default_rng(seed)
    differences = np.full(resamples, np.nan)
    for start in range(0, resamples, batch_size):
        stop = min(start + batch_size, resamples)
        indices = rng.integers(0, left.size, size=(stop - start, left.size))
        left_resolution = _bootstrap_resolution_batch(left[indices], nominal_mass_Da, settings)
        right_resolution = _bootstrap_resolution_batch(
            right[indices], nominal_mass_Da, settings
        )
        differences[start:stop] = (
            np.abs(left_resolution - right_resolution) / right_resolution * 100.0
        )
    finite = differences[np.isfinite(differences)]
    if finite.size < 0.95 * resamples:
        raise ValueError(
            f"Only {finite.size}/{resamples} finite bootstrap replicates were obtained"
        )
    percentiles = np.percentile(finite, [2.5, 50.0, 97.5])
    return {
        "method": "paired particle-index bootstrap using canonical direct KDE FWHM",
        "seed": int(seed),
        "resamples_requested": int(resamples),
        "resamples_valid": int(finite.size),
        "absolute_resolution_difference_pct_p2p5": float(percentiles[0]),
        "absolute_resolution_difference_pct_median": float(percentiles[1]),
        "absolute_resolution_difference_pct_p97p5": float(percentiles[2]),
    }


def histogram_half_height_bin_span(
    values: list[float], *, unit: str,
) -> tuple[float | None, dict[str, Any]]:
    """Return the outer occupied half-height-bin span, never an interpolated FWHM.

    Preserve the auxiliary sqrt(N) histogram: disconnected qualifying bins are
    enclosed by one span. This coarse descriptive statistic has no detector
    resolution interpretation; all input observations remain in the histogram.
    """
    if any(isinstance(value, bool) or not math.isfinite(value) for value in values):
        raise ValueError("histogram samples must be finite real values")
    count = len(values)
    metadata = {
        "schema_version": 1, "method_id": "sqrt_count_histogram_half_height_bin_span_v1",
        "status": "unavailable_fewer_than_eight_samples", "sample_count": count,
        "unit": unit, "bin_count": None, "bin_width": None,
        "sample_minimum": min(values) if values else None,
        "sample_maximum": max(values) if values else None,
        "settings": {
            "minimum_sample_count": 8, "bin_count_rule": "max(8,min(128,floor(sqrt(N))))",
            "range": "sample_minimum_to_maximum", "maximum_endpoint": "last_bin",
            "threshold_fraction": 0.5,
            "span": "outer_edges_of_first_and_last_bins_at_or_above_half_maximum",
        },
        "detector_resolution_claim_allowed": False,
        "scientific_qualification": "descriptive_only",
    }
    if count < 8:
        return None, metadata
    low, high = min(values), max(values)
    bin_count = max(8, min(128, int(math.sqrt(count))))
    metadata["bin_count"] = bin_count
    if not high > low:
        metadata.update(status="zero_variance", bin_width=0.0)
        return 0.0, metadata
    width = (high - low) / bin_count
    counts = [0] * bin_count
    for value in values:
        counts[min(bin_count - 1, int((value - low) / width))] += 1
    half = max(counts) / 2.0
    occupied = [index for index, count in enumerate(counts) if count >= half]
    metadata.update(status="computed", bin_width=width)
    return width * (occupied[-1] - occupied[0] + 1), metadata



def unavailable_peak_metadata(
    sample_count: int, status: str, *, method_id: str | None = None,
    settings: dict[str, Any] | None = None,
    time_reference: dict[str, Any] | None = None,
    weights: list[float] | None = None,
) -> dict[str, Any]:
    """Describe observed inputs without inventing an unavailable peak or clock.

    None weights explicitly mean the native unit-weight source. Measured callers
    supply their canonical per-ID weights, even when no peak was requested.
    """
    if weights is None:
        weight_sum, effective_count, equal = float(sample_count), float(sample_count), True
    else:
        if len(weights) != sample_count or any(
            isinstance(value, bool) or not math.isfinite(value) or value <= 0 for value in weights
        ):
            raise ValueError("peak input weights must be positive finite values matching the observations")
        weight_sum = math.fsum(weights)
        if not math.isfinite(weight_sum):
            raise ValueError("peak input weight sum must be finite")
        equal = not weights or all(value == weights[0] for value in weights)
        scale = max(weights, default=1.0)
        scaled = [value / scale for value in weights]
        effective_count = (math.fsum(scaled)**2 / math.fsum(value*value for value in scaled)
                           if scaled else 0.0)
    return {
        "schema_version": 1, "method_id": method_id, "status": status,
        "scientific_qualification": "not_assessed", "mass_axis": None,
        "sample_count": sample_count, "weight_sum": weight_sum,
        "effective_sample_count": effective_count, "sample_sigma_ddof": 1,
        "weight_policy": ("equal_positive_relative_weights" if equal
                          else "nonuniform_positive_relative_weights__kde_unsupported"),
        "settings": settings,
        "units": {"tof": "us", "time_width": "ns", "time_density": "1/us"},
        "time_reference": time_reference or {"kind": "unspecified", "clock_qualification": "unspecified"},
    }



def peak_time_metrics(
    times_us: list[float], *, mass_th: float | None,
    analysis_contract: dict[str, Any] | None, cohort_role: str | None,
    charge_state: float | None = None,
) -> dict[str, Any]:
    """Adapt the common KDE for a complete volume cohort; never filter hits."""
    result = {
        "method_id": (analysis_contract or {}).get("method_id"),
        "status": "unavailable_missing_analysis_contract",
        "fwhm": None, "mean": mean(times_us) if times_us else None,
        "mass_resolution_t_over_2fwhm": None, "time_equivalent_resolution": None,
        "significant_time_kde_modes": None,
        "analysis_contract": analysis_contract,
    }
    result["analysis_metadata"] = unavailable_peak_metadata(len(times_us), result["status"])
    if analysis_contract is None:
        return result
    method = analysis_contract.get("method_id")
    if method != "common_gaussian_kde_time_v2":
        if cohort_role != "formal_volume":
            # A diagnostic cohort does not request KDE. Retain its declared
            # contract as provenance without interpreting an unsupported method.
            result["status"] = "unavailable_controlled_or_unclassified_cohort"
            result["analysis_metadata"]["status"] = result["status"]
            return result
        raise ValueError("unsupported peak analysis method")

    if (analysis_contract.get("resolution_definition") != "mean_tof_us/(2*direct_fwhm_tof_us)"
            or analysis_contract.get("time_basis") != "instrument_arrival_us_from_common_zero_birth"
            or set(analysis_contract["settings"]) != set(AnalysisSettings.__dataclass_fields__)):
        raise ValueError("peak analysis requires explicit settings and supported time/resolution definitions")
    settings = AnalysisSettings(**analysis_contract["settings"])
    result["settings"] = settings.to_dict()
    result["analysis_metadata"] = unavailable_peak_metadata(
        len(times_us), result["status"], method_id=method, settings=settings.to_dict(),
        time_reference={"kind": "common_zero_birth", "reference_time_us": 0.0,
                        "clock_qualification": "declared_by_analysis_contract"},
    )
    if cohort_role != "formal_volume":
        result["status"] = "unavailable_controlled_or_unclassified_cohort"
        result["analysis_metadata"]["status"] = result["status"]
        return result
    if any(not math.isfinite(value) or value <= 0 for value in times_us):
        raise ValueError("peak TOFs must be finite positive instrument arrival times")
    if len(times_us) < 3:
        result["status"] = "unavailable_fewer_than_three_hits"
        result["analysis_metadata"]["status"] = result["status"]
        return result
    if min(times_us) == max(times_us):
        result["status"] = "unavailable_zero_variance"
        result["analysis_metadata"]["status"] = result["status"]
        return result
    metrics, _ = compute_time_peak_metrics(times_us, settings)
    metadata = metrics["analysis_metadata"]
    metadata["time_reference"] = {
        "kind": "common_zero_birth", "reference_time_us": 0.0,
        "clock_qualification": "declared_by_analysis_contract",
    }
    # Legacy mass_th has conflicting historical mass/m/z names. Only the
    # frozen +1 case is numerically unambiguous; never alter solver inputs.
    compatible = (charge_state == 1 and not isinstance(charge_state, bool)
                  and mass_th is not None and math.isfinite(mass_th) and mass_th > 0)
    result.update(
        analysis_metadata=metadata,
        significant_time_kde_modes=metrics["significant_time_kde_modes"],
        species={"mass_amu": mass_th if compatible else None,
                 "charge_state": charge_state,
                 "mass_to_charge_Th": mass_th if compatible else None,
                 "source_field": "mass_th",
                 "status": ("legacy_plus_one_numerical_equivalence" if compatible
                            else "unavailable_ambiguous_legacy_mass_th")},
    )
    result.update(
        status="evaluated", fwhm=metrics["direct_fwhm_tof_ns"] / 1000.0,
        mean=metrics["mean_tof_us"],
        mass_resolution_t_over_2fwhm=metrics["time_equivalent_resolution"],
        time_equivalent_resolution=metrics["time_equivalent_resolution"],
    )
    return result
