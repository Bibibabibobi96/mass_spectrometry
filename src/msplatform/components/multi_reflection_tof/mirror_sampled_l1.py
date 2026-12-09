"""Solver-neutral L1 probes on sampled finite-3-D mirror response fields.

The input is a regular project-frame ``x-z`` slice at one frozen ``y`` value.
Each row contains the electrode mask and the potential and three field
components for the standalone B--E responses at one common normalization.
This module never changes candidate voltages, creates operating PAs, or grants
SIMION/Candidate qualification.  Numerical and acceptance controls are
therefore explicit call inputs obtained by consumers from a frozen project contract.
"""

from __future__ import annotations

import math
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

import numpy as np
from scipy.integrate import solve_ivp
from scipy.interpolate import RegularGridInterpolator


from msplatform.contracts.particle_physics import AMU_KG as ATOMIC_MASS_KG, ELEMENTARY_CHARGE_C


from msplatform.components.multi_reflection_tof.mirror_sampled_axis import (
    GROUPS, AxisFieldResponseBasis, AxisResponseBasis, solve_fixed_e_l0_member,
)
# (q_e * e / (mass_Th * u)) * (1 V/mm) converted from m/s^2 to mm/us^2.
ACCELERATION_MM_US2_PER_V_MM = ELEMENTARY_CHARGE_C * 1.0e-6 / ATOMIC_MASS_KG
# sqrt(2*q_e*e*KE_eV/(mass_Th*u)) converted from m/s to mm/us.
SPEED_MM_US_PER_SQRT_EV_PER_TH = math.sqrt(2.0 * ELEMENTARY_CHARGE_C / ATOMIC_MASS_KG) * 1.0e-3


class RealFieldL1Error(ValueError):
    """Raised when a sampled field, candidate, or trajectory is invalid."""


@dataclass(frozen=True)
class ResponseBasis:
    """Regular sampled B--E response basis at one project-frame y slice."""

    x_mm: np.ndarray
    z_mm: np.ndarray
    potential_v: np.ndarray
    field_v_per_mm: np.ndarray
    electrode_mask: np.ndarray
    normalization_v: float
    probe_y_mm: float

    def __post_init__(self) -> None:
        x = np.asarray(self.x_mm, dtype=float)
        z = np.asarray(self.z_mm, dtype=float)
        potential = np.asarray(self.potential_v, dtype=float)
        field = np.asarray(self.field_v_per_mm, dtype=float)
        mask = np.asarray(self.electrode_mask, dtype=bool)
        expected = (len(x), len(z), len(GROUPS))
        if (
            x.ndim != 1
            or z.ndim != 1
            or len(x) < 2
            or len(z) < 3
            or not np.all(np.isfinite(x))
            or not np.all(np.isfinite(z))
            or not np.all(np.diff(x) > 0.0)
            or not np.all(np.diff(z) > 0.0)
        ):
            raise RealFieldL1Error("response basis axes must be finite, ordered, and nontrivial")
        if potential.shape != expected or field.shape != (*expected, 3) or mask.shape != (len(x), len(z)):
            raise RealFieldL1Error("response basis arrays do not match the regular x-z grid")
        if not np.all(np.isfinite(potential)) or not np.all(np.isfinite(field)):
            raise RealFieldL1Error("response basis contains non-finite field values")
        if not math.isfinite(float(self.normalization_v)) or float(self.normalization_v) == 0.0:
            raise RealFieldL1Error("response normalization must be finite and nonzero")
        if not math.isfinite(float(self.probe_y_mm)):
            raise RealFieldL1Error("response probe y must be finite")




@dataclass
class CombinedField:
    """One unchanged B--E voltage vector applied to a sampled response basis."""

    basis: ResponseBasis
    voltages_v: tuple[float, float, float, float]

    def __post_init__(self) -> None:
        values = np.asarray(self.voltages_v, dtype=float)
        if values.shape != (4,) or not np.all(np.isfinite(values)):
            raise RealFieldL1Error("combined field requires four finite B--E voltages")
        coefficients = values / float(self.basis.normalization_v)
        self._potential = np.tensordot(self.basis.potential_v, coefficients, axes=(2, 0))
        self._field = np.tensordot(self.basis.field_v_per_mm, coefficients, axes=(2, 0))
        self._potential_interpolator = RegularGridInterpolator(
            (self.basis.x_mm, self.basis.z_mm), self._potential,
            bounds_error=True, method="linear",
        )
        self._field_interpolator = RegularGridInterpolator(
            (self.basis.x_mm, self.basis.z_mm), self._field,
            bounds_error=True, method="linear",
        )

    def _nearest_indices(self, x_mm: float, z_mm: float) -> tuple[int, int]:
        ix = int(np.argmin(np.abs(self.basis.x_mm - x_mm)))
        iz = int(np.argmin(np.abs(self.basis.z_mm - z_mm)))
        return ix, iz

    def sample(self, x_mm: float, z_mm: float, *, reject_electrode: bool) -> tuple[float, np.ndarray]:
        """Return potential and project-frame (Ex,Ey,Ez) at one point."""

        if not math.isfinite(x_mm) or not math.isfinite(z_mm):
            raise RealFieldL1Error("field sample coordinates must be finite")
        ix, iz = self._nearest_indices(x_mm, z_mm)
        if reject_electrode and bool(self.basis.electrode_mask[ix, iz]):
            raise RealFieldL1Error(
                "trajectory entered a sampled electrode cell: "
                f"query_x_mm={x_mm:.17g}, query_z_mm={z_mm:.17g}, "
                f"nearest_x_mm={float(self.basis.x_mm[ix]):.17g}, "
                f"nearest_z_mm={float(self.basis.z_mm[iz]):.17g}, "
                f"grid_index=({ix},{iz})"
            )
        try:
            point = np.asarray([[x_mm, z_mm]], dtype=float)
            potential = float(self._potential_interpolator(point)[0])
            field = np.asarray(self._field_interpolator(point)[0], dtype=float)
        except ValueError as exc:
            raise RealFieldL1Error("trajectory left the sampled response domain") from exc
        return potential, field

    def sampled_peak_field(self) -> dict[str, Any]:
        """Return the largest sampled 3-D field magnitude on non-electrode nodes."""

        magnitude = np.linalg.norm(self._field, axis=2)
        eligible = ~self.basis.electrode_mask
        if not bool(np.any(eligible)):
            raise RealFieldL1Error("sampled response basis has no non-electrode node")
        masked = np.where(eligible, magnitude, -np.inf)
        flat = int(np.argmax(masked))
        ix, iz = np.unravel_index(flat, masked.shape)
        return {
            "magnitude_v_per_mm": float(magnitude[ix, iz]),
            "field_v_per_mm": [float(value) for value in self._field[ix, iz]],
            "position_mm": [
                float(self.basis.x_mm[ix]), float(self.basis.probe_y_mm), float(self.basis.z_mm[iz]),
            ],
            "electrode_nodes_excluded": int(np.count_nonzero(self.basis.electrode_mask)),
            "sampled_non_electrode_nodes": int(np.count_nonzero(eligible)),
        }


