"""MR sampled-axis potential, first-turn period and normalized-slope mathematics."""
from __future__ import annotations

import math
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

import numpy as np
from scipy.integrate import quad_vec
from scipy.interpolate import CubicSpline, PPoly
from scipy.optimize import least_squares, root as scipy_root

from msplatform.contracts.machine_contracts import ModelContractError


GROUPS = ("mirror_B", "mirror_C", "mirror_D", "mirror_E")


@dataclass(frozen=True)
class AxisResponseBasis:
    z_mm: np.ndarray
    response_v: np.ndarray
    normalization_v: float

    def potential(self, voltages_v: Sequence[float]) -> CubicSpline:
        values = np.asarray(tuple(float(value) for value in voltages_v), dtype=float)
        if values.shape != (4,) or not np.all(np.isfinite(values)):
            raise ModelContractError("real-field mirror model needs finite B--E voltages")
        samples = self.response_v @ (values / self.normalization_v)
        interpolator = CubicSpline(self.z_mm, samples, extrapolate=False)
        zero = float(interpolator(0.0))
        return CubicSpline(self.z_mm, samples - zero, extrapolate=False)


@dataclass(frozen=True)
class AxisFieldResponseBasis:
    """Axis potential reconstructed consistently from linearly interpolated Ez.

    The sampled L1 field model linearly interpolates each electric-field
    response between adjacent native 0.5-mm nodes.  Integrating that linear
    field exactly gives a piecewise-quadratic potential, represented here as
    a ``PPoly``.  This keeps the L0 period calculation on the same axial field
    representation as the sampled-field L1 trajectory instead of introducing
    a second cubic-spline potential between identical PA nodes.
    """

    z_mm: np.ndarray
    ez_response_v_per_mm: np.ndarray
    normalization_v: float

    def __post_init__(self) -> None:
        z = np.asarray(self.z_mm, dtype=float)
        response = np.asarray(self.ez_response_v_per_mm, dtype=float)
        if (
            z.ndim != 1
            or len(z) < 3
            or not np.all(np.isfinite(z))
            or not np.all(np.diff(z) > 0.0)
            or response.shape != (len(z), len(GROUPS))
            or not np.all(np.isfinite(response))
            or not math.isfinite(float(self.normalization_v))
            or float(self.normalization_v) <= 0.0
            or np.count_nonzero(z == 0.0) != 1
        ):
            raise ModelContractError("axis field response basis is invalid")

    def potential(self, voltages_v: Sequence[float]) -> PPoly:
        values = np.asarray(tuple(float(value) for value in voltages_v), dtype=float)
        if values.shape != (len(GROUPS),) or not np.all(np.isfinite(values)):
            raise ModelContractError("real-field mirror model needs finite B--E voltages")
        z = np.asarray(self.z_mm, dtype=float)
        ez = np.asarray(self.ez_response_v_per_mm, dtype=float) @ (
            values / float(self.normalization_v)
        )
        potential_nodes = np.zeros_like(z)
        zero_index = int(np.flatnonzero(z == 0.0)[0])
        for index in range(zero_index + 1, len(z)):
            step = z[index] - z[index - 1]
            potential_nodes[index] = potential_nodes[index - 1] - 0.5 * (
                ez[index - 1] + ez[index]
            ) * step
        for index in range(zero_index - 1, -1, -1):
            step = z[index + 1] - z[index]
            potential_nodes[index] = potential_nodes[index + 1] + 0.5 * (
                ez[index + 1] + ez[index]
            ) * step
        steps = np.diff(z)
        coefficients = np.vstack((
            -0.5 * np.diff(ez) / steps,
            -ez[:-1],
            potential_nodes[:-1],
        ))
        return PPoly(coefficients, z, extrapolate=False)


AxisBasis = AxisResponseBasis | AxisFieldResponseBasis



