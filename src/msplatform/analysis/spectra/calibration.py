"""Affine centroid calibration in sqrt(m/z), independent of recorded-file I/O."""
from __future__ import annotations

from typing import Any
import numpy as np


def fit_calibration(mean_tof_us: np.ndarray, mz: np.ndarray) -> dict[str, Any]:
    """Fit sqrt(m/z)=a*t+b by unweighted least squares in sqrt(m/z).

    Inputs are species mean TOFs in us and nominal m/z in Th. Residuals are
    evaluated at those same centroids; ``time_offset_us`` is the fitted zero
    intercept, not an independently measured pulse epoch.
    """

    tof, target = np.asarray(mean_tof_us), np.asarray(mz)
    if tof.ndim != 1 or target.ndim != 1 or tof.size < 3 or tof.size != target.size:
        raise ValueError("Calibration requires equal 1D arrays with at least three points")
    if any(values.dtype.kind not in "iuf" for values in (tof, target)):
        raise ValueError("Calibration inputs must be real numeric values")
    tof, target = tof.astype(float), target.astype(float)
    if any(not np.isfinite(values).all() or np.any(values <= 0) for values in (tof, target)):
        raise ValueError("Calibration TOF and m/z inputs must be finite and positive")
    try:
        with np.errstate(over="raise", invalid="raise", divide="raise"):
            # Use polyfit's existing default rcond/rank policy; no new tolerance
            # or alternative fit changes the established full-rank coefficients.
            coefficients, _, rank, _, _ = np.polyfit(tof, np.sqrt(target), 1, full=True)
            if rank != 2:
                raise ValueError("Calibration is not identifiable: centroid TOF design has deficient rank")
            slope, intercept = coefficients
            if not np.isfinite(coefficients).all() or slope == 0:
                raise ValueError("Calibration coefficients must be finite with nonzero slope")
            fitted_mz = (slope * tof + intercept) ** 2
            residual = fitted_mz - target
            time_offset_us = float(-intercept / slope)
            residual_rms_mz = float(np.sqrt(np.mean(residual**2)))
    except (FloatingPointError, np.linalg.LinAlgError) as exc:
        raise ValueError("Calibration fit cannot produce finite numerical results") from exc
    if not all(np.isfinite(value).all() for value in (fitted_mz, residual, time_offset_us, residual_rms_mz)):
        raise ValueError("Calibration fit cannot produce finite numerical results")
    return {
        "slope_sqrt_mz_per_us": float(slope),
        "intercept_sqrt_mz": float(intercept),
        "time_offset_us": time_offset_us,
        "fitted_mz": fitted_mz,
        "residual_mz": residual,
        "residual_rms_mz": residual_rms_mz,
        "residual_max_abs_mz": float(np.max(np.abs(residual))),
    }