@dataclass(frozen=True)
class TraceResult:
    first_return_time_us: float
    full_period_us: float
    first_return_x_mm: float
    first_return_alpha_rad: float
    full_return_x_mm: float
    full_return_alpha_rad: float


def trace_two_mirror_cycle(
    field: CombinedField,
    *,
    energy_per_charge_v: float,
    initial_x_mm: float,
    initial_alpha_rad: float,
    launch_direction: int,
    particle_mass_th: float,
    particle_charge_e: float,
    relative_tolerance: float,
    absolute_tolerance: float,
    maximum_step_us: float,
    maximum_leg_time_us: float,
    central_plane_offset_mm: float,
) -> TraceResult:
    """Trace a positive ion through one reflection and one full mirror cycle."""

    values = (
        energy_per_charge_v, initial_x_mm, initial_alpha_rad, particle_mass_th,
        particle_charge_e, relative_tolerance, absolute_tolerance,
        maximum_step_us, maximum_leg_time_us, central_plane_offset_mm,
    )
    if not all(math.isfinite(float(value)) for value in values):
        raise RealFieldL1Error("trajectory inputs must be finite")
    if launch_direction not in {-1, 1}:
        raise RealFieldL1Error("launch direction must be -1 or +1")
    if (
        particle_mass_th <= 0.0 or particle_charge_e <= 0.0
        or relative_tolerance <= 0.0 or absolute_tolerance <= 0.0
        or maximum_step_us <= 0.0 or maximum_leg_time_us <= 0.0
        or central_plane_offset_mm <= 0.0
    ):
        raise RealFieldL1Error("positive ion and positive trajectory controls are required")
    reference_potential = field.sample(0.0, 0.0, reject_electrode=True)[0]
    initial_potential = field.sample(initial_x_mm, 0.0, reject_electrode=True)[0]
    kinetic_ev = particle_charge_e * (energy_per_charge_v - (initial_potential - reference_potential))
    if kinetic_ev <= 0.0:
        raise RealFieldL1Error("probe has non-positive initial kinetic energy")
    speed = SPEED_MM_US_PER_SQRT_EV_PER_TH * math.sqrt(kinetic_ev / particle_mass_th)
    vz_abs = speed / math.sqrt(1.0 + initial_alpha_rad * initial_alpha_rad)
    vx = initial_alpha_rad * vz_abs
    acceleration_scale = ACCELERATION_MM_US2_PER_V_MM * particle_charge_e / particle_mass_th

    def rhs(_time: float, state: np.ndarray) -> list[float]:
        x, z, local_vx, local_vz = (float(value) for value in state)
        _potential, electric = field.sample(x, z, reject_electrode=True)
        return [local_vx, local_vz, acceleration_scale * electric[0], acceleration_scale * electric[2]]

    def propagate(state: np.ndarray, event_direction: int) -> tuple[float, np.ndarray]:
        def central_crossing(_time: float, current: np.ndarray) -> float:
            return float(current[1])

        central_crossing.direction = event_direction  # type: ignore[attr-defined]
        central_crossing.terminal = True  # type: ignore[attr-defined]
        try:
            solution = solve_ivp(
                rhs, (0.0, maximum_leg_time_us), state, events=central_crossing,
                rtol=relative_tolerance, atol=absolute_tolerance, max_step=maximum_step_us,
            )
        except RealFieldL1Error:
            raise
        if not solution.success or not solution.t_events[0].size:
            raise RealFieldL1Error("trajectory did not return to the central Poincare section")
        return float(solution.t_events[0][0]), np.asarray(solution.y_events[0][0], dtype=float)

    initial = np.asarray([
        initial_x_mm, launch_direction * central_plane_offset_mm,
        vx, launch_direction * vz_abs,
    ], dtype=float)
    first_time, first = propagate(initial, -launch_direction)
    first[1] = -launch_direction * central_plane_offset_mm
    second_time, second = propagate(first, launch_direction)
    first_denominator = -launch_direction * float(first[3])
    second_denominator = launch_direction * float(second[3])
    if first_denominator <= 0.0 or second_denominator <= 0.0:
        raise RealFieldL1Error("central return has the wrong longitudinal direction")
    return TraceResult(
        first_return_time_us=first_time,
        full_period_us=first_time + second_time,
        first_return_x_mm=float(first[0]),
        first_return_alpha_rad=float(first[2]) / first_denominator,
        full_return_x_mm=float(second[0]),
        full_return_alpha_rad=float(second[2]) / second_denominator,
    )