def _first_turn(interpolator: CubicSpline | PPoly, energy: float, direction: int, z_limit: float) -> float:
    roots = np.asarray(
        interpolator.solve(y=float(energy), discontinuity=False, extrapolate=False),
        dtype=float,
    )
    if direction > 0:
        candidates = roots[(roots > 0.0) & (roots <= z_limit)]
    else:
        candidates = roots[(roots < 0.0) & (roots >= z_limit)]
    if len(candidates):
        return float(candidates[np.argmin(np.abs(candidates))])
    raise ModelContractError("real-field voltage trial has no retained first mirror turn")


def first_mirror_turns(potential: PPoly, axial_energy_per_charge_v: float) -> tuple[float, float]:
    """Find the first turning point reached in each direction from the central plane."""
    energy = float(axial_energy_per_charge_v)
    if not math.isfinite(energy) or energy <= 0.0:
        raise ModelContractError("real-field mirror energy must be positive")
    return (_first_turn(potential, energy, -1, float(potential.x[0])),
            _first_turn(potential, energy, 1, float(potential.x[-1])))


def reduced_period_from_basis(
    basis: AxisBasis, energy_ev: float, voltages_v: Sequence[float],
) -> tuple[float, tuple[float, float]]:
    energy = float(energy_ev)
    potential = basis.potential(voltages_v)
    left, right = first_mirror_turns(potential, energy)

    def side(turn: float) -> float:
        length = abs(turn)
        sign = 1.0 if turn > 0.0 else -1.0
        derivative = abs(float(potential.derivative()(turn)))
        if derivative <= 0.0:
            raise ModelContractError("real-field mirror turn is not a simple crossing")

        points = np.asarray([0.0, *sorted(
            math.sqrt(abs(turn - z) / length) for z in potential.x
            if min(0.0, turn) < z < max(0.0, turn)), 1.0])
        widths = np.diff(points)
        cell = int(np.searchsorted(potential.x, turn, side="left" if turn > 0 else "right") - 1)
        coefficients = potential.c[:, cell]
        at_turn = [float(np.polyval(np.polyder(coefficients, order), turn - potential.x[cell]))
                   / math.factorial(order) for order in range(1, len(coefficients))]

        def integrand(u: float) -> np.ndarray:
            t = points[:-1] + widths * u
            z = turn - sign * length * t * t
            kinetic = energy - potential(z)
            # Factor out t**2 in the turning cell instead of subtracting two
            # nearly equal potentials. This is the same cell polynomial.
            factor = sum(-coefficient * (-sign * length) ** order * t[0] ** (2 * order - 2)
                         for order, coefficient in enumerate(at_turn, start=1))
            kinetic[0] = factor * t[0] * t[0]
            negative_tolerance = max(1.0e-12, energy * 1.0e-12)
            if np.any(kinetic < -negative_tolerance):
                raise ModelContractError(
                    "real-field period path contains materially negative kinetic energy"
                )
            values = 2.0 * length * t / np.sqrt(np.maximum(kinetic, 1e-14))
            values[t <= 1e-10] = 2.0 * math.sqrt(length / derivative)
            values[0] = 2.0 * length / math.sqrt(max(factor, 1e-14))
            return widths * values

        # Integrate the same native cells together. Dividing both tolerances
        # by the cell count bounds their summed error by the original limits.
        values, _, info = quad_vec(
            integrand, 0.0, 1.0, epsabs=1e-7 / len(widths),
            epsrel=1e-8 / len(widths), norm="max", quadrature="gk21",
            limit=200 + len(widths), full_output=True,
        )
        if not info.success:
            raise ModelContractError("real-field period quadrature did not converge")
        return float(np.sum(values))

    return side(left) + side(right), (left, right)


def normalized_slopes(
    basis: AxisBasis,
    voltages_v: Sequence[float],
    energies_ev: Sequence[float],
    derivative_step_ev: float,
) -> tuple[float, float, float]:
    if len(energies_ev) != 3:
        raise ModelContractError("real-field mirror solve needs three energy nodes")
    slopes = []
    for energy in energies_ev:
        low = reduced_period_from_basis(basis, energy - derivative_step_ev, voltages_v)[0]
        mid = reduced_period_from_basis(basis, energy, voltages_v)[0]
        high = reduced_period_from_basis(basis, energy + derivative_step_ev, voltages_v)[0]
        slopes.append((high - low) / (2.0 * derivative_step_ev * mid))
    return tuple(slopes)  # type: ignore[return-value]


