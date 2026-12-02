"""Direct interpolated half-height widths and explicitly Gaussian width factor.

Histogram bin spans and Gaussian proxies retain their separate scientific roles.
"""
from __future__ import annotations

import numpy as np

FWHM_FACTOR = 2.0 * np.sqrt(2.0 * np.log(2.0))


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
