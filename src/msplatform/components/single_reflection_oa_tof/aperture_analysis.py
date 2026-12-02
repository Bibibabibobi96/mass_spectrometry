"""OA aperture phase-space, cohort and recorded detector analysis policies."""
from __future__ import annotations
import re
from typing import Any
import numpy as np
from msplatform.analysis.longitudinal_fit import fit_longitudinal_polynomial

def polynomial_metrics(
    z_mm: np.ndarray, vz_mm_per_us: np.ndarray, degree: int
) -> dict[str, Any]:
    return fit_longitudinal_polynomial(z_mm, vz_mm_per_us, degree).metrics

def pre_pulse_affine_metrics(z_mm: np.ndarray, vz_mm_per_us: np.ndarray) -> dict[str, Any]:
    design = np.column_stack((np.ones(z_mm.size), z_mm))
    intercept, slope = np.linalg.lstsq(design, vz_mm_per_us, rcond=None)[0]
    residual = vz_mm_per_us - (intercept + slope * z_mm)
    total = float(np.sum((vz_mm_per_us - np.mean(vz_mm_per_us)) ** 2))
    residual_sum = float(np.sum(residual**2))
    r_squared = 1.0 if total == 0.0 and residual_sum == 0.0 else 1.0 - residual_sum / total
    linear = polynomial_metrics(z_mm, vz_mm_per_us, 1)
    quadratic = polynomial_metrics(z_mm, vz_mm_per_us, 2) if z_mm.size >= 3 else None
    cubic = polynomial_metrics(z_mm, vz_mm_per_us, 3) if z_mm.size >= 4 else None
    random_model = cubic or quadratic or linear
    return {
        "intercept_mm_per_us": float(intercept),
        "slope_per_us": float(slope),
        "k_per_us": float(slope),
        "r_squared": float(r_squared),
        "residual_rms_mm_per_us": float(np.sqrt(np.mean(residual**2))),
        "residual_max_abs_mm_per_us": float(np.max(np.abs(residual))),
        "linear_residual_sample_sigma_mm_per_us": linear["residual_sample_sigma_mm_per_us"],
        "random_residual_model_degree": random_model["degree"],
        "random_residual_sample_sigma_mm_per_us": random_model["residual_sample_sigma_mm_per_us"],
        "random_residual_rms_mm_per_us": random_model["residual_rms_mm_per_us"],
        "polynomial_diagnostics": {
            "linear": linear,
            "quadratic": quadratic,
            "cubic": cubic,
            "higher_order_residual_sigma_reduction_vs_linear_mm_per_us": {
                "quadratic": None if quadratic is None else linear["residual_sample_sigma_mm_per_us"] - quadratic["residual_sample_sigma_mm_per_us"],
                "cubic": None if cubic is None else linear["residual_sample_sigma_mm_per_us"] - cubic["residual_sample_sigma_mm_per_us"],
            },
        },
    }

def full_flight_affine_metrics(z_mm: np.ndarray, vz_mm_per_us: np.ndarray) -> dict[str, Any]:
    if z_mm.size < 2 or np.ptp(z_mm) == 0.0:
        raise ValueError("pre-pulse states do not identify an affine z-vz relation")
    design = np.column_stack((np.ones(z_mm.size), z_mm))
    intercept, slope = np.linalg.lstsq(design, vz_mm_per_us, rcond=None)[0]
    residual = vz_mm_per_us - (intercept + slope * z_mm)
    centered = vz_mm_per_us - np.mean(vz_mm_per_us)
    total = float(np.sum(centered**2))
    residual_sum = float(np.sum(residual**2))
    linear = polynomial_metrics(z_mm, vz_mm_per_us, 1)
    quadratic = polynomial_metrics(z_mm, vz_mm_per_us, 2) if z_mm.size >= 3 else None
    cubic = polynomial_metrics(z_mm, vz_mm_per_us, 3) if z_mm.size >= 4 else None
    random_model = cubic or quadratic or linear
    return {
        "intercept_mm_per_us": float(intercept),
        "slope_per_us": float(slope),
        "k_per_us": float(slope),
        "r_squared": 1.0 if total == 0.0 and residual_sum == 0.0 else float(1.0 - residual_sum / total),
        "residual_rms_mm_per_us": float(np.sqrt(np.mean(residual**2))),
        "residual_max_abs_mm_per_us": float(np.max(np.abs(residual))),
        "linear_residual_sample_sigma_mm_per_us": linear["residual_sample_sigma_mm_per_us"],
        "random_residual_model_degree": random_model["degree"],
        "random_residual_sample_sigma_mm_per_us": random_model["residual_sample_sigma_mm_per_us"],
        "random_residual_rms_mm_per_us": random_model["residual_rms_mm_per_us"],
        "polynomial_diagnostics": {
            "linear": linear,
            "quadratic": quadratic,
            "cubic": cubic,
            "higher_order_residual_sigma_reduction_vs_linear_mm_per_us": {
                "quadratic": None if quadratic is None else linear["residual_sample_sigma_mm_per_us"] - quadratic["residual_sample_sigma_mm_per_us"],
                "cubic": None if cubic is None else linear["residual_sample_sigma_mm_per_us"] - cubic["residual_sample_sigma_mm_per_us"],
            },
        },
    }