def l1_probe_at_energy(
    field: CombinedField,
    *,
    energy_per_charge_v: float,
    launch_direction: int,
    position_probe_mm: float,
    angle_probe_rad: float,
    trace_controls: Mapping[str, float],
) -> dict[str, Any]:
    """Evaluate one-direction map and full-cycle transverse time coefficient."""

    if position_probe_mm <= 0.0 or angle_probe_rad <= 0.0:
        raise RealFieldL1Error("L1 probes must be positive")

    def trace(label: str, x_mm: float, alpha_rad: float) -> TraceResult:
        try:
            return trace_two_mirror_cycle(
                field, energy_per_charge_v=energy_per_charge_v,
                initial_x_mm=x_mm, initial_alpha_rad=alpha_rad,
                launch_direction=launch_direction,
                particle_mass_th=float(trace_controls["particle_mass_th"]),
                particle_charge_e=float(trace_controls["particle_charge_e"]),
                relative_tolerance=float(trace_controls["relative_tolerance"]),
                absolute_tolerance=float(trace_controls["absolute_tolerance"]),
                maximum_step_us=float(trace_controls["maximum_step_us"]),
                maximum_leg_time_us=float(trace_controls["maximum_leg_time_us"]),
                central_plane_offset_mm=float(trace_controls["central_plane_offset_mm"]),
            )
        except RealFieldL1Error as exc:
            raise RealFieldL1Error(
                "L1 trajectory failed: "
                f"probe={label}, energy_per_charge_v={energy_per_charge_v:.17g}, "
                f"launch_direction_z={launch_direction}; {exc}"
            ) from exc

    center = trace("center", 0.0, 0.0)
    xp = trace("position_positive", position_probe_mm, 0.0)
    xm = trace("position_negative", -position_probe_mm, 0.0)
    ap = trace("angle_positive", 0.0, angle_probe_rad)
    am = trace("angle_negative", 0.0, -angle_probe_rad)
    return l1_map_from_returns(
        (center, xp, xm, ap, am), energy_per_charge_v=energy_per_charge_v,
        launch_direction=launch_direction, position_probe_mm=position_probe_mm,
        angle_probe_rad=angle_probe_rad,
    )


def l1_map_from_returns(
    returns: Sequence[TraceResult], *, energy_per_charge_v: float,
    launch_direction: int, position_probe_mm: float, angle_probe_rad: float,
) -> dict[str, Any]:
    """Reduce five observed returns with the same map used by sampled traces.

    The producer owns source/clock authentication and stopping evidence. This
    numerical reduction alone never grants field or workpoint qualification.
    """
    if (len(returns) != 5 or launch_direction not in (-1, 1)
            or any(not math.isfinite(value) or value <= 0 for value in (
                energy_per_charge_v, position_probe_mm, angle_probe_rad))
            or any(not isinstance(row, TraceResult)
                   or not all(math.isfinite(value) for value in vars(row).values())
                   or not 0 < row.first_return_time_us < row.full_period_us for row in returns)):
        raise RealFieldL1Error("L1 requires five finite ordered returns and positive probes")
    center, xp, xm, ap, am = returns
    matrix = np.asarray([
        [
            (xp.first_return_x_mm - xm.first_return_x_mm) / (2.0 * position_probe_mm),
            (ap.first_return_x_mm - am.first_return_x_mm) / (2.0 * angle_probe_rad),
        ],
        [
            (xp.first_return_alpha_rad - xm.first_return_alpha_rad) / (2.0 * position_probe_mm),
            (ap.first_return_alpha_rad - am.first_return_alpha_rad) / (2.0 * angle_probe_rad),
        ],
    ])
    determinant = float(np.linalg.det(matrix))
    trace_half = float(np.trace(matrix) / 2.0)
    stable = abs(trace_half) < 1.0
    gamma = math.degrees(math.acos(max(-1.0, min(1.0, trace_half)))) if stable else None
    t_xx = (xp.full_period_us + xm.full_period_us - 2.0 * center.full_period_us) / (
        2.0 * position_probe_mm * position_probe_mm
    )
    t_aa = (ap.full_period_us + am.full_period_us - 2.0 * center.full_period_us) / (
        2.0 * angle_probe_rad * angle_probe_rad
    )
    f_mm = None
    tbar = None
    if stable and gamma is not None:
        sine = math.sin(math.radians(gamma))
        if abs(sine) > 1e-14:
            candidate_f = float(matrix[0, 1] / sine)
            if math.isfinite(candidate_f) and abs(candidate_f) > 1e-14:
                f_mm = candidate_f
                tbar = 0.5 * (t_xx + t_aa / (candidate_f * candidate_f))
    return {
        "energy_per_charge_v": float(energy_per_charge_v),
        "launch_direction_z": launch_direction,
        "position_probe_mm": float(position_probe_mm),
        "angle_probe_rad": float(angle_probe_rad),
        "matrix": matrix.tolist(),
        "determinant": determinant,
        "reversibility_difference": float(matrix[0, 0] - matrix[1, 1]),
        "trace_half": trace_half,
        "stable": stable,
        "stability_margin": 1.0 - abs(trace_half),
        "gamma_degrees": gamma,
        "full_two_mirror_period_us": center.full_period_us,
        "T_xx_us_per_mm2": t_xx,
        "T_alphaalpha_us_per_rad2": t_aa,
        "f_mm": f_mm,
        "Tbar_xx_us_per_mm2": tbar,
    }


