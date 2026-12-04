"""Axial focusability falsification on the exact ideal-field oracle.

This module deliberately reduces a recorded source to its declared OA axial
``z, v_z`` coordinates.  It is a low-cost gate, not a replacement for the
full 6D/3D verification required in downstream instrument verification.  No detector result is read.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Callable

import numpy as np
from numpy.typing import NDArray
from scipy.stats import spearmanr

from msplatform.assembly.models.oa_tof.conditional_focusability import (
    FocusabilityProblem,
    evaluate_focusability,
    fit_source_condition_model,
    stack_focusability_problems,
)
from msplatform.components.orthogonal_accelerator.three_zone_ideal_theory import (
    AffineSource,
    OuterGeometry,
    derive_first_order_focus_drift,
    derive_three_zone_state,
)
from msplatform.assembly.models.oa_tof.ideal_time_of_flight import (
    InnerSolution,
    ReflectronGeometry,
    compute_time_derivatives,
    exact_total_normalized_time_from_state,
)


@dataclass(frozen=True)
class AxialFocusSource:
    """Recorded axial reduction and its detector-blind cohort membership."""

    source_id: str
    particle_ids: NDArray[np.int64]
    z_mm: NDArray[np.float64]
    vz_m_per_s: NDArray[np.float64]
    roles: NDArray[np.str_]
    selected_degree: int
    mass_to_charge_th: float
    release_position_mm: float


@dataclass(frozen=True)
class AxialFocusDesign:
    """Exact three-zone oracle controls; eta is omitted for the two-zone arm."""

    source: AffineSource
    outer: OuterGeometry
    reflectron: ReflectronGeometry
    inner: InnerSolution
    include_eta: bool
    parameter_scale: NDArray[np.float64]


def _source_manifold(source: AxialFocusSource) -> tuple[AffineSource, Callable[[NDArray[np.float64]], NDArray[np.float64]]]:
    """Fit the C1-selected axial mean using development plus validation only."""

    selection = np.isin(source.roles, ("development", "validation"))
    fitted = fit_source_condition_model(
        source.z_mm[selection, None], source.vz_m_per_s[selection, None],
        condition_names=("z_mm",), state_names=("vz_m_per_s",),
        degree=source.selected_degree,
    )
    center_z = float(np.mean(source.z_mm[selection]))
    step = max(1e-5, 1e-4 * float(np.std(source.z_mm[selection])))
    mean = lambda z: fitted.predict_mean(np.asarray(z, dtype=float).reshape(-1, 1))[:, 0]
    slope = float((mean(np.asarray([center_z + step]))[0] - mean(np.asarray([center_z - step]))[0]) / (2.0 * step))
    center_velocity = float(mean(np.asarray([center_z]))[0])
    manifold = AffineSource.from_velocity(
        mass_to_charge_th=source.mass_to_charge_th,
        center_extraction_position_mm=source.release_position_mm,
        center_velocity_m_per_s=center_velocity,
        velocity_slope_m_per_s_per_mm=slope,
    )
    return manifold, mean


def _controls(design: AxialFocusDesign) -> NDArray[np.float64]:
    values = [design.inner.stage1_voltage_drop_v, design.inner.stage2_field_v_per_mm]
    if design.include_eta:
        values.append(design.inner.eta)
    return np.asarray(values, dtype=float)


def _inner_from_controls(design: AxialFocusDesign, values: NDArray[np.float64]) -> InnerSolution:
    if values.size != (3 if design.include_eta else 2):
        raise ValueError("control dimension differs from the selected architecture")
    return InnerSolution(values[0], values[1], values[2] if design.include_eta else 0.0)


def _derivative(function: Callable[[NDArray[np.float64]], NDArray[np.float64]], point: NDArray[np.float64], step: NDArray[np.float64]) -> NDArray[np.float64]:
    """Return a centered finite-difference Jacobian with caller-frozen steps."""

    value = np.asarray(function(point), dtype=float)
    result = np.empty((value.size, point.size), dtype=float)
    for index, delta in enumerate(step):
        if not math.isfinite(float(delta)) or delta <= 0.0:
            raise ValueError("finite-difference steps must be finite and positive")
        plus, minus = point.copy(), point.copy()
        plus[index] += delta
        minus[index] -= delta
        result[:, index] = (function(plus) - function(minus)) / (2.0 * delta)
    return result


def _design_state(design: AxialFocusDesign, controls: NDArray[np.float64]):
    inner = _inner_from_controls(design, controls)
    state = derive_three_zone_state(design.source, design.outer, inner.eta)
    drift = derive_first_order_focus_drift(design.source, state)
    return state, inner, drift


def _time_gradient(
    design: AxialFocusDesign, controls: NDArray[np.float64], x_mm: float, vz_m_per_s: float
) -> float:
    """Differentiate exact time with respect to an independent axial velocity residual."""

    state, inner, drift = _design_state(design, controls)
    root = design.source.time_scale_s_sqrt_v_per_mm / 1.0e-3
    # ``time_scale`` stores 1e-3*sqrt((m/q)/2), so this recovers the chi factor.
    chi_step = root * 0.5
    chi = vz_m_per_s * root
    plus = exact_total_normalized_time_from_state(state, design.reflectron, inner, x_mm, chi + chi_step, drift)
    minus = exact_total_normalized_time_from_state(state, design.reflectron, inner, x_mm, chi - chi_step, drift)
    return float((plus - minus) / 1.0) * design.source.time_scale_s_sqrt_v_per_mm * 1.0e6


def analytic_time_gradient(
    design: AxialFocusDesign, controls: NDArray[np.float64], x_mm: float, vz_m_per_s: float
) -> float:
    """Return the independent analytic ``d t / d v_z`` of the exact oracle.

    The expression differentiates the direct axial-state timing equation at
    fixed position, rather than differentiating the finite-difference routine.
    It is C2's second derivative path; real-field derivatives remain C3 work.
    """

    state, inner, drift = _design_state(design, controls)
    root = design.source.time_scale_s_sqrt_v_per_mm / 1.0e-3
    chi = vz_m_per_s * root
    energy = state.repeller_v - state.field1_v_per_mm * x_mm + chi**2
    if energy <= max(state.grid1_v, inner.stage1_voltage_drop_v):
        raise ValueError("analytic axial state cannot cross accelerator or reflectron")
    root_energy = math.sqrt(energy)
    root_grid1 = math.sqrt(energy - state.grid1_v)
    root_grid2 = math.sqrt(energy - state.grid2_v)
    root_reflectron = math.sqrt(energy - inner.stage1_voltage_drop_v)
    accelerator_energy_gradient = (
        1.0 / (state.field1_v_per_mm * root_grid1)
        + (1.0 / root_grid2 - 1.0 / root_grid1) / state.field2_v_per_mm
        + (1.0 / root_energy - 1.0 / root_grid2) / state.field3_v_per_mm
        - drift / (2.0 * energy**1.5)
    )
    reflectron_field = inner.stage1_voltage_drop_v / design.reflectron.stage1_length_mm
    reflectron_energy_gradient = (
        2.0 / reflectron_field * (1.0 / root_energy - 1.0 / root_reflectron)
        + 2.0 / inner.stage2_field_v_per_mm / root_reflectron
        - (design.reflectron.upstream_drift_mm + design.reflectron.downstream_drift_mm)
        / (2.0 * energy**1.5)
    )
    normalized_gradient = 2.0 * chi * (
        accelerator_energy_gradient + reflectron_energy_gradient
    ) - 2.0 / state.field1_v_per_mm
    return normalized_gradient * root * design.source.time_scale_s_sqrt_v_per_mm * 1.0e6


def _constraint_values(design: AxialFocusDesign, controls: NDArray[np.float64]) -> NDArray[np.float64]:
    state, inner, _ = _design_state(design, controls)
    derivatives = compute_time_derivatives(design.source, state, design.reflectron, inner)
    return np.asarray((derivatives.d1, derivatives.d2), dtype=float)


def _axial_time_us(
    design: AxialFocusDesign, controls: NDArray[np.float64], x_mm: NDArray[np.float64], vz_m_per_s: NDArray[np.float64]
) -> NDArray[np.float64]:
    state, inner, drift = _design_state(design, controls)
    root = design.source.time_scale_s_sqrt_v_per_mm / 1.0e-3
    normalized = exact_total_normalized_time_from_state(
        state, design.reflectron, inner, x_mm, vz_m_per_s * root, drift
    )
    return np.asarray(normalized, dtype=float) * design.source.time_scale_s_sqrt_v_per_mm * 1.0e6


def _build_problem(
    source: AxialFocusSource, design: AxialFocusDesign, *, weighting_mode: str,
) -> tuple[FocusabilityProblem, dict[str, Any]]:
    """Build one preregistered weighting baseline from identical axial bins."""

    if weighting_mode not in {
        "unweighted", "total_covariance", "source_distribution_weighted",
    }:
        raise ValueError("C2 weighting mode is unsupported")
    manifold, mean = _source_manifold(source)
    design = AxialFocusDesign(manifold, design.outer, design.reflectron, design.inner, design.include_eta, design.parameter_scale)
    controls = _controls(design)
    steps = np.asarray((1.0, 0.01, 0.01)[:controls.size], dtype=float)
    constraints = _derivative(lambda values: _constraint_values(design, values), controls, steps)
    optimization = source.roles == "optimization"
    ordered = np.argsort(source.z_mm[optimization], kind="stable")
    groups = np.array_split(ordered, 4)
    all_z = source.z_mm[optimization]
    all_vz = source.vz_m_per_s[optimization]
    all_residual = all_vz - mean(all_z)
    total_residual_variance = float(np.var(all_residual, ddof=0))
    if not math.isfinite(total_residual_variance) or total_residual_variance <= 0.0:
        raise ValueError("C2 total conditional residual variance is invalid")
    blocks: list[FocusabilityProblem] = []
    derivative_audits: list[dict[str, float]] = []
    mean_time: list[float] = []
    mean_response: list[NDArray[np.float64]] = []
    mean_weight: list[float] = []
    for group in groups:
        z_bin, vz_bin = all_z[group], all_vz[group]
        center_z = float(np.mean(z_bin))
        center_x = source.release_position_mm + center_z - float(np.mean(source.z_mm[np.isin(source.roles, ("development", "validation"))]))
        residual = vz_bin - mean(z_bin)
        variance = max(float(np.var(residual, ddof=0)), 1e-18)
        center_velocity = float(mean(np.asarray([center_z]))[0])
        gradient = _time_gradient(design, controls, center_x, center_velocity)
        response = _derivative(
            lambda values: np.asarray([_time_gradient(design, values, center_x, center_velocity)]),
            controls, steps,
        )
        response_double_step = _derivative(
            lambda values: np.asarray([_time_gradient(design, values, center_x, center_velocity)]),
            controls, 2.0 * steps,
        )
        analytic_gradient = analytic_time_gradient(
            design, controls, center_x, center_velocity
        )
        derivative_audits.append({
            "analytic_gradient_us_per_m_per_s": analytic_gradient,
            "finite_difference_gradient_us_per_m_per_s": gradient,
            "gradient_relative_error": abs(analytic_gradient - gradient) / max(abs(analytic_gradient), 1e-30),
            "design_response_step_platform_relative_error": float(
                np.linalg.norm(response - response_double_step)
                / max(np.linalg.norm(response), 1e-30)
            ),
        })
        blocks.append(FocusabilityProblem(
            time_gradient=np.asarray([gradient]), design_response=response,
            source_factor=np.asarray([[
                1.0 if weighting_mode == "unweighted" else math.sqrt(
                    variance if weighting_mode == "source_distribution_weighted"
                    else total_residual_variance
                )
            ]]),
            constraint_jacobian=constraints, parameter_scale=design.parameter_scale,
            rank_relative_tolerance=1e-10,
        ))
        mean_time.append(float(_axial_time_us(
            design, controls, np.asarray([center_x]), np.asarray([center_velocity])
        )[0]))
        mean_response.append(_derivative(
            lambda values: _axial_time_us(
                design, values, np.asarray([center_x]), np.asarray([center_velocity])
            ),
            controls, steps,
        )[0])
        mean_weight.append(math.sqrt(group.size / all_z.size))
    # The total objective is Var_j[mu_j + h_j delta] plus the conditional
    # thickness contribution above.  Center both mean blocks under their
    # frozen bin weights; an absolute flight-time offset must not steer the
    # source-distribution-weighted focusability objective.
    weights = np.asarray(mean_weight)
    means = np.asarray(mean_time)
    responses = np.asarray(mean_response)
    centered_mean = means - float(np.dot(weights**2, means))
    centered_response = responses - np.sum(weights[:, None]**2 * responses, axis=0)
    blocks.append(FocusabilityProblem(
        time_gradient=weights * centered_mean,
        design_response=weights[:, None] * centered_response,
        source_factor=np.eye(weights.size),
        constraint_jacobian=constraints,
        parameter_scale=design.parameter_scale,
        rank_relative_tolerance=1e-10,
    ))
    stacked = stack_focusability_problems(blocks)
    # C2 is an elimination screen: retain an explicitly local, scaled trust
    # region rather than treating the unconstrained projector minimum as a
    # reachable design.  C3 will establish the real-field trust domain.
    feasible_dimension = stacked.parameter_scale.size - np.linalg.matrix_rank(
        stacked.constraint_jacobian, tol=1e-10 * np.linalg.svd(stacked.constraint_jacobian, compute_uv=False)[0]
    )
    problem = FocusabilityProblem(
        time_gradient=stacked.time_gradient,
        design_response=stacked.design_response,
        source_factor=stacked.source_factor,
        constraint_jacobian=stacked.constraint_jacobian,
        parameter_scale=stacked.parameter_scale,
        lower_eta=np.full(feasible_dimension, -0.5),
        upper_eta=np.full(feasible_dimension, 0.5),
        trust_radius=0.5,
        rank_relative_tolerance=stacked.rank_relative_tolerance,
    )
    return problem, {
        "design": design,
        "controls": controls,
        "steps": steps,
        "mean": mean,
        "derivative_audits": derivative_audits,
        "conditional_mean_bin_time_us": mean_time,
        "total_conditional_residual_variance_m2_per_s2": total_residual_variance,
    }


def evaluate_axial_source_focusability(source: AxialFocusSource, design: AxialFocusDesign) -> dict[str, Any]:
    """Evaluate the ideal axial screen for one source/architecture pair."""

    source_distribution_weighted, metadata = _build_problem(
        source, design, weighting_mode="source_distribution_weighted"
    )
    total_covariance, _ = _build_problem(
        source, design, weighting_mode="total_covariance"
    )
    unweighted, _ = _build_problem(source, design, weighting_mode="unweighted")
    source_distribution_weighted_result = evaluate_focusability(
        source_distribution_weighted
    )
    total_covariance_result = evaluate_focusability(total_covariance)
    unweighted_result = evaluate_focusability(unweighted)
    controls = metadata["controls"]
    test = source.roles == "locked_test"
    train_z = source.z_mm[np.isin(source.roles, ("development", "validation"))]
    x = source.release_position_mm + source.z_mm[test] - float(np.mean(train_z))
    residual = source.vz_m_per_s[test] - metadata["mean"](source.z_mm[test])

    def direct_metrics(trial_controls: NDArray[np.float64]) -> dict[str, float]:
        direct = _axial_time_us(
            metadata["design"], trial_controls, x, source.vz_m_per_s[test]
        )
        direct_mean = _axial_time_us(
            metadata["design"], trial_controls, x, source.vz_m_per_s[test] - residual
        )
        return {
            "locked_exact_conditional_residual_variance_us2": float(
                np.var(direct - direct_mean, ddof=0)
            ),
            "locked_exact_total_variance_us2": float(np.var(direct, ddof=0)),
        }

    def optimized_working_point(
        result: Any,
    ) -> tuple[NDArray[np.float64], dict[str, Any]]:
        trial_controls = controls + design.parameter_scale * (
            result.null_space @ result.eta
        )
        return trial_controls, {
            "prediction": _prediction_dict(result),
            "controls": trial_controls.tolist(),
            **direct_metrics(trial_controls),
        }

    unweighted_controls, unweighted_working_point = optimized_working_point(
        unweighted_result
    )
    total_covariance_controls, total_covariance_working_point = optimized_working_point(
        total_covariance_result
    )
    source_distribution_controls, source_distribution_working_point = (
        optimized_working_point(source_distribution_weighted_result)
    )
    nominal_working_point = {
        "controls": controls.tolist(),
        **direct_metrics(controls),
    }
    b = (
        source_distribution_weighted.source_factor.T
        @ source_distribution_weighted.time_gradient
    )
    a = source_distribution_weighted.source_factor.T @ (
        source_distribution_weighted.design_response
        * source_distribution_weighted.parameter_scale[np.newaxis, :]
    ) @ source_distribution_weighted_result.null_space
    directions: dict[str, dict[str, Any]] = {}
    for name, eta in (
        ("improve", source_distribution_weighted_result.eta),
        ("zero", np.zeros_like(source_distribution_weighted_result.eta)),
        ("worsen", -source_distribution_weighted_result.eta),
    ):
        trial_controls = controls + design.parameter_scale * (
            source_distribution_weighted_result.null_space @ eta
        )
        direct = _axial_time_us(metadata["design"], trial_controls, x, source.vz_m_per_s[test])
        direct_mean = _axial_time_us(metadata["design"], trial_controls, x, source.vz_m_per_s[test] - residual)
        directions[name] = {
            "predicted_total_objective_us2": float(np.dot(b + a @ eta, b + a @ eta)),
            "locked_exact_conditional_residual_us": (direct - direct_mean).tolist(),
            "locked_exact_total_time_us": direct.tolist(),
            "locked_exact_total_variance_us2": float(np.var(direct, ddof=0)),
            "controls": trial_controls.tolist(),
        }
    return {
        "source_id": source.source_id,
        "architecture": "three_zone" if design.include_eta else "two_zone",
        "locked_test_count": int(np.sum(test)),
        "constraint_jacobian": source_distribution_weighted.constraint_jacobian.tolist(),
        "finite_difference_steps": metadata["steps"].tolist(),
        "derivative_audits": metadata["derivative_audits"],
        "total_conditional_residual_variance_m2_per_s2": metadata[
            "total_conditional_residual_variance_m2_per_s2"
        ],
        "nominal": nominal_working_point,
        "unweighted": unweighted_working_point,
        "total_covariance": total_covariance_working_point,
        "source_distribution_weighted": source_distribution_working_point,
        "directions": directions,
    }


def _prediction_dict(result: Any) -> dict[str, Any]:
    return {
        "eta": result.eta.tolist(), "effective_rank": result.effective_rank,
        "singular_values": result.singular_values.tolist(),
        "condition_number": result.condition_number,
        "initial_conditional_variance": result.initial_conditional_variance,
        "predicted_conditional_variance": result.predicted_conditional_variance,
        "local_reference_minimum": result.local_reference_minimum,
        "focusability_fraction": result.focusability_fraction,
        "active_constraints": list(result.active_constraints),
        "constraint_residual_norm": result.constraint_residual_norm,
        "rank_tolerance": result.rank_tolerance,
    }


def _direction_summary(rows: list[dict[str, Any]], *, bootstrap_seed: int, replicates: int) -> dict[str, Any]:
    predicted: list[float] = []
    observed: list[float] = []
    total_time_samples: list[np.ndarray] = []
    for row in rows:
        if row["architecture"] != "three_zone":
            continue
        for direction in ("improve", "zero", "worsen"):
            record = row["directions"][direction]
            residual = np.asarray(record.pop("locked_exact_conditional_residual_us"), dtype=float)
            total_time = np.asarray(record.pop("locked_exact_total_time_us"), dtype=float)
            predicted.append(float(record["predicted_total_objective_us2"]))
            observed.append(float(np.var(total_time, ddof=0)))
            total_time_samples.append(total_time)
            record["locked_exact_conditional_residual_variance_us2"] = float(np.var(residual, ddof=0))
            record["locked_exact_total_variance_us2"] = observed[-1]
    correlation = float(spearmanr(predicted, observed).statistic)
    generator = np.random.default_rng(bootstrap_seed)
    samples: list[float] = []
    for _ in range(replicates):
        bootstrap_variance = [
            float(np.var(values[generator.integers(0, values.size, values.size)], ddof=0))
            for values in total_time_samples
        ]
        samples.append(float(spearmanr(predicted, bootstrap_variance).statistic))
    return {
        "three_zone_direction_count": len(predicted),
        "spearman_point_estimate": correlation,
        "spearman_bootstrap_lower_95": float(np.quantile(samples, 0.025)),
        "bootstrap_replicates": replicates,
    }


def _target_gates(
    *, target: str, base_gates: dict[str, bool],
    source_distribution_beats_simple_baselines: bool,
) -> dict[str, bool]:
    """Select a preregistered claim gate without silently changing evidence."""

    if target == "source_weighted_focus_prediction":
        return {
            **base_gates,
            "source_distribution_weighted_locked_exact_better_than_simple_baselines": bool(
                source_distribution_beats_simple_baselines
            ),
        }
    if target == "additional_control_direction":
        return base_gates
    raise ValueError("axial claim target is unsupported")


def evaluate_axial_focusability(sources, designs, *, bootstrap_seed=20260825, bootstrap_replicates=200, claim_target="source_weighted_focus_prediction"):
    """Evaluate two explicit axial sources and two designs; no source files are read."""
    if len(sources) != 2 or len(designs) != 2:
        raise ValueError("axial focusability requires two sources and two designs")
    if bootstrap_replicates < 1:
        raise ValueError("bootstrap_replicates must be positive")
    two_zone, three_zone = designs
    if two_zone.include_eta or not three_zone.include_eta:
        raise ValueError("axial focusability requires two-zone then three-zone designs")
    if len({source.source_id for source in sources}) != 2:
        raise ValueError("axial comparison requires two distinct source conditions")
    rows = [evaluate_axial_source_focusability(source, design) for source in sources for design in (two_zone, three_zone)]
    derivative_error = max(
        max(item["gradient_relative_error"] for item in row["derivative_audits"])
        for row in rows
    )
    response_platform_error = max(
        max(item["design_response_step_platform_relative_error"] for item in row["derivative_audits"])
        for row in rows
    )
    direction = _direction_summary(rows, bootstrap_seed=bootstrap_seed, replicates=bootstrap_replicates)
    source_distribution_beats_simple_baselines = all(
        row["directions"]["improve"]["locked_exact_total_variance_us2"]
        < min(
            row[baseline]["locked_exact_total_variance_us2"]
            for baseline in ("nominal", "unweighted", "total_covariance")
        )
        for row in rows if row["architecture"] == "three_zone"
    )
    base_gates = {
        "independent_g_derivative_le_1_percent": bool(derivative_error <= 0.01),
        "G_step_platform_le_1_percent": bool(response_platform_error <= 0.01),
        "direction_spearman_ge_0p7": bool(direction["spearman_point_estimate"] >= 0.7),
        "direction_bootstrap_lower_gt_zero": bool(direction["spearman_bootstrap_lower_95"] > 0.0),
        "two_zone_is_zero_control_reference": bool(all(
            row["source_distribution_weighted"]["prediction"]["effective_rank"] == 0
            for row in rows if row["architecture"] == "two_zone"
        )),
    }
    gates = _target_gates(
        target=claim_target,
        base_gates=base_gates,
        source_distribution_beats_simple_baselines=(
            source_distribution_beats_simple_baselines
        ),
    )
    conclusion = "PASS_CONTINUE" if all(gates.values()) else "INCONCLUSIVE_REVISE"
    claims_supported = (
        [
            "Within the frozen ideal axial oracle, the constrained two-zone "
            "control space has zero remaining D1/D2-preserving direction while "
            "the three-zone arm has one source-weighted direction."
        ]
        if claim_target == "source_weighted_focus_prediction" else [
            "Within the frozen ideal axial oracle and two frozen source "
            "conditions, the three-zone D1/D2-preserving direction has a "
            "locked improve/zero/worsen ordering while the two-zone reference "
            "has no remaining local control direction."
        ]
    )
    return {"conclusion": conclusion, "metrics": {"claim_target": claim_target, "maximum_g_derivative_relative_error": derivative_error, "maximum_G_step_platform_relative_error": response_platform_error, "direction_prediction": direction, "gates": gates, "rows": rows}, "failures": [name for name, passed in gates.items() if not passed], "claims_supported": claims_supported}