def phase_space_width_metrics(z_mm: np.ndarray, threshold_mm: float) -> dict[str, Any]:
    percentile = np.percentile(z_mm, [0, 1, 5, 50, 95, 99, 100])
    full_range = float(percentile[6] - percentile[0])
    p01_p99_range = float(percentile[5] - percentile[1])
    return {
        "coordinate": "z_mm",
        "percentiles_mm": {
            "p00": float(percentile[0]), "p01": float(percentile[1]),
            "p05": float(percentile[2]), "p50": float(percentile[3]),
            "p95": float(percentile[4]), "p99": float(percentile[5]), "p100": float(percentile[6]),
        },
        "full_range_mm": full_range,
        "p01_p99_range_mm": p01_p99_range,
        "exceeds_4mm_full_range": full_range > threshold_mm,
        "exceeds_4mm_p01_p99_range": p01_p99_range > threshold_mm,
        "threshold_mm": threshold_mm,
    }

def full_cohort_losses(census: dict[str, Any], mother_count: int) -> dict[str, int]:
    """Return checkpoint-interval losses, not a terminal loss taxonomy."""
    required = ("launched", "accelerator_grid1_forward", "accelerator_intermediate2_forward", "local_accelerator_exit", "detector_crossing")
    counts = {name: int(census[name]) for name in required}
    if counts["launched"] != mother_count:
        raise ValueError("run does not preserve the full N=5000 mother cohort")
    ordered = [counts[name] for name in required]
    if any(value < 0 for value in ordered) or any(right > left for left, right in zip(ordered, ordered[1:])):
        raise ValueError("full-flight checkpoint census is not monotonic")
    return {
        "before_grid1": counts["launched"] - counts["accelerator_grid1_forward"],
        "between_grid1_and_grid2": counts["accelerator_grid1_forward"] - counts["accelerator_intermediate2_forward"],
        "between_grid2_and_exit": counts["accelerator_intermediate2_forward"] - counts["local_accelerator_exit"],
        "after_accelerator_before_detector": counts["local_accelerator_exit"] - counts["detector_crossing"],
    }

def terminal_taxonomy(
    summary: dict[str, Any], census: dict[str, Any], mother_ids: set[int],
) -> dict[str, Any]:
    """Verify one exhaustive, per-instance terminal outcome for every mother ID."""

    taxonomy = summary.get("terminal_taxonomy")
    if not isinstance(taxonomy, dict):
        raise ValueError("full-flight summary lacks terminal taxonomy")
    mother_count = len(mother_ids)
    if (
        taxonomy.get("role") != "rf_oatof_full_flight_terminal_taxonomy"
        or taxonomy.get("classification_is_mutually_exclusive_and_exhaustive") is not True
        or taxonomy.get("mother_cohort_count") != mother_count
        or taxonomy.get("terminal_outcome_count") != mother_count
    ):
        raise ValueError("full-flight terminal taxonomy is not exhaustive and exclusive")
    category_counts = taxonomy.get("category_counts")
    outcomes = taxonomy.get("particle_outcomes")
    if not isinstance(category_counts, dict) or not isinstance(outcomes, list):
        raise ValueError("full-flight terminal taxonomy is incomplete")
    if len(outcomes) != mother_count:
        raise ValueError("full-flight terminal taxonomy outcome count differs")
    ids: set[int] = set()
    observed_counts: dict[str, int] = {}
    for outcome in outcomes:
        if not isinstance(outcome, dict):
            raise ValueError("full-flight terminal taxonomy outcome is invalid")
        particle_id, category = outcome.get("particle_id"), outcome.get("category")
        if not isinstance(particle_id, int) or particle_id < 1 or particle_id in ids:
            raise ValueError("full-flight terminal taxonomy particle identities differ")
        if not isinstance(category, str):
            raise ValueError("full-flight terminal taxonomy category is invalid")
        if category == "detector_crossing":
            if outcome.get("terminal_event") != "detector_crossing":
                raise ValueError("detector terminal taxonomy event differs")
        else:
            match = re.fullmatch(r"non_detector_splat_instance_([1-9][0-9]*)", category)
            if match is None or outcome.get("terminal_event") != "non_detector_splat" or outcome.get("instance_id") != int(match.group(1)):
                raise ValueError("non-detector terminal taxonomy instance differs")
        ids.add(particle_id)
        observed_counts[category] = observed_counts.get(category, 0) + 1
    if ids != mother_ids:
        raise ValueError("full-flight terminal taxonomy does not close the mother cohort")
    if (
        any(not isinstance(count, int) or count < 0 for count in category_counts.values())
        or category_counts != observed_counts
        or sum(category_counts.values()) != mother_count
        or int(category_counts.get("detector_crossing", 0)) != int(census["detector_crossing"])
    ):
        raise ValueError("full-flight terminal taxonomy counts differ")
    return taxonomy

def detector_peak_metrics(summary: dict[str, Any]) -> dict[str, Any]:
    peak = summary.get("pulse_effective_peak")
    bootstrap = summary.get("full_pulse_eligible_bootstrap")
    if peak is None:
        return {"status": "NOT_COMPUTED", "reason": (bootstrap or {}).get("reason", "no_detector_peak")}
    if not isinstance(peak, dict) or not isinstance(bootstrap, dict):
        raise ValueError("full-flight summary lacks peak or bootstrap contract")
    keys = ("mean_tof_us", "direct_fwhm_tof_ns", "mass_resolution", "direct_fwhm_mass_Da", "significant_kde_modes", "tail_fraction_outside_3sigma", "tof_skewness", "tof_excess_kurtosis")
    if any(key not in peak for key in keys):
        raise ValueError("full-flight peak contract is incomplete")
    return {"status": "COMPUTED", "all_detector_hits_only": True, "metrics": {key: peak[key] for key in keys}, "bootstrap": bootstrap}