_FIXED_GRID_DEFERRED_FAILURE_PREFIXES = (
    "gamma_probe_not_converged:",
    "tbar_probe_not_converged:",
)


def _relative_change(left: float, right: float, absolute_floor: float) -> float:
    denominator = max(abs(left), abs(right), absolute_floor)
    return abs(left - right) / denominator


def evaluate_member(
    basis: ResponseBasis,
    mirror_voltages_v: Sequence[float],
    *,
    energy_points_v: Sequence[float],
    period_slope_derivative_step_v: float,
    probe_scale_factors: Sequence[float],
    position_probe_mm: float,
    angle_probe_rad: float,
    trace_controls: Mapping[str, float],
    target_gamma_degrees: float,
    maximum_gamma_target_residual_degrees: float,
    maximum_adjacent_gamma_change_degrees: float,
    maximum_adjacent_relative_tbar_change: float,
    tbar_relative_change_absolute_floor_us_per_mm2: float,
    minimum_stability_margin: float,
    maximum_abs_normalized_period_slope_per_v: float,
    gamma_target_is_acceptance_gate: bool,
) -> dict[str, Any]:
    """Screen an unchanged coarse family voltage against the sampled-field gates."""
    voltages, energies, scales = (tuple(map(float, values)) for values in
                                   (mirror_voltages_v, energy_points_v, probe_scale_factors))
    if (len(voltages) != 5 or voltages[0] != 0 or not all(map(math.isfinite, voltages))
            or len(energies) != 3 or energies != tuple(sorted(energies))
            or len(scales) < 2 or scales != tuple(sorted(scales))
            or not 0 < target_gamma_degrees < 180
            or not 0 <= minimum_stability_margin < math.inf
            or any(not 0 < value < math.inf for value in (
                *scales, period_slope_derivative_step_v, position_probe_mm, angle_probe_rad,
                maximum_gamma_target_residual_degrees, maximum_adjacent_gamma_change_degrees,
                maximum_adjacent_relative_tbar_change, tbar_relative_change_absolute_floor_us_per_mm2,
                maximum_abs_normalized_period_slope_per_v))):
        raise RealFieldL1Error("member voltages, energies, probes, or gates are invalid")

    field = CombinedField(basis, voltages[1:])
    nominal = energies[1]
    failures, directions, slopes, periods = set(), {}, [], []
    margins, gamma_residuals, absolute_tbars = [], [], []

    def probe(direction, energy, scale):
        return l1_probe_at_energy(field, energy_per_charge_v=energy, launch_direction=direction,
                                  position_probe_mm=position_probe_mm * scale,
                                  angle_probe_rad=angle_probe_rad * scale, trace_controls=trace_controls)

    preflight = [probe(direction, nominal, scales[-1]) for direction in (-1, 1)]
    for direction, record in zip((-1, 1), preflight, strict=True):
        if not record["stable"] or record["gamma_degrees"] is None:
            failures.add(f"nominal_preflight_unstable:direction={direction}")
            continue
        if record["stability_margin"] < minimum_stability_margin:
            failures.add(f"nominal_preflight_stability_margin_failed:direction={direction}")
        if gamma_target_is_acceptance_gate and abs(record["gamma_degrees"] - target_gamma_degrees) > (
                maximum_gamma_target_residual_degrees + maximum_adjacent_gamma_change_degrees):
            failures.add(f"nominal_preflight_gamma_envelope_failed:direction={direction}")
    early = bool(failures)

    if early:
        margins = [row["stability_margin"] for row in preflight if row["stable"]]
        gamma_residuals = [abs(row["gamma_degrees"] - target_gamma_degrees)
                           for row in preflight if row["gamma_degrees"] is not None]
        absolute_tbars = [abs(row["Tbar_xx_us_per_mm2"]) for row in preflight
                          if row["Tbar_xx_us_per_mm2"] is not None]
    else:
        for direction, largest_nominal in zip((-1, 1), preflight, strict=True):
            rows = directions[str(direction)] = {}
            for energy in energies:
                selected = energy == nominal
                records = ([probe(direction, energy, scale) for scale in scales[:-1]] + [largest_nominal]
                           if selected else [probe(direction, energy, scales[-1])])
                last = records[-1]
                key = f"direction={direction}:energy={energy}"
                if any(not row["stable"] or row["Tbar_xx_us_per_mm2"] is None for row in records):
                    failures.add("unstable_or_undefined:" + key)
                if last["stable"]:
                    margins.append(last["stability_margin"])
                gamma_change = tbar_change = None
                if selected:
                    gamma, tbar = last["gamma_degrees"], last["Tbar_xx_us_per_mm2"]
                    previous_gamma, previous_tbar = (records[-2][name] for name in
                                                     ("gamma_degrees", "Tbar_xx_us_per_mm2"))
                    if None not in (gamma, previous_gamma, tbar, previous_tbar):
                        gamma_change = abs(gamma - previous_gamma)
                        tbar_change = _relative_change(tbar, previous_tbar,
                                                       tbar_relative_change_absolute_floor_us_per_mm2)
                    if gamma_change is None or gamma_change > maximum_adjacent_gamma_change_degrees:
                        failures.add("gamma_probe_not_converged:" + key)
                    if tbar_change is None or tbar_change > maximum_adjacent_relative_tbar_change:
                        failures.add("tbar_probe_not_converged:" + key)
                    residual = math.inf if gamma is None else abs(gamma - target_gamma_degrees)
                    gamma_residuals.append(residual)
                    if gamma_target_is_acceptance_gate and residual > maximum_gamma_target_residual_degrees:
                        failures.add("gamma_target_failed:" + key)
                    if tbar is not None:
                        absolute_tbars.append(abs(tbar))
                rows[f"{energy:.17g}"] = dict(scales=records, last_adjacent_gamma_change_degrees=gamma_change,
                                              last_adjacent_relative_Tbar_change=tbar_change)
        if min(margins, default=math.inf) < minimum_stability_margin:
            failures.add("minimum_stability_margin_failed")

        def centre_period(energy):
            return trace_two_mirror_cycle(
                field, energy_per_charge_v=energy, initial_x_mm=0., initial_alpha_rad=0., launch_direction=1,
                **{key: float(trace_controls[key]) for key in (
                    "particle_mass_th", "particle_charge_e", "relative_tolerance", "absolute_tolerance",
                    "maximum_step_us", "maximum_leg_time_us", "central_plane_offset_mm")},
            ).full_period_us

        step = period_slope_derivative_step_v
        for energy in energies:
            low, centre, high = (centre_period(energy + delta) for delta in (-step, 0., step))
            slopes.append((high - low) / (2.0 * step * centre))
            periods.append(centre)
        if max(map(abs, slopes)) > maximum_abs_normalized_period_slope_per_v:
            failures.add("l0_period_slope_failed")

    peak = field.sampled_peak_field()
    return dict(
        status="screen_fail_diagnostic_only" if failures else "screen_pass_diagnostic_only",
        qualification="solver_neutral_sampled_0p5mm_field_diagnostic__native_simion_validation_required",
        mirror_voltages_v=list(voltages), energy_points_v=list(energies), probe_scale_factors=list(scales),
        gamma_target_is_acceptance_gate=gamma_target_is_acceptance_gate, directions=directions,
        full_two_mirror_period_us=periods, normalized_period_slopes_per_v=slopes,
        sampled_peak_field=peak, hard_gate_failures=sorted(failures),
        selection_metrics=dict(
            maximum_absolute_Tbar_xx_us_per_mm2=max(absolute_tbars, default=None if early else 0.),
            minimum_transverse_stability_margin=min(margins, default=None if early else math.inf),
            sampled_peak_field_v_per_mm=peak["magnitude_v_per_mm"],
            maximum_absolute_mirror_voltage_v=max(map(abs, voltages[1:])),
            maximum_gamma_target_residual_degrees=max(gamma_residuals, default=None if early else 0.)),
        **(dict(screen_stage="nominal_energy_largest_probe_preflight", preflight=preflight) if early else {}),
    )


