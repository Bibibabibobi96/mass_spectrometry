"""Read transport geometry and normalize declared numerical cell spacing."""
from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any


def transport_observations(resolved: Mapping[str, Any]) -> Mapping[str, Any]:
    """Read explicit observations; the rectangular reference owns its interface layout."""
    geometry = resolved["geometry_mm"]
    if geometry["enclosure"]["model"] != "rectangular_reference_enclosure_v1":
        return geometry["observations"]
    interfaces = resolved["interfaces_mm"]
    return dict(release_plane_z_mm=interfaces["entrance"]["release_plane_z_mm"],
                handoff_plane_z_mm=interfaces["exit"]["handoff_plane_z_mm"],
                census_plane_z_mm=interfaces["exit"]["census_plane_z_mm"],
                acceptance_radius_mm=interfaces["exit"]["aperture_radius_mm"])


def transport_numerical_domain(resolved: Mapping[str, Any]) -> Mapping[str, Any]:
    """Read the numerical domain without inferring it from physical shell dimensions."""
    geometry = resolved["geometry_mm"]
    if geometry["enclosure"]["model"] != "rectangular_reference_enclosure_v1":
        return geometry["numerical_domain"]
    enclosure = geometry["enclosure"]
    return dict(radius_mm=enclosure["outer_half_width_mm"],
                z_min_mm=enclosure["vacuum_z_min_mm"], z_max_mm=enclosure["vacuum_z_max_mm"],
                working_region_radius_mm=enclosure["working_region_radius_mm"])


CELL_AXES = ("x", "y", "z")


def normalize_cell_mm_xyz(value: Any) -> dict[str, float]:
    """Return positive finite ``x/y/z`` cell spacing in millimetres.

    A scalar is the retained legacy representation and expands isotropically.
    The canonical representation is an object containing exactly ``x``, ``y``,
    and ``z``.
    """

    if isinstance(value, bool):
        raise ValueError("SIMION cell spacing must be positive finite numbers")
    if isinstance(value, (int, float)):
        scalar = float(value)
        if not math.isfinite(scalar) or scalar <= 0:
            raise ValueError("SIMION cell spacing must be positive finite numbers")
        return {axis: scalar for axis in CELL_AXES}
    if not isinstance(value, Mapping) or set(value) != set(CELL_AXES):
        raise ValueError("cell_mm_xyz must contain exactly x, y, and z")
    result: dict[str, float] = {}
    for axis in CELL_AXES:
        axis_value = value[axis]
        if isinstance(axis_value, bool) or not isinstance(axis_value, (int, float)):
            raise ValueError("SIMION cell spacing must be positive finite numbers")
        result[axis] = float(axis_value)
        if not math.isfinite(result[axis]) or result[axis] <= 0:
            raise ValueError("SIMION cell spacing must be positive finite numbers")
    return result


def normalize_simion_solver_numerics(
    numerics: Mapping[str, Any],
) -> dict[str, Any]:
    """Normalize one SIMION numerics object without retaining a scalar alias."""

    has_legacy = "cell_mm" in numerics
    has_canonical = "cell_mm_xyz" in numerics
    if has_legacy == has_canonical:
        raise ValueError(
            "SIMION numerics must define exactly one of cell_mm or cell_mm_xyz"
        )
    result = dict(numerics)
    spacing = result.pop("cell_mm") if has_legacy else result["cell_mm_xyz"]
    result["cell_mm_xyz"] = normalize_cell_mm_xyz(spacing)
    return result


def require_box_contains(bounds_mm, lower_mm, upper_mm):
    """Require a physical envelope inside validated numerical bounds in mm.

    Preserve the established 1e-9 mm boundary allowance; the body is unchanged.
    The caller owns finite, increasing numerical box validation.
    """
    if any(lower_mm[index] < bounds_mm[axis+'_min'] - 1e-9
           or upper_mm[index] > bounds_mm[axis+'_max'] + 1e-9
           for index,axis in enumerate('xyz')):
        raise ValueError('PA bounds clip a provider physical envelope')
