"""Population slope optics for explicit beams travelling in the negative-z direction."""
from __future__ import annotations

import math

import numpy as np

from msplatform.analysis.population_moments import population_pair_moments


def linear_optics(rows: list[dict]) -> list[dict]:
    """Population slope emittance and centered ideal thin-lens decomposition.

    s increases along -z; x'=vx/(-vz), not a projected arctan angle.
    The thin-lens map x' -> x'-k(x-mean(x)) preserves this RMS emittance.
    """
    result = []
    for axis in "xy":
        x = np.array([r[f"{axis}_mm"] for r in rows], float)
        slope = np.array([r[f"v{axis}_mm_us"] / -r["vz_mm_us"] for r in rows], float)
        moments = population_pair_moments(x, slope)
        variance_x, variance_s = moments["variance_first"], moments["variance_second"]
        covariance = moments["covariance"]
        k = covariance / variance_x if variance_x else None
        waist = -covariance / variance_s if variance_s else None
        epsilon = math.sqrt(max(0., variance_x*variance_s-covariance**2)) if rows else None
        residual = math.sqrt(max(0., variance_s-covariance**2/variance_x)) if variance_x else None
        angle = np.arctan(slope)
        angle_moments = population_pair_moments(x, angle)
        angle_k = angle_moments["covariance"]/variance_x if variance_x else None
        result.append(dict(axis=axis, count=len(rows), sigma_position_mm=float(np.std(x)) if rows else None,
                           sigma_slope=float(np.std(slope)) if rows else None,
                           sigma_projected_angle_rad=float(np.std(angle)) if rows else None,
                           correlation_position_projected_angle=angle_moments["correlation"],
                           projected_angle_regression_residual_rad=math.sqrt(max(0., angle_moments["variance_second"]-angle_moments["covariance"]**2/variance_x)) if variance_x else None,
                           covariance_position_slope_mm=covariance, correlation_position_slope=moments["correlation"],
                           thin_lens_best_k_per_mm=k, residual_slope_lower_bound=residual,
                           thin_lens_angle_regression_rad_per_mm=angle_k,
                           rms_emittance_mm=epsilon, unconstrained_waist_distance_mm=waist,
                           unconstrained_waist_sigma_mm=epsilon/math.sqrt(variance_s) if variance_s else None,
                           interpretation="Centered ideal linear lens, slope coordinates; zero correlation is a waist at this lens plane. Emittance limits simultaneous spot/angular compression, not a prohibition on decorrelation. No voltage realization or cooling claim."))
    return result