def _rank_screened_members(reports, eligible, *, metric_tolerances):
    """The same four-metric ranking for strict passes and provisionally eligible roots."""
    tolerances = tuple(map(float, metric_tolerances))
    order = (("maximum_absolute_Tbar_xx_us_per_mm2", False), ("minimum_transverse_stability_margin", True),
             ("sampled_peak_field_v_per_mm", False), ("maximum_absolute_mirror_voltage_v", False))
    if len(tolerances) != len(order) or any(not 0 <= tolerance < math.inf for tolerance in tolerances):
        raise RealFieldL1Error("ranking needs four finite nonnegative metric tolerances")
    survivors = list(eligible)
    stages = []
    for (name, maximize), tolerance in zip(order, tolerances, strict=True):
        if not survivors:
            break
        values = {index: float(reports[index]["selection_metrics"][name]) for index in survivors}
        if not all(map(math.isfinite, values.values())):
            raise RealFieldL1Error("ranking metric is non-finite: " + name)
        best = (max if maximize else min)(values.values())
        survivors = [index for index, value in values.items() if abs(value - best) <= tolerance]
        stages.append(dict(metric=name, maximize=maximize, best=best, tolerance=tolerance,
                           retained_member_indices=survivors))
    return dict(status="selected_for_native_validation_diagnostic_only" if survivors else "no_member_passed_screen",
                qualification="ranking_only__not_a_native_simion_or_candidate_qualification",
                selection_order=[name for name, _ in order], stages=stages, selected_member_indices=survivors,
                primary_member_index=min(survivors) if survivors else None, tie_retained=len(survivors) > 1)


def _rank_fixed_grid_validation_candidates(reports, *, metric_tolerances):
    """Rank otherwise physical roots without treating deferred convergence as a pass."""
    eligible, deferred = [], {}
    for index, report in enumerate(reports):
        failures = report["hard_gate_failures"]
        if not isinstance(failures, list) or any(not isinstance(reason, str) for reason in failures):
            raise RealFieldL1Error("full root screen member has invalid gate failures")
        if (report["status"] == "screen_pass_diagnostic_only" or
                (failures and all(reason.startswith(_FIXED_GRID_DEFERRED_FAILURE_PREFIXES) for reason in failures))):
            eligible.append(index)
            deferred[str(report["source_member_index"])] = list(failures)
    ranking = _rank_screened_members(reports, eligible, metric_tolerances=metric_tolerances)
    selected = [reports[index]["source_member_index"] for index in ranking["selected_member_indices"]]
    return dict(status="selected_for_fixed_0p25mm_native_validation" if selected else "no_fixed_grid_validation_candidate",
                qualification="stage_handoff_only__all_deferred_gates_remain_unpassed",
                eligible_root_indices=[reports[index]["source_member_index"] for index in eligible],
                selected_root_indices=selected, primary_root_index=min(selected) if selected else None,
                deferred_hard_gate_failures_by_root=deferred, ranking=ranking)


