"""Detector-blind control scores from pooled source covariance and gradients."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import numpy as np

from .real_field_sensitivity import STATE_NAMES


def pooled_source_covariance(bins: Sequence[Mapping]) -> np.ndarray:
    """Preserve the sample-count-weighted conditional covariance estimand."""
    if not bins:
        raise ValueError("source covariance bins are missing")
    covariance = np.zeros((len(STATE_NAMES), len(STATE_NAMES)), dtype=float)
    total = 0
    for item in bins:
        count = item.get("sample_count")
        matrix = np.asarray(item.get("covariance"), dtype=float)
        if type(count) is not int or count < 1 or matrix.shape != covariance.shape or not np.isfinite(matrix).all():
            raise ValueError("source covariance bin is invalid")
        covariance += count * matrix
        total += count
    covariance /= total
    if not np.allclose(covariance, covariance.T, rtol=0.0, atol=1e-10):
        raise ValueError("pooled source covariance is not symmetric")
    eigenvalues = np.linalg.eigvalsh(covariance)
    if float(eigenvalues.min()) < -1e-8 * max(1.0, float(np.max(np.abs(eigenvalues)))):
        raise ValueError("pooled source covariance is not positive semidefinite")
    return covariance


def select_field_controls(*, covariance_bins, state_scale, gradients, alternative_ids):
    """Return both original objectives on the same ordered set, without approval."""
    covariance = pooled_source_covariance(covariance_bins)
    scale = np.asarray(state_scale, dtype=float)
    if scale.shape != (len(STATE_NAMES),) or not np.isfinite(scale).all() or np.any(scale <= 0.0):
        raise ValueError("state_scale must contain six positive finite values")
    if (len(alternative_ids) < 2 or len(set(alternative_ids)) != len(alternative_ids)
            or any(not isinstance(value, str) or not value.strip() for value in alternative_ids)):
        raise ValueError("control alternative IDs must be unique and nonempty")
    if [row.get("alternative_id") for row in gradients] != list(alternative_ids):
        raise ValueError("sensitivity alternatives differ from the frozen common pool")
    scores = []
    for row in gradients:
        gradient = np.asarray(row.get("time_gradient_us_per_state"), dtype=float)
        if gradient.shape != scale.shape or not np.isfinite(gradient).all():
            raise ValueError("time gradient must contain six finite values")
        scores.append(dict(
            alternative_id=row["alternative_id"],
            time_gradient_us_per_state=gradient.tolist(),
            unweighted_score=float(np.dot(gradient * scale, gradient * scale)),
            source_whitened_score=float(gradient @ covariance @ gradient),
        ))
    return dict(
        rows=scores,
        unweighted_selection=min(scores, key=lambda row: (row["unweighted_score"], row["alternative_id"]))["alternative_id"],
        source_whitened_selection=min(scores, key=lambda row: (row["source_whitened_score"], row["alternative_id"]))["alternative_id"],
    )