def solve_sampled_l0_slice(
    axis_basis: Any,
    energies: tuple[float, ...],
    derivative_step: float,
    slope_discrepancy: np.ndarray,
    lower: np.ndarray,
    upper: np.ndarray,
    start: np.ndarray,
    relative_step: float,
    tolerance: float,
    maximum_function_evaluations: int,
    residual_gate: float,
    e_voltage: float,
) -> np.ndarray:
    """Close one independent corrected L0 B--D slice at a fixed E voltage."""

    def residual(values: np.ndarray) -> np.ndarray:
        trial = np.asarray((*values, e_voltage), dtype=float)
        return np.asarray(
            normalized_slopes(axis_basis, trial, energies, derivative_step), dtype=float,
        ) + slope_discrepancy

    solution = least_squares(
        lambda values: 1.0e7 * residual(values),
        start,
        bounds=(lower[:3], upper[:3]),
        x_scale=np.maximum(upper[:3] - lower[:3], 1.0),
        jac="3-point",
        diff_step=relative_step,
        ftol=tolerance,
        xtol=tolerance,
        gtol=tolerance,
        max_nfev=maximum_function_evaluations,
    )
    refinement = scipy_root(
        lambda values: 1.0e8 * residual(values),
        solution.x,
        method="hybr",
        options={"xtol": tolerance, "maxfev": maximum_function_evaluations},
    )
    trial = np.asarray((*refinement.x, e_voltage), dtype=float)
    if (
        not solution.success
        or not np.all(np.isfinite(trial))
        or np.any(trial[:3] < lower[:3])
        or np.any(trial[:3] > upper[:3])
        or np.max(np.abs(residual(trial[:3]))) > residual_gate
    ):
        raise ModelContractError("nonlinear corrected L0 slice did not close")
    return trial


def solve_fixed_e_l0_member(
    axis_basis: AxisFieldResponseBasis,
    *,
    e_voltage_v: float,
    start_bcd_v: Sequence[float],
    energies_v: Sequence[float],
    derivative_step_v: float,
    bounds: Mapping[str, Sequence[float]],
    slope_gate_per_v: float | None,
    jacobian_relative_step: float,
    least_squares_relative_tolerance: float,
    maximum_function_evaluations: int,
    maximum_trials: int | None = None,
) -> dict[str, Any]:
    """Fit B--D at fixed E; an authored trial budget includes Jacobian probes."""
    lower = np.asarray([float(bounds[group][0]) for group in GROUPS[:3]])
    upper = np.asarray([float(bounds[group][1]) for group in GROUPS[:3]])

    class TrialLimit(Exception):
        """End the local numerical search at closure or the authored limit."""

    observations = {}
    selected = None

    def residual(values: np.ndarray) -> np.ndarray:
        nonlocal selected
        trial = tuple(map(float, values))
        if maximum_trials is not None and trial in observations:
            return observations[trial]
        if maximum_trials is not None and len(observations) == maximum_trials:
            raise TrialLimit
        try:
            slopes = np.asarray(normalized_slopes(
                axis_basis, (*trial, e_voltage_v), energies_v, derivative_step_v,
            ), dtype=float)
            if slopes.shape != (3,) or not np.all(np.isfinite(slopes)):
                raise ModelContractError("mirror trial slopes are not finite")
            values = 1.0e7 * slopes
            if maximum_trials is not None:
                error = float(np.max(np.abs(slopes)))
                if selected is None or error < selected[0]:
                    selected = error, trial
        except ModelContractError:
            values = np.full(3, 1.0e6)
        if maximum_trials is not None:
            observations[trial] = values
            if slope_gate_per_v is not None and selected is not None and selected[0] <= slope_gate_per_v:
                raise TrialLimit
        return values

    start = np.clip(np.asarray(start_bcd_v, dtype=float), lower, upper)
    solution = None
    try:
        if maximum_trials == 1:
            residual(start)
        else:
            solution = least_squares(
                residual, start, bounds=(lower, upper), x_scale=np.maximum(upper - lower, 1.0),
                jac="3-point", diff_step=jacobian_relative_step,
                ftol=least_squares_relative_tolerance,
                xtol=least_squares_relative_tolerance,
                gtol=least_squares_relative_tolerance,
                max_nfev=maximum_function_evaluations,
            )
    except TrialLimit:
        pass
    if maximum_trials is not None and selected is None:
        raise ModelContractError("mirror trial budget produced no valid sampled field measurement")
    chosen = selected[1] if maximum_trials is not None else solution.x
    voltages = [*map(float, chosen), float(e_voltage_v)]
    try:
        slopes = normalized_slopes(axis_basis, voltages, energies_v, derivative_step_v)
        periods_and_turns = [
            reduced_period_from_basis(axis_basis, energy, voltages) for energy in energies_v
        ]
        feasible = (slope_gate_per_v is not None and max(map(abs, slopes)) <= slope_gate_per_v
                    and (maximum_trials is not None or bool(solution.success)))
    except ModelContractError:
        slopes, periods_and_turns, feasible = (None, None, None), [], False
    return {
        "mirror_voltages_v": [0.0, *voltages],
        "normalized_period_slopes_per_v": list(slopes),
        "reduced_periods_mm_per_sqrt_v": [item[0] for item in periods_and_turns],
        "turning_points_mm": [list(item[1]) for item in periods_and_turns],
        "optimizer_success": bool(solution is not None and solution.success),
        "optimizer_message": str(solution.message) if solution is not None else "bounded trial selection",
        "function_evaluations": (len(observations) if maximum_trials is not None else int(solution.nfev)),
        "l0_feasible": feasible,
    }