def _gamma_sample(
    response_basis: ResponseBasis,
    voltages: Sequence[float],
    *,
    nominal_energy_v: float,
    position_probe_mm: float,
    angle_probe_rad: float,
    largest_scale: float,
    trace_controls: Mapping[str, float],
) -> dict[str, Any]:
    field = CombinedField(response_basis, tuple(float(value) for value in voltages[1:]))
    records = [
        l1_probe_at_energy(
            field, energy_per_charge_v=nominal_energy_v, launch_direction=direction,
            position_probe_mm=position_probe_mm * largest_scale,
            angle_probe_rad=angle_probe_rad * largest_scale,
            trace_controls=trace_controls,
        )
        for direction in (-1, 1)
    ]
    if any(not record["stable"] or record["gamma_degrees"] is None for record in records):
        raise RealFieldL1Error("continuous gamma trial left the stable transverse branch")
    trace_halves = [float(record["trace_half"]) for record in records]
    return {
        "objective_mean_trace_half": sum(trace_halves) / len(trace_halves),
        "directional_trace_half": trace_halves,
        "directional_gamma_degrees": [float(record["gamma_degrees"]) for record in records],
        "directional_stability_margin": [float(record["stability_margin"]) for record in records],
    }


def _screen_sampled_gamma_endpoint(
    source_index: int,
    source_member: Mapping[str, Any],
    *,
    response_basis: ResponseBasis,
    nominal_energy_ev: float,
    position_probe_mm: float,
    angle_probe_rad: float,
    largest_probe_scale: float,
    trace_controls: Mapping[str, float],
) -> dict[str, Any]:
    member = dict(source_member)
    member["source_index"] = int(source_index)
    try:
        gamma = _gamma_sample(
            response_basis,
            member["mirror_voltages_v"],
            nominal_energy_v=nominal_energy_ev,
            position_probe_mm=position_probe_mm,
            angle_probe_rad=angle_probe_rad,
            largest_scale=largest_probe_scale,
            trace_controls=trace_controls,
        )
    except RealFieldL1Error as exc:
        member["field_consistent_endpoint_status"] = "gamma_preflight_failed"
        member["gamma_preflight_error"] = str(exc)
        return member
    member["field_consistent_endpoint_status"] = "stable_gamma_preflight_complete"
    member["gamma_objective"] = float(gamma["objective_mean_trace_half"])
    member["gamma_preflight"] = gamma
    return member


def _refine_sampled_gamma_bracket(
    bracket: tuple[dict[str, Any], dict[str, Any]],
    *,
    axis_basis: AxisFieldResponseBasis,
    response_basis: ResponseBasis,
    energies_ev: tuple[float, ...],
    derivative_step_ev: float,
    voltage_bounds_v: Mapping[str, Sequence[float]],
    slope_gate_per_v: float,
    jacobian_relative_step: float,
    least_squares_relative_tolerance: float,
    maximum_function_evaluations: int,
    position_probe_mm: float,
    angle_probe_rad: float,
    largest_probe_scale: float,
    trace_controls: Mapping[str, float],
    trace_half_tolerance: float,
    e_voltage_tolerance_v: float,
    maximum_root_iterations: int,
) -> dict[str, Any]:
    left, right = bracket
    left_e_voltage_v, right_e_voltage_v = (float(row["mirror_voltages_v"][-1]) for row in bracket)
    source_bracket_member_indices = [int(row["source_index"]) for row in bracket]
    left_gamma_objective, right_gamma_objective = (float(row["gamma_objective"]) for row in bracket)
    if not left_e_voltage_v < right_e_voltage_v or left_gamma_objective * right_gamma_objective >= 0.0:
        raise RealFieldL1Error("gamma root bracket is invalid")
    history = []
    best_abs_gamma_objective, best_member, best_gamma = math.inf, None, None
    previous_updated_side, consecutive_same_side_updates = None, 0
    for iteration in range(maximum_root_iterations):
        trial_e_voltage_v = (
            (left_e_voltage_v * right_gamma_objective - right_e_voltage_v * left_gamma_objective)
            / (right_gamma_objective - left_gamma_objective)
        )
        if not left_e_voltage_v < trial_e_voltage_v < right_e_voltage_v or consecutive_same_side_updates >= 2:
            trial_e_voltage_v = 0.5 * (left_e_voltage_v + right_e_voltage_v)
        fraction = (trial_e_voltage_v - left_e_voltage_v) / (right_e_voltage_v - left_e_voltage_v)
        interpolated_bcd_seed_v = [
            (1.0 - fraction) * float(left["mirror_voltages_v"][index])
            + fraction * float(right["mirror_voltages_v"][index])
            for index in range(1, 4)
        ]
        member = solve_fixed_e_l0_member(
            axis_basis, e_voltage_v=trial_e_voltage_v, start_bcd_v=interpolated_bcd_seed_v,
            energies_v=energies_ev, derivative_step_v=derivative_step_ev,
            bounds=voltage_bounds_v, slope_gate_per_v=slope_gate_per_v,
            jacobian_relative_step=jacobian_relative_step,
            least_squares_relative_tolerance=least_squares_relative_tolerance,
            maximum_function_evaluations=maximum_function_evaluations,
        )
        if not member["l0_feasible"]:
            return dict(member, status="coarse_gamma_root_rejected", gamma_root=None,
                        root_history=history, source_bracket_member_indices=source_bracket_member_indices,
                        terminal_e_voltage_bracket_width_v=right_e_voltage_v - left_e_voltage_v,
                        failure_reason="gamma continuation trial left the L0 family")
        gamma = _gamma_sample(
            response_basis, member["mirror_voltages_v"], nominal_energy_v=energies_ev[1],
            position_probe_mm=position_probe_mm, angle_probe_rad=angle_probe_rad,
            largest_scale=largest_probe_scale, trace_controls=trace_controls,
        )
        trial_gamma_objective = float(gamma["objective_mean_trace_half"])
        history.append(dict(iteration=iteration, mirror_E_v=trial_e_voltage_v, objective_mean_trace_half=trial_gamma_objective,
                            directional_gamma_degrees=gamma["directional_gamma_degrees"],
                            maximum_abs_l0_slope_per_v=max(map(abs, member["normalized_period_slopes_per_v"]))))
        if abs(trial_gamma_objective) < best_abs_gamma_objective:
            best_abs_gamma_objective = abs(trial_gamma_objective)
            best_member, best_gamma = member, gamma
        converged = abs(trial_gamma_objective) <= trace_half_tolerance
        if left_gamma_objective * trial_gamma_objective < 0.0:
            right_e_voltage_v, right_gamma_objective, right = trial_e_voltage_v, trial_gamma_objective, member
            updated_side = "right"
        else:
            left_e_voltage_v, left_gamma_objective, left = trial_e_voltage_v, trial_gamma_objective, member
            updated_side = "left"
        consecutive_same_side_updates = consecutive_same_side_updates + 1 if updated_side == previous_updated_side else 1
        previous_updated_side = updated_side
        if converged or right_e_voltage_v - left_e_voltage_v <= e_voltage_tolerance_v:
            break
    if best_member is None or best_gamma is None:
        raise RealFieldL1Error("gamma root refinement produced no trial")
    converged = abs(float(best_gamma["objective_mean_trace_half"])) <= trace_half_tolerance
    return dict(
        status="coarse_gamma_root_found" if converged else "coarse_gamma_root_not_converged",
        l0_feasible=converged, gamma_root=best_gamma, root_history=history,
        source_bracket_member_indices=source_bracket_member_indices,
        terminal_e_voltage_bracket_width_v=right_e_voltage_v - left_e_voltage_v,
        **{name: best_member[name] for name in ("mirror_voltages_v", "normalized_period_slopes_per_v",
                                               "reduced_periods_mm_per_sqrt_v", "turning_points_mm")},
    )


