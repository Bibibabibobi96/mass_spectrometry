"""MR response authority, fine-domain extension and frozen TE1 references."""
from __future__ import annotations

import copy
import math
from decimal import Decimal
from typing import Any
from pathlib import Path
import json

from .voltage_authority import PS_GROUPS, resolve_voltage_authority
from msplatform.contracts.machine_contracts import ModelContractError
from msplatform.contracts.native_grid import _grid_shape
from .operating_authority import vector as _finite_vector

RESPONSE_NORMALIZATION_V = 10000.0
TE1_AXIS = "te1"


def _finite(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError("finite numeric assembly input required")
    return float(value)


def _te1_excitation(basis: dict[str, Any]) -> list[float]:
    """Return the five physical mirror voltages of one normalized TE1 direction."""
    direction = basis.get("direction_v_per_coordinate")
    if (
        basis.get("axis") != TE1_AXIS
        or basis.get("normalization_v") != RESPONSE_NORMALIZATION_V
        or not isinstance(direction, list)
        or len(direction) != 4
        or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in direction)
        or max(abs(v) for v in direction) == 0
    ):
        raise ValueError("TE1 response requires a finite nonzero direction and 10000 V normalization")
    magnitude = max(abs(v) for v in direction)
    return [0.0, *[RESPONSE_NORMALIZATION_V * (v / magnitude) for v in direction]]


def _pure_axis_authority(source: dict[str, Any], axis: str) -> dict[str, Any]:
    """Keep frozen bodies/assembly while prescribing one normalized excitation."""
    result = copy.deepcopy(source)
    result["analyzer_electrode_voltages_v"] = [0.0] * 20
    for component in result["component_voltages_v"]:
        component["voltage_v"] = 0.0
    for physical_id in PS_GROUPS[axis]:
        result["analyzer_electrode_voltages_v"][physical_id - 1] = RESPONSE_NORMALIZATION_V
    return result


def _response_authority(source: dict[str, Any], basis: dict[str, Any]) -> dict[str, Any]:
    """Prescribe only the declared pure P/S axis or paired TE1 mirror direction."""
    if basis.get("axis") != TE1_AXIS:
        return _pure_axis_authority(source, basis["axis"])
    excitation = _te1_excitation(basis)
    if basis.get("physical_electrode_ids") != [i + 1 for i, v in enumerate(excitation * 2) if v != 0]:
        raise ValueError("TE1 response physical electrode grouping differs")
    result = copy.deepcopy(source)
    result["analyzer_electrode_voltages_v"] = excitation * 2 + [0.0] * 10
    for component in result["component_voltages_v"]:
        component["voltage_v"] = 0.0
    return result


def _te1_basis_metadata(reference_path: Path) -> dict[str, Any]:
    """Freeze the existing TE1 reference direction; this is not a working voltage."""

    _, coordinate, _, delta = _te1_reference(reference_path)
    basis = {
        "axis": TE1_AXIS,
        "normalization_v": RESPONSE_NORMALIZATION_V,
        "direction_v_per_coordinate": [v / coordinate for v in delta],
    }
    excitation = _te1_excitation(basis)
    basis.update(
        physical_electrode_ids=[i + 1 for i, v in enumerate(excitation * 2) if v != 0],
        excitation_semantics="pure normalized TE1 direction; all other analyzer/component potentials zero",
        combination_semantics="base PA plus physical mirror increment / normalized direction times this PA",
    )
    return basis