def solve_sampled_l0_family(
    basis: AxisFieldResponseBasis,
    energies_ev: Sequence[float],
    derivative_step_ev: float,
    base_voltages_v: Sequence[float],
    voltage_bounds_v: Mapping[str, Sequence[float]],
    maximum_abs_normalized_period_slope_per_v: float,
    numerical_profile: Mapping[str, Any],
    *, workers: int = 1,
) -> dict[str, Any]:
    """Generate an ordered finite-field L0 family from an explicit analytic seed."""
    if type(workers) is not int or workers < 1:
        raise ModelContractError("L0 family workers must be a positive integer")
    slope_tolerance = float(maximum_abs_normalized_period_slope_per_v)
    if not math.isfinite(slope_tolerance) or slope_tolerance <= 0.0:
        raise ModelContractError("real-field mirror slope tolerance must be positive")
    bounds = np.asarray([voltage_bounds_v[group] for group in GROUPS], dtype=float)
    if bounds.shape != (4, 2) or np.any(~np.isfinite(bounds)) or np.any(bounds[:, 0] >= bounds[:, 1]):
        raise ModelContractError("real-field family requires four finite, increasing voltage bounds")
    lower, upper = bounds.T
    raw_base = np.asarray(tuple(base_voltages_v), dtype=float)
    e_slice_count = numerical_profile["e_voltage_slice_count"]
    jacobian_relative_step = float(numerical_profile["voltage_jacobian_relative_step"])
    solver_tolerance = float(numerical_profile["least_squares_relative_tolerance"])
    maximum_evaluations = numerical_profile["maximum_function_evaluations_per_e_slice"]
    if (
        not isinstance(basis, AxisFieldResponseBasis)
        or numerical_profile.get("axis_basis_schema_version") != 2
        or numerical_profile.get("axis_period_authority") != "integrated_piecewise_linear_sampled_Ez"
        or not math.isfinite(jacobian_relative_step) or not math.isfinite(solver_tolerance)
        or not math.isfinite(derivative_step_ev) or derivative_step_ev <= 0
        or len(energies_ev) != 3 or sorted(set(energies_ev)) != list(energies_ev)
        or any(not math.isfinite(value) or value <= derivative_step_ev for value in energies_ev)
        or raw_base.shape != (4,)
        or type(e_slice_count) is not int or e_slice_count < 3
        or jacobian_relative_step <= 0.0
        or solver_tolerance <= 0.0
        or type(maximum_evaluations) is not int or maximum_evaluations < 1
        or numerical_profile.get("voltage_jacobian_scheme") != "three_point_central"
        or numerical_profile.get("continuation_predictor")
        != "implicit_tangent_from_three_slope_jacobian"
    ):
        raise ModelContractError("real-field family input dimensions are invalid")
    if not np.all(np.isfinite(raw_base)) or not lower[3] <= raw_base[3] <= upper[3]:
        raise ModelContractError("real-field family insertion E voltage is outside its bounds")
    base = np.concatenate((np.clip(raw_base[:3], lower[:3], upper[:3]), raw_base[3:]))
    uniform_e_values = np.linspace(lower[3], upper[3], e_slice_count)
    e_values = np.unique(np.append(uniform_e_values, base[3]))
    base_slopes = normalized_slopes(
        basis, base, energies_ev, derivative_step_ev,
    )
    base_periods_and_turns = [
        reduced_period_from_basis(basis, energy, base) for energy in energies_ev
    ]

    def unscaled_residual(values: Sequence[float], e_voltage: float) -> np.ndarray:
        return np.asarray(normalized_slopes(
            basis, (*values, float(e_voltage)), energies_ev, derivative_step_ev,
        ))

    def predictor(
        values: np.ndarray, source_e: float, target_e: float,
    ) -> tuple[np.ndarray, float | None, str]:
        point = np.asarray((*values, source_e), dtype=float)
        columns = []
        for index in range(4):
            step = jacobian_relative_step * max(abs(float(point[index])), 1.0)
            low_point = point.copy()
            high_point = point.copy()
            low_point[index] = max(float(lower[index]), float(point[index] - step))
            high_point[index] = min(float(upper[index]), float(point[index] + step))
            width = float(high_point[index] - low_point[index])
            if width <= 0.0:
                raise ModelContractError("real-field family predictor has no voltage stencil")
            try:
                low_residual = unscaled_residual(low_point[:3], float(low_point[3]))
                high_residual = unscaled_residual(high_point[:3], float(high_point[3]))
            except ModelContractError:
                return (
                    values.copy(),
                    None,
                    "invalid_stencil_fallback_to_previous_solution",
                )
            columns.append((high_residual - low_residual) / width)
        jacobian = np.column_stack(columns)
        bcd_jacobian = jacobian[:, :3]
        if np.linalg.matrix_rank(bcd_jacobian) != 3:
            return (
                values.copy(),
                None,
                "rank_deficient_fallback_to_previous_solution",
            )
        tangent = -np.linalg.solve(bcd_jacobian, jacobian[:, 3])
        predicted = values + tangent * (target_e - source_e)
        return (
            np.clip(predicted, lower[:3], upper[:3]),
            float(np.linalg.cond(bcd_jacobian)),
            "implicit_tangent",
        )

    def solve_slice(
        e_voltage: float,
        start: np.ndarray,
        *,
        continuation_branch: str,
        continuation_order: int,
        seed_e_voltage_v: float,
        predictor_condition_number: float | None,
        predictor_status: str,
    ) -> tuple[dict[str, Any], np.ndarray]:
        member = solve_fixed_e_l0_member(
            basis, e_voltage_v=e_voltage, start_bcd_v=start,
            energies_v=energies_ev, derivative_step_v=derivative_step_ev,
            bounds=voltage_bounds_v, slope_gate_per_v=slope_tolerance,
            jacobian_relative_step=jacobian_relative_step,
            least_squares_relative_tolerance=solver_tolerance,
            maximum_function_evaluations=maximum_evaluations,
        )
        member.update(
            e_voltage_v=e_voltage,
            continuation_branch=continuation_branch,
            continuation_order=continuation_order,
            seed_e_voltage_v=seed_e_voltage_v,
            predictor_condition_number=predictor_condition_number,
            predictor_status=predictor_status,
        )
        next_start = member["mirror_voltages_v"][1:4] if member["reduced_periods_mm_per_sqrt_v"] else start
        return member, np.asarray(next_start, dtype=float)

    members = []
    base_member, center_start = solve_slice(
        float(base[3]), base[:3], continuation_branch="inserted_seed_slice",
        continuation_order=0, seed_e_voltage_v=float(base[3]),
        predictor_condition_number=None,
        predictor_status="not_applicable_seed_slice",
    )
    members.append(base_member)
    below = sorted((value for value in e_values if value < base[3]), reverse=True)
    above = sorted(value for value in e_values if value > base[3])
    def sweep(branch_and_direction):
        branch, direction = branch_and_direction
        branch_members = []
        start = center_start.copy()
        seed_e = float(base[3])
        for order, e_voltage in enumerate(direction, start=1):
            predicted_start, predictor_condition_number, predictor_status = predictor(
                start, seed_e, float(e_voltage),
            )
            member, next_start = solve_slice(
                float(e_voltage), predicted_start, continuation_branch=branch,
                continuation_order=order, seed_e_voltage_v=seed_e,
                predictor_condition_number=predictor_condition_number,
                predictor_status=predictor_status,
            )
            branch_members.append(member)
            if member["reduced_periods_mm_per_sqrt_v"]:
                seed_e = float(e_voltage)
            start = next_start
        return branch_members

    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="mr-l0") as pool:
        for branch_members in pool.map(sweep, (("lower_E", below), ("upper_E", above))):
            members.extend(branch_members)
    members.sort(key=lambda item: item["mirror_voltages_v"][-1])
    for index, member in enumerate(members):
        member["e_slice_index"] = index
    member_e_values = np.asarray([item["e_voltage_v"] for item in members], dtype=float)
    if not np.array_equal(member_e_values, e_values):
        raise ModelContractError("real-field family did not evaluate every declared E slice exactly once")
    feasible_members = [item for item in members if item["l0_feasible"]]
    return {
        "schema_version": 1,
        "role": "mrtof_real_3d_mirror_l0_voltage_family",
        "status": "l0_family_found__l1_and_native_flight_pending" if feasible_members else "no_l0_family_member_found",
        "qualification": "sampled_0p5mm_axis_surrogate__not_a_simion_operating_point",
        "axis_period_authority": "integrated_piecewise_linear_sampled_Ez",
        "axis_basis_schema_version": 2,
        "e_voltage_slices_v": list(map(float, e_values)),
        "uniform_e_slice_count": int(e_slice_count),
        "actual_e_slice_count": int(len(e_values)),
        "inserted_seed_e_voltage_v": float(base[3]),
        "energy_centers_ev": list(map(float, energies_ev)),
        "period_slope_derivative_step_ev": float(derivative_step_ev),
        "maximum_abs_normalized_period_slope_per_v": slope_tolerance,
        "voltage_bounds_v": {key: list(map(float, value)) for key, value in voltage_bounds_v.items()},
        "family_nullity": 1,
        "numerics": {
            "voltage_jacobian_scheme": "three_point_central",
            "voltage_jacobian_relative_step": jacobian_relative_step,
            "least_squares_relative_tolerance": solver_tolerance,
            "maximum_function_evaluations_per_e_slice": maximum_evaluations,
            "requested_e_slice_count": int(e_slice_count),
            "continuation": "independent_lower_and_upper_e_sweeps_with_implicit_tangent_predictor",
        },
        "continuation_seed_point": {
            "source": "exact_k_analytic_2d",
            "used_as_seed_only": True,
            "mirror_voltages_v": [0.0, *map(float, base)],
            "normalized_period_slopes_per_v": list(base_slopes),
            "reduced_periods_mm_per_sqrt_v": [item[0] for item in base_periods_and_turns],
            "turning_points_mm": [list(item[1]) for item in base_periods_and_turns],
        },
        "member_count": len(members),
        "feasible_member_count": len(feasible_members),
        "members": members,
        "limitations": [
            "The axial surrogate does not evaluate gamma, transverse stability, Tbar_xx, or peak field.",
            "Every selected member requires native SIMION period and transverse-map validation.",
        ],
    }