def refine_sampled_gamma_family(
    *,
    sampled_potential_axis: AxisResponseBasis,
    axis_basis: AxisFieldResponseBasis,
    response_basis: ResponseBasis,
    family: Mapping[str, Any],
    l1: Mapping[str, Any],
    real: Mapping[str, Any],
    trace_controls: Mapping[str, float],
    workers: int = 1,
) -> dict[str, Any]:
    """Refine and screen a verified, ordered sampled L0 family; never qualify native operation.

    The caller authenticates the five-region response bases and the contracted
    L0 family/controls. This function does not choose or regenerate that family.
    """
    if type(workers) is not int or workers < 1:
        raise RealFieldL1Error("L1 screen workers must be a positive integer")
    if (family["axis_period_authority"] != "integrated_piecewise_linear_sampled_Ez"
            or family["axis_basis_schema_version"] != 2
            or real["axis_period_authority_source"]
            != "mirror.theory_requirements.real_3d_l0_voltage_family_profile.axis_period_authority"):
        raise RealFieldL1Error("real-field L0/L1 axis propagation authority is unsupported")
    centres = np.flatnonzero(response_basis.x_mm == 0.0)
    if (len(centres) != 1 or not np.array_equal(sampled_potential_axis.z_mm, response_basis.z_mm)
            or not np.array_equal(axis_basis.z_mm, response_basis.z_mm)
            or sampled_potential_axis.normalization_v != response_basis.normalization_v
            or axis_basis.normalization_v != response_basis.normalization_v):
        raise RealFieldL1Error("axis and transverse response grids or normalizations differ")
    x0 = int(centres[0])
    max_v_error = float(np.max(np.abs(sampled_potential_axis.response_v - response_basis.potential_v[x0])))
    max_ez_error = float(np.max(np.abs(axis_basis.ez_response_v_per_mm - response_basis.field_v_per_mm[x0, :, :, 2])))
    for value, key in ((max_v_error, "maximum_axis_potential_node_mismatch_v"),
                       (max_ez_error, "maximum_axis_field_node_mismatch_v_per_mm")):
        if not math.isfinite(value) or not (0 <= value <= float(real[key]) < math.inf):
            raise RealFieldL1Error("axis and transverse node responses differ: " + key)

    energies = tuple(float(value) for value in family["energy_centers_ev"])
    scales = tuple(float(value) for value in l1["probe_convergence_scale_factors"])
    target_tolerance = float(l1["maximum_gamma_target_residual_degrees"])
    e_tolerance = float(l1["e_voltage_root_tolerance_v"])
    iterations = l1["maximum_root_iterations"]
    if (len(energies) != 3 or tuple(sorted(set(energies))) != energies
            or any(not math.isfinite(value) or value <= 0 for value in energies)
            or len(scales) != 3 or tuple(sorted(set(scales))) != scales
            or any(not math.isfinite(value) or value <= 0 for value in scales)
            or float(l1["target_gamma_degrees"]) != 90.0 or not (0 < target_tolerance < 90)
            or not math.isfinite(e_tolerance) or e_tolerance <= 0
            or type(iterations) is not int or iterations < 1):
        raise RealFieldL1Error("coarse gamma refinement controls are invalid")
    members = family["members"]
    if (not isinstance(members, list) or any(not isinstance(member, Mapping) for member in members)
            or family["feasible_member_count"] != sum(row.get("l0_feasible") is True for row in members)):
        raise RealFieldL1Error("L0 family feasible-member inventory differs")
    feasible = [(index, row) for index, row in enumerate(members) if row.get("l0_feasible") is True]
    for _, row in feasible:
        voltages = row["mirror_voltages_v"]
        if (len(voltages) != 5 or voltages[0] != 0 or not all(math.isfinite(value) for value in voltages)):
            raise RealFieldL1Error("L0 family member lacks exact grounded A and four finite B–E voltages")
    position = float(l1["position_probe_mm"])
    angle = float(l1["angle_probe_rad"])
    def endpoint(item):
        index, row = item
        return _screen_sampled_gamma_endpoint(
            index, row, response_basis=response_basis, nominal_energy_ev=energies[1],
            position_probe_mm=position, angle_probe_rad=angle, largest_probe_scale=scales[-1],
            trace_controls=trace_controls,
        )
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="mr-l1") as pool:
        endpoints = list(pool.map(endpoint, feasible))
    stable = sorted(
        (row for row in endpoints if row["field_consistent_endpoint_status"] == "stable_gamma_preflight_complete"),
        key=lambda row: row["mirror_voltages_v"][-1],
    )
    original_e = [float(row["mirror_voltages_v"][-1]) for row in members]
    brackets = [(left, right) for left, right in zip(stable, stable[1:], strict=False)
                if left["gamma_objective"] * right["gamma_objective"] < 0
                and not any(left["mirror_voltages_v"][-1] < e < right["mirror_voltages_v"][-1]
                            for e in original_e)]
    if not brackets:
        raise RealFieldL1Error("field-consistent real-field family contains no stable gamma root bracket")
    trace_tolerance = math.sin(math.radians(target_tolerance))
    step = float(family["period_slope_derivative_step_ev"])
    slope_gate = float(family["maximum_abs_normalized_period_slope_per_v"])
    numerics = family["numerics"]
    def refine(bracket):
        return _refine_sampled_gamma_bracket(
            bracket, axis_basis=axis_basis, response_basis=response_basis, energies_ev=energies,
            derivative_step_ev=step, voltage_bounds_v=family["voltage_bounds_v"], slope_gate_per_v=slope_gate,
            jacobian_relative_step=float(numerics["voltage_jacobian_relative_step"]),
            least_squares_relative_tolerance=float(numerics["least_squares_relative_tolerance"]),
            maximum_function_evaluations=int(numerics["maximum_function_evaluations_per_e_slice"]),
            position_probe_mm=position, angle_probe_rad=angle, largest_probe_scale=scales[-1],
            trace_controls=trace_controls, trace_half_tolerance=trace_tolerance,
            e_voltage_tolerance_v=e_tolerance, maximum_root_iterations=iterations,
        )
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="mr-gamma") as pool:
        roots = list(pool.map(refine, brackets))
    metrics = real["ranking_metric_tolerances"]
    metric_tolerances = tuple(float(metrics[key]) for key in (
        "absolute_Tbar_xx_us_per_mm2", "minimum_stability_margin",
        "sampled_peak_field_v_per_mm", "maximum_absolute_mirror_voltage_v",
    ))
    reports = []
    for index, root in enumerate(roots):
        if root["l0_feasible"] is not True:
            continue
        voltages = root["mirror_voltages_v"]
        try:
            report = evaluate_member(
                response_basis, voltages, energy_points_v=energies, period_slope_derivative_step_v=step,
                probe_scale_factors=scales, position_probe_mm=position, angle_probe_rad=angle,
                trace_controls=trace_controls, target_gamma_degrees=90.,
                maximum_gamma_target_residual_degrees=target_tolerance,
                maximum_adjacent_gamma_change_degrees=float(l1["maximum_adjacent_gamma_change_degrees"]),
                maximum_adjacent_relative_tbar_change=float(l1["maximum_adjacent_relative_Tbar_change"]),
                tbar_relative_change_absolute_floor_us_per_mm2=float(
                    real["tbar_relative_change_absolute_floor_us_per_mm2"]),
                minimum_stability_margin=float(real["minimum_stability_margin"]),
                maximum_abs_normalized_period_slope_per_v=slope_gate, gamma_target_is_acceptance_gate=True,
            )
        except RealFieldL1Error as exc:
            report = dict(status="screen_fail_diagnostic_only",
                          screen_stage="trajectory_exception",
                          qualification="solver_neutral_sampled_0p5mm_field_diagnostic__native_simion_validation_required",
                          mirror_voltages_v=list(voltages),
                          hard_gate_failures=["trajectory_or_field_domain_failed"], failure_reason=str(exc))
        report["source_member_index"] = index
        reports.append(report)
    strict = [index for index, report in enumerate(reports) if report['status'] == 'screen_pass_diagnostic_only']
    ranking = _rank_screened_members(reports, strict, metric_tolerances=metric_tolerances)
    ranking["selected_source_member_indices"] = [
        reports[index]["source_member_index"] for index in ranking["selected_member_indices"]
    ]
    full_screen = dict(members=reports, ranking=ranking)
    return dict(
        status="coarse_0p5mm_roots_screened__fixed_candidate_0p25mm_validation_pending",
        qualification="coarse_family_selection_only__not_native_simion_or_candidate_qualification",
        gamma_root_coordinate="mean directional trace_half = 0 at nominal energy",
        axis_period_authority=family["axis_period_authority"],
        maximum_axis_potential_node_mismatch_v=max_v_error,
        maximum_axis_field_node_mismatch_v_per_mm=max_ez_error,
        directional_gamma_acceptance_gate_degrees=target_tolerance,
        adjacent_scale_gamma_convergence_gate_degrees=float(l1["maximum_adjacent_gamma_change_degrees"]),
        trace_half_root_tolerance=trace_tolerance,
        bracket_count=len(brackets),
        field_consistent_endpoints=endpoints,
        roots=roots,
        full_root_screen=full_screen,
        fixed_0p25mm_validation_candidates=_rank_fixed_grid_validation_candidates(
            reports, metric_tolerances=metric_tolerances),
    )