def compile_response_coefficients(
    base_authority: dict[str, Any],
    target_voltages_v: dict[str, float],
    available_axes: list[str],
    *,
    mirror_voltages_v: list[float] | None = None,
    te1_basis: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Plan pure-basis increments; no field I/O, solve, or trajectory prediction."""
    if (
        set(target_voltages_v) != set(PS_GROUPS)
        or any(
            isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v)
            for v in target_voltages_v.values()
        )
        or len(available_axes) != len(set(available_axes))
        or not set(available_axes) <= set(PS_GROUPS) | {TE1_AXIS}
        or (TE1_AXIS in available_axes) != (te1_basis is not None)
    ):
        raise ValueError("response coefficients require finite complete P/S targets and unique available axes")
    values = base_authority["analyzer_electrode_voltages_v"]
    coefficients = {}
    for axis, ids in PS_GROUPS.items():
        anchor = values[ids[0] - 1]
        if any(values[i - 1] != anchor for i in ids):
            raise ValueError("baseline P/S group does not have one voltage")
        delta = target_voltages_v[axis] - anchor
        if axis not in available_axes and delta != 0:
            raise ValueError("target changes an axis without a pure response")
        if axis in available_axes:
            coefficient = delta / RESPONSE_NORMALIZATION_V
            if not math.isfinite(coefficient):
                raise ValueError("response coefficient is nonfinite")
            coefficients[axis] = coefficient
    target = resolve_voltage_authority(base_authority, target_voltages_v, mirror_voltages_v=mirror_voltages_v)
    if te1_basis is not None:
        excitation = _te1_excitation(te1_basis)
        if values[:10] != values[:5] * 2:
            raise ValueError("TE1 baseline requires equal paired mirror voltages")
        delta = [b - a for a, b in zip(values[:5], target["analyzer_electrode_voltages_v"][:5], strict=True)]
        index = max(range(5), key=lambda i: abs(excitation[i]))
        coefficient = delta[index] / excitation[index]
        # Same absolute voltage reconstruction tolerance as mirror authority;
        # compare actual vectors, never apply an absolute coordinate to an offset.
        if not math.isfinite(coefficient) or any(
            not math.isclose(change, coefficient * voltage, rel_tol=0.0, abs_tol=1e-9)
            for change, voltage in zip(delta, excitation, strict=True)
        ):
            raise ValueError("target mirror increment is incompatible with the frozen TE1 direction")
        coefficients[TE1_AXIS] = coefficient
    return {"target_authority": target, "coefficients": coefficients, "normalization_v": RESPONSE_NORMALIZATION_V}


def extend_fine_z_domain(grid: dict, active: list, update: dict, parent_grid: dict) -> tuple[dict, list]:
    """Derive one lower-z extension without changing any other numerical coordinate."""
    if not isinstance(update, dict) or set(update) != {"solve_z_min_mm", "active_z_min_mm"}:
        raise ValueError("IP fine extension requires only solve_z_min_mm and active_z_min_mm")
    lower, route = (_finite(update[key]) for key in ("solve_z_min_mm", "active_z_min_mm"))
    old_lower = grid["origin_mm"][2]
    if not lower < old_lower or not route < active[2][0] or not lower < route:
        raise ValueError("IP fine extension must extend both lower-z bounds downward with a halo")
    result = copy.deepcopy(grid)
    steps = (old_lower - lower) / grid["pitch_mm"][2]
    if not math.isclose(steps, round(steps), abs_tol=1e-8, rel_tol=0):
        raise ValueError("IP fine extension must align with its unchanged z pitch")
    result["origin_mm"][2] = lower
    result["dimensions"][2] += round(steps)
    coverage = copy.deepcopy(active)
    coverage[2][0] = route
    if (lower < parent_grid["origin_mm"][2]
            or route - lower < grid["pitch_mm"][2]):
        raise ValueError("IP fine extension exceeds its unchanged parent or lacks a gradient halo")
    return result, coverage


def _te1_reference(path: Path) -> tuple[dict[str, Any], float, list[float], list[float]]:
    """Read and validate one schema-1 TE1 mirror variation."""
    reference = json.loads(path.read_text(encoding="utf-8-sig"))
    if (
        reference.get("schema_version") != 1
        or reference.get("role") != "mrtof_terminal_time_mirror_voltage_variation"
        or reference.get("status") != "screening_candidate_materialized"
        or reference.get("qualification") != "diagnostic_only__complete_3d_detector_response_pending"
        or reference.get("mode") != "TE1"
    ):
        raise ModelContractError("reference must be one schema-1 TE1 variation")
    try:
        coordinate = float(reference["coordinate"])
    except (KeyError, TypeError, ValueError) as error:
        raise ModelContractError("reference TE1 coordinate is invalid") from error
    if not math.isfinite(coordinate) or coordinate == 0.0:
        raise ModelContractError("reference TE1 coordinate must be finite and nonzero")
    base = _finite_vector(reference.get("base_mirror_voltages_v"), 5, "base voltages")
    target = _finite_vector(reference.get("target_mirror_voltages_v"), 5, "target voltages")
    delta = _finite_vector(reference.get("voltage_delta_v"), 4, "voltage delta")
    if base[0] != 0.0 or target[0] != 0.0:
        raise ModelContractError("mirror ground voltage must remain zero")
    if any(
        not math.isclose(target[index + 1] - base[index + 1], delta[index], rel_tol=0.0, abs_tol=1e-9)
        for index in range(4)
    ):
        raise ModelContractError("reference TE1 variation delta is inconsistent")
    return reference, coordinate, base, delta


def check_mirror_parent_bounds(geometry: dict[str, Any], bounds: list[float]) -> None:
    """The x-mirrored parent must contain every changed mirror conductor AABB."""
    for key in ("mirror_electrodes", "mirror_ground_shields", "mirror_e_closures"):
        for solid in geometry[key]:
            box = solid["box"]
            if (
                len(box) != 6
                or not all(math.isfinite(v) for v in box)
                or max(abs(box[0]), abs(box[3])) > bounds[3]
                or any(box[a] < bounds[a] or box[a + 3] > bounds[a + 3] for a in (1, 2))
            ):
                raise ValueError("new mirror conductor lies outside the grounded parent grid")


def _section_z(solid: dict[str, Any], y_mm: float) -> tuple[float, float] | None:
    polygon = solid.get("polygon_yz_mm")
    if polygon is None:
        box = solid["box"]
        return (box[2], box[5]) if box[1] <= y_mm <= box[4] else None
    crossings = []
    for (y0, z0), (y1, z1) in zip(polygon, polygon[1:] + polygon[:1], strict=True):
        if y0 == y_mm:
            crossings.append(z0)
        if min(y0, y1) < y_mm < max(y0, y1):
            crossings.append(z0 + (z1 - z0) * (y_mm - y0) / (y1 - y0))
    return (min(crossings), max(crossings)) if len(crossings) >= 2 else None


def _solid_aabb(solid: dict[str, Any]) -> list[float]:
    if "box" in solid:
        return solid["box"]
    x0, x1 = solid["x"]
    polygon = solid.get("outer_polygon_yz_mm", solid.get("polygon_yz_mm"))
    points = polygon + solid.get("terminal_polygon_yz_mm", [])
    ys, zs = zip(*points, strict=True)
    return [x0, min(ys), min(zs), x1, max(ys), max(zs)]


def plan_five_region_mirror_grid(
    geometry: dict[str, Any], parent_box_mm: list[float], *, margin_mm: float,
    parent_pitch_mm: list[float], local_pitches_mm: list[list[float]], phase_y_mm: float = 0.0,
    turn_bands_mm: tuple[tuple[float, float], tuple[float, float]] | None = None,
) -> dict[str, Any]:
    """Project five local windows on the resolved geometry and requested meshes.

    Pitches follow native selection order (positive turn through negative turn).
    Supplied turning bands come from the previous sampled field, not the geometry.
    """
    pitches = local_pitches_mm[::-1]
    if len(pitches) != 5 or any(len(pitch) != 3 or any(_finite(v) <= 0 for v in pitch)
                                for pitch in (parent_pitch_mm, *pitches)):
        raise ValueError("five-region pitches require three positive spacings in mm")
    if _finite(margin_mm) <= 0:
        raise ValueError("five-region margin must be positive")
    if (len(parent_box_mm) != 6 or parent_box_mm[0] != 0
            or any(_finite(parent_box_mm[i + 3]) <= _finite(parent_box_mm[i]) for i in range(3))):
        raise ValueError("five-region parent must be an aligned x-symmetric grid")
    _grid_shape(parent_box_mm, parent_pitch_mm)
    phase_y_mm = _finite(phase_y_mm)
    dec = lambda value: Decimal(str(value))

    def lattice(value, axis, spacing, rounder):
        origin, pitch = dec(parent_box_mm[axis]), dec(spacing[axis])
        return float(origin + pitch * rounder((dec(value) - origin) / pitch))

    def nearest(value, spacing):
        return lattice(value, 2, spacing, lambda ratio: math.floor(ratio + Decimal("0.5")))

    def validate_box(box, spacing):
        if any(box[i] < parent_box_mm[i] or box[i + 3] > parent_box_mm[i + 3] for i in range(3)):
            raise ValueError("five-region solve box extends beyond its parent")
        if min(_grid_shape(box, spacing)) < 3:
            raise ValueError("five-region solve box has no room for interpolation support")
        return box

    def solve_box(boxes, half_x, spacing):
        raw = [0., min(b[1] for b in boxes) - margin_mm, min(b[2] for b in boxes) - margin_mm,
               half_x, max(b[4] for b in boxes) + margin_mm, max(b[5] for b in boxes) + margin_mm]
        return validate_box([lattice(v, i % 3, spacing, math.floor if i < 3 else math.ceil)
                             for i, v in enumerate(raw)], spacing)

    mirror_roles = ("mirror_electrodes", "mirror_ground_shields", "mirror_e_closures")
    central = [*geometry["central_ground_electrodes"], *geometry["stripe_electrodes"],
               *geometry["prism_ground_shields"],
               *(p for prism in geometry["prism_electrodes"] for p in prism["parts"])]
    central_bounds = [_solid_aabb(s) for s in central]
    central_box = solve_box(central_bounds, max(max(abs(b[0]), abs(b[3])) for b in central_bounds) + margin_mm,
                            pitches[2])
    half_x = max(abs(geometry["mirror_slot"][0]), abs(geometry["mirror_slot"][3])) + margin_mm
    ground_z = [z for s in geometry["central_ground_electrodes"] if (z := _section_z(s, phase_y_mm))]
    stripe_z = [z for s in geometry["stripe_electrodes"] if (z := _section_z(s, phase_y_mm))]
    if not ground_z or not stripe_z:
        raise ValueError("five-region phase plane must cross central ground and Stripe bodies")

    def side(sign, turn_pitch, bridge_pitch):
        def reflect(interval):
            return interval if sign > 0 else (-interval[1], -interval[0])

        mirrors = [s for role in mirror_roles for s in geometry[role] if reflect((s["box"][2], s["box"][5]))[0] > 0]
        if not mirrors:
            raise ValueError("five-region layout has no resolved mirror on one side")
        solids = [s["box"] for s in mirrors]
        mirror_box = solve_box(solids, half_x, turn_pitch)
        ground = max(reflect(z)[1] for z in ground_z)
        stripe_limits = [reflect(z)[0] for z in stripe_z if reflect(z)[0] > 0]
        if not stripe_limits:
            raise ValueError("five-region layout has no resolved Stripe on one side")
        stripe = min(stripe_limits)
        sections = sorted(reflect(z) for s in geometry["mirror_electrodes"]
                          if s in mirrors and (z := _section_z(s, phase_y_mm)))
        if len(sections) != 5:
            raise ValueError("five-region phase plane must cross five mirror electrodes per side")
        limits = []
        for lower, upper in ((ground, stripe), (sections[0][1], sections[1][0])):
            midpoint = (lower + upper) / 2.0
            coarse_node = nearest(midpoint, parent_pitch_mm)
            target = coarse_node if lower < coarse_node < upper else midpoint
            node = nearest(sign * target, bridge_pitch)
            if not lower < node * sign < upper:
                node = nearest(sign * midpoint, bridge_pitch)
            if not lower < node * sign < upper:
                raise ValueError("five-region grid has no interior bridge node in a resolved gap")
            limits.append(node)
        bridge_box = solve_box(solids, half_x, bridge_pitch)
        bridge_box[2], bridge_box[5] = sorted(limits)
        return mirror_box, validate_box(bridge_box, bridge_pitch)

    negative, negative_bridge = side(-1, pitches[0], pitches[1])
    positive, positive_bridge = side(1, pitches[4], pitches[3])
    boxes = [negative, negative_bridge, central_box, positive_bridge, positive]
    overlaps = [(max(a[2], b[2]), min(a[5], b[5]))
                for a, b in zip(boxes[:-1], boxes[1:], strict=True)]
    # The historical interfaces are mirrored about z=0. Check that the
    # actual negative-side geometry also has room for those interfaces.
    positive_cuts = [nearest((lo + hi) / 2.0, parent_pitch_mm) for lo, hi in overlaps[2:]]
    cuts = [-positive_cuts[1], -positive_cuts[0], *positive_cuts]
    first, last = negative[2] + 2 * pitches[0][2], positive[5] - 2 * pitches[4][2]
    if turn_bands_mm is not None:
        (left_min, left_max), (right_min, right_max) = (tuple(map(_finite, band)) for band in turn_bands_mm)
        if not first <= left_min <= left_max < 0 < right_min <= right_max <= last:
            raise ValueError("sampled turns extend beyond the usable outer mirror windows")
    for i, (low, high) in enumerate(overlaps):
        midpoint = (low + high) / 2.0
        support = max(pitches[i][2], pitches[i + 1][2])
        low, high = low + support, high - support
        if turn_bands_mm is not None and i == 0:
            low = max(low, left_max)
        if turn_bands_mm is not None and i == 3:
            high = min(high, right_min)
        if not low < high:
            raise ValueError("five-region handoff lacks interpolation support or cannot cover the sampled turns")
        if not low < cuts[i] < high:
            cuts[i] = midpoint if low < midpoint < high else (low + high) / 2.0
    endpoints = [first, *cuts, last]
    if any(a >= b for a, b in zip(endpoints[:-1], endpoints[1:], strict=True)):
        raise ValueError("five-region handoffs must be ordered from negative to positive z")
    labels = ("mirror_turn_negative", "stripe_mirror_bridge_negative", "central_transport",
              "stripe_mirror_bridge_positive", "mirror_turn_positive")
    # Inclusive first-match ownership: the higher-z window wins a shared endpoint.
    windows = [
        dict(name=name, box_mm=box, pitch_mm=list(spacing), parent_label="parent",
             active_box_mm=[[-box[3] + 2 * spacing[0], box[3] - 2 * spacing[0]],
                            [box[1] + 2 * spacing[1], box[4] - 2 * spacing[1]], [low, high]])
        for name, box, spacing, low, high in zip(labels[::-1], boxes[::-1], local_pitches_mm,
                                                endpoints[-2::-1], endpoints[:0:-1], strict=True)
    ]
    return dict(parent=dict(box_mm=list(parent_box_mm), pitch_mm=list(parent_pitch_mm)), windows=windows)
