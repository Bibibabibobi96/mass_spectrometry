"""One shared OA–TOF root, physical-audit, finite-width and ranking implementation.

Callers prepare independent physical contracts and declared numerical policy;
this module reads no files, receipts, campaign identities or execution state.
"""
from __future__ import annotations
import math
from collections import Counter
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

import numpy as np

from msplatform.analysis.peak_metrics import (
    compute_peak_metrics,
)
from msplatform.assembly.models.oa_tof.ideal_root_solver import (
    JacobianAudit,
    JacobianLimits,
    JacobianSettings,
    RootBounds,
    RootCandidate,
    RootCollection,
    RootSearchSettings,
    RootSeed,
    TwoZoneRootBounds,
    TwoZoneRootSearchSettings,
    TwoZoneRootSeed,
    audit_scaled_jacobian,
    audit_two_zone_jacobian,
    collect_three_zone_roots,
    collect_two_zone_roots,
)
from msplatform.components.orthogonal_accelerator.three_zone_ideal_theory import (
    AffineSource,
    OuterGeometry,
    derive_three_zone_state,
)
from msplatform.assembly.models.oa_tof.ideal_time_of_flight import (
    InnerSolution,
    PhysicsGateLimits,
    ReflectronGeometry,
    build_exact_cohort,
)


RANKING_TUPLE = (
    "contrast_tier_index",
    "boundary_limited",
    "target_gate_failed",
    "sigma_2p2_population_ns",
    "fwhm_2p2_ns",
    "sigma_1p0_population_ns",
    "jacobian_condition",
    "d1_mm",
    "l23_mm",
    "delta_v1_v",
    "lambda",
)



@dataclass(frozen=True)
class ThreeZoneNumerics:
    source: AffineSource
    reflectron: ReflectronGeometry
    mass_to_charge_th: float
    nominal_energy_per_charge_v: float
    physics_limits: PhysicsGateLimits
    root_policy: Mapping[str, Any]
    scientific_gates: Mapping[str, Any]
    sampling_policy: Mapping[str, Any]
    theory_domain: Mapping[str, Any]
    ranking_policy: Mapping[str, Any]
    branch_reference_id: str | None = None
    branch_reference_inner: InnerSolution | None = None


@dataclass(frozen=True)
class RowEvaluation:
    record: dict[str, Any]
    outer: dict[str, float]
    inner: InnerSolution | None
    metrics: dict[str, Any] | None
    contrast: float
    boundary_limited: bool
    jacobian_condition: float
    target_gate_failed: bool

    @property
    def eligible(self) -> bool:
        return self.record["row_status"] == "accepted_unique_root"

def _outer(context: ThreeZoneNumerics, values: Mapping[str, Any]) -> OuterGeometry:
    return OuterGeometry(
        zone1_length_mm=float(values["d1_mm"]),
        downstream_length_mm=float(values["l23_mm"]),
        split_fraction=float(values["lambda"]),
        zone1_voltage_drop_v=float(values["delta_v1_v"]),
        nominal_energy_per_charge_v=float(
            context.nominal_energy_per_charge_v
        ),
    )

def _outer_dict(values: Mapping[str, Any]) -> dict[str, float]:
    return {
        "d1_mm": float(values["d1_mm"]),
        "l23_mm": float(values["l23_mm"]),
        "lambda": float(values["lambda"]),
        "delta_v1_v": float(values["delta_v1_v"]),
    }

def _jacobian_limits(context: ThreeZoneNumerics) -> JacobianLimits:
    root = context.root_policy
    composite = root["post_root_composite_audit"]
    gates = context.scientific_gates
    return JacobianLimits(
        root_residual_absolute_max=float(
            gates["maximum_scaled_derivative_residual"]
        ),
        minimum_reciprocal_condition=float(root["minimum_reciprocal_condition"]),
        maximum_condition_number=float(gates["maximum_scaled_jacobian_condition"]),
        maximum_jacobian_stability_relative_error=float(
            composite["maximum_cross_step_relative_change"]
        ),
        minimum_gamma3_uncertainty_multiple=float(
            root["minimum_gamma3_uncertainty_multiple"]
        ),
    )

def _jacobian_settings(context: ThreeZoneNumerics, step: float) -> JacobianSettings:
    return JacobianSettings(
        eta_scale=math.log(10.0),
        step_u=step,
        step_f=step,
        step_eta_hat=step,
        stability_step_multiplier=2.0,
        rank_relative_tolerance=float(
            context.root_policy["rank_relative_tolerance"]
        ),
    )

def _root_settings(
    context: ThreeZoneNumerics, *, three_zone: bool
) -> RootSearchSettings | TwoZoneRootSearchSettings:
    root = context.root_policy
    bounds = root["scaled_bounds"]
    common = {
        "convergence_tolerance": float(root["newton_convergence_tolerance"]),
        "maximum_iterations": int(root["maximum_iterations"]),
        "maximum_backtracks": int(root["maximum_backtracks"]),
        "cluster_distance": float(root["root_cluster_scaled_distance"]),
        "jacobian": _jacobian_settings(
            context, float(root["newton_central_difference_step"])
        ),
        "limits": _jacobian_limits(context),
    }
    two_seeds = tuple(
        TwoZoneRootSeed(float(seed[0]), float(seed[1]))
        for seed in root["two_zone_seeds"]
    )
    if not three_zone:
        return TwoZoneRootSearchSettings(
            seeds=two_seeds,
            bounds=TwoZoneRootBounds(
                float(bounds["u"]["minimum"]),
                float(bounds["u"]["maximum"]),
                float(bounds["f"]["minimum"]),
                float(bounds["f"]["maximum"]),
            ),
            **common,
        )
    seeds = tuple(
        RootSeed(seed.u, seed.f, float(eta_hat))
        for eta_hat in root["eta_hat_seeds"]
        for seed in two_seeds
    )
    return RootSearchSettings(
        seeds=seeds,
        bounds=RootBounds(
            float(bounds["u"]["minimum"]),
            float(bounds["u"]["maximum"]),
            float(bounds["f"]["minimum"]),
            float(bounds["f"]["maximum"]),
            float(bounds["eta_hat"]["minimum"]),
            float(bounds["eta_hat"]["maximum"]),
        ),
        **common,
    )

def _collect(
    context: ThreeZoneNumerics, outer: OuterGeometry, *, three_zone: bool
) -> RootCollection:
    sampling = context.sampling_policy
    if 2.2 not in [float(value) for value in sampling["source_full_widths_mm"]]:
        raise ValueError("numeric context must include the 2.2 mm primary width")
    common = {
        "width_mm": 2.2,
        "cohort_sample_count": int(sampling["primary_sample_count"]),
        "physics_limits": context.physics_limits,
    }
    settings = _root_settings(context, three_zone=three_zone)
    if three_zone:
        if not isinstance(settings, RootSearchSettings):
            raise AssertionError("three-zone root settings type differs")
        return collect_three_zone_roots(
            context.source, outer, context.reflectron, settings=settings, **common
        )
    if not isinstance(settings, TwoZoneRootSearchSettings):
        raise AssertionError("two-zone root settings type differs")
    return collect_two_zone_roots(
        context.source, outer, context.reflectron, settings=settings, **common
    )

def _audit_summary(audit: JacobianAudit) -> dict[str, Any]:
    return {
        "root_residual_infinity_norm": audit.residuals.infinity_norm,
        "numerical_rank": audit.numerical_rank,
        "condition_number": audit.condition_number,
        "reciprocal_condition": audit.reciprocal_condition,
        "jacobian_stability_relative_error": (
            audit.jacobian_stability_relative_error
        ),
        "gamma3_scaled": audit.gamma3_scaled,
        "gamma3_step_uncertainty": audit.gamma3_step_uncertainty,
        "passed": audit.passed,
    }

def _post_root_audits(
    context: ThreeZoneNumerics,
    outer: OuterGeometry,
    candidate: RootCandidate,
    *,
    three_zone: bool,
) -> tuple[bool, float, dict[str, Any]]:
    composite = context.root_policy["post_root_composite_audit"]
    declared = tuple(float(value) for value in composite["central_difference_steps_h"])
    if declared != (0.00005, 0.0001, 0.0002):
        raise ValueError("post_root_audit_steps differ from frozen v1 identity")
    source = context.source
    reflectron = context.reflectron
    limits = _jacobian_limits(context)
    audits: list[JacobianAudit] = []
    for step in (0.00005, 0.0001):
        settings = _jacobian_settings(context, step)
        audit = (
            audit_scaled_jacobian(
                source,
                outer,
                reflectron,
                candidate.inner,
                width_mm=2.2,
                settings=settings,
                limits=limits,
            )
            if three_zone
            else audit_two_zone_jacobian(
                source,
                outer,
                reflectron,
                candidate.inner,
                width_mm=2.2,
                settings=settings,
                limits=limits,
            )
        )
        audits.append(audit)
    jacobian_variation = max(
        audit.jacobian_stability_relative_error for audit in audits
    )
    gamma_variations: list[float] = []
    if three_zone:
        for audit in audits:
            if audit.gamma3_scaled is None or audit.gamma3_step_uncertainty is None:
                gamma_variations.append(math.inf)
            else:
                gamma_variations.append(
                    audit.gamma3_step_uncertainty
                    / max(abs(audit.gamma3_scaled), np.finfo(float).tiny)
                )
    gamma_variation = max(gamma_variations, default=0.0)
    limit = float(composite["maximum_cross_step_relative_change"])
    passed = (
        candidate.evaluation.gates.passed
        and all(audit.passed for audit in audits)
        and jacobian_variation <= limit
        and gamma_variation <= limit
    )
    condition = max(audit.condition_number for audit in audits)
    return passed, condition, {
        "audit_h_5e_5": _audit_summary(audits[0]),
        "audit_h_1e_4": _audit_summary(audits[1]),
        "maximum_jacobian_relative_variation": jacobian_variation,
        "maximum_gamma3_relative_variation": gamma_variation,
        "stability_limit": limit,
        "physics_gates_passed": candidate.evaluation.gates.passed,
        "physics_failed_names": list(candidate.evaluation.gates.failed_names),
        "workflow_post_root_passed": passed,
    }

def _candidate_metrics(
    context: ThreeZoneNumerics,
    outer: OuterGeometry,
    candidate: RootCandidate,
) -> dict[str, Any]:
    source = context.source
    reflectron = context.reflectron
    state = derive_three_zone_state(source, outer, candidate.inner.eta)
    count = int(context.sampling_policy["primary_sample_count"])
    result: dict[str, Any] = {"sample_count": count}
    for width, label in ((2.2, "2p2"), (1.0, "1p0")):
        cohort = build_exact_cohort(
            source,
            state,
            reflectron,
            candidate.inner,
            width_mm=width,
            sample_count=count,
        )
        peak, _ = compute_peak_metrics(
            cohort.tof_us,
            float(context.mass_to_charge_th),
        )
        result[f"sigma_{label}_population_ns"] = cohort.population_sigma_ns
        result[f"sigma_{label}_sample_ns"] = cohort.sample_sigma_ns
        result[f"fwhm_{label}_ns"] = float(peak["direct_fwhm_tof_ns"])
        result[f"modes_{label}"] = int(peak["significant_kde_modes"])
        result[f"mean_tof_{label}_us"] = float(peak["mean_tof_us"])
    return result

def _is_boundary(
    context: ThreeZoneNumerics, outer: Mapping[str, float], *, three_zone: bool
) -> bool:
    domain = context.theory_domain
    axes = ("d1_mm", "l23_mm", "delta_v1_v")
    if three_zone:
        axes += ("lambda",)
    return any(
        math.isclose(
            outer[name], float(domain[name][edge]), rel_tol=0.0, abs_tol=1.0e-12
        )
        for name in axes
        for edge in ("minimum", "maximum")
    )

def _attempt_census(collection: RootCollection) -> dict[str, int]:
    return dict(sorted(Counter(item.reason for item in collection.attempts).items()))

def _branch_reference_coordinates(context: ThreeZoneNumerics) -> tuple[float, float, float]:
    policy = context.root_policy
    if policy["branch_distance_coordinates"] != ["u", "f", "eta_hat"]:
        raise ValueError("branch distance coordinates differ from frozen v1 identity")
    if policy["branch_distance_metric"] != "scaled_euclidean":
        raise ValueError("branch distance metric differs from frozen v1 identity")
    inner = context.branch_reference_inner
    if inner is None:
        raise ValueError("three-zone branch reference fixture is unavailable")
    source = context.source
    center_energy = float(context.nominal_energy_per_charge_v) + source.chi_center_sqrt_v**2
    return (float(inner.stage1_voltage_drop_v) / center_energy,
            float(inner.stage2_field_v_per_mm) * context.reflectron.stage2_length_mm / center_energy,
            float(inner.eta) / math.log(10.0))


def _branch_selection(
    context: ThreeZoneNumerics,
    accepted: Sequence[tuple[RootCandidate, float, dict[str, Any], int]],
    *,
    three_zone: bool,
) -> tuple[
    tuple[RootCandidate, float, dict[str, Any], int] | None,
    dict[str, Any],
]:
    reference = _branch_reference_coordinates(context) if three_zone else None
    summaries = []
    distances: list[tuple[float, int]] = []
    for accepted_index, (candidate, condition, audit, cluster_index) in enumerate(
        accepted
    ):
        distance = (
            float(np.linalg.norm(np.asarray(candidate.coordinates) - reference))
            if reference is not None
            else None
        )
        if distance is not None:
            distances.append((distance, accepted_index))
        summaries.append(
            {
                "accepted_index": accepted_index,
                "cluster_index": cluster_index,
                "coordinates": list(candidate.coordinates),
                "distance_to_branch_reference": distance,
                "inner": {
                    "eta": candidate.inner.eta,
                    "u_r1_v": candidate.inner.stage1_voltage_drop_v,
                    "f_r2_v_per_mm": candidate.inner.stage2_field_v_per_mm,
                },
                "jacobian_condition": condition,
                "post_root_audit": audit,
            }
        )
    chosen_index: int | None = None
    nearest: float | None = None
    second: float | None = None
    margin: float | None = None
    tie = False
    if len(accepted) == 1:
        chosen_index = 0
        nearest = distances[0][0] if distances else None
    elif len(accepted) > 1 and three_zone:
        ordered = sorted(distances)
        nearest, chosen_index = ordered[0]
        second = ordered[1][0]
        margin = second - nearest
        tie = second <= math.nextafter(nearest, math.inf)
        if tie:
            chosen_index = None
    selected = None if chosen_index is None else accepted[chosen_index]
    audit = {
        "policy": (
            "scaled_parameter_distance_unique_nearest"
            if three_zone
            else "unique_accepted_root_only"
        ),
        "performance_used": False,
        "reference_fixture_id": (
            context.branch_reference_id
            if three_zone
            else None
        ),
        "reference_coordinates": list(reference) if reference is not None else None,
        "accepted_root_summaries": summaries,
        "chosen_accepted_index": chosen_index,
        "nearest_distance": nearest,
        "second_nearest_distance": second,
        "nearest_distance_margin": margin,
        "machine_safe_tie": tie,
        "tie_rule": "second_distance <= nextafter(nearest_distance, +inf)",
    }
    return selected, audit

def _evaluate_row(
    context: ThreeZoneNumerics,
    row: Mapping[str, Any],
    *,
    three_zone: bool,
) -> RowEvaluation:
    outer_values = _outer_dict(row["outer"])
    outer = _outer(context, outer_values)
    collection = _collect(context, outer, three_zone=three_zone)
    accepted: list[tuple[RootCandidate, float, dict[str, Any], int]] = []
    rejected: list[dict[str, Any]] = []
    for cluster_index, candidate in enumerate(collection.candidates):
        passed, condition, audit = _post_root_audits(
            context, outer, candidate, three_zone=three_zone
        )
        if passed:
            accepted.append((candidate, condition, audit, cluster_index))
        else:
            rejected.append(dict(audit, cluster_index=cluster_index))
    record = {
        "row_id": row["row_id"],
        "sequence": int(row["sequence"]),
        "arm_role": row["arm_role"],
        "outer": outer_values,
        "attempt_count": len(collection.attempts),
        "attempt_reason_census": _attempt_census(collection),
        "clustered_root_count": len(collection.candidates),
        "workflow_accepted_root_count": len(accepted),
    }
    if rejected:
        record["rejected_candidate_audits"] = rejected
    if row.get("matched_control_row_id") is not None:
        record["matched_control_row_id"] = row["matched_control_row_id"]
    boundary = _is_boundary(context, outer_values, three_zone=three_zone)
    selected, branch_audit = _branch_selection(
        context, accepted, three_zone=three_zone
    )
    record["branch_selection_audit"] = branch_audit
    if selected is None:
        record["row_status"] = (
            "ambiguous_multiple_accepted_roots"
            if len(accepted) > 1
            else "no_accepted_root"
        )
        record["rejected_candidate_audits"] = rejected
        return RowEvaluation(
            record, outer_values, None, None, math.inf, boundary, math.inf, True
        )
    candidate, condition, audit, _ = selected
    metrics = _candidate_metrics(context, outer, candidate)
    state = candidate.evaluation.state
    contrast = max(
        state.field_ratio_2_over_3, 1.0 / state.field_ratio_2_over_3
    )
    record.update(
        {
            "row_status": "accepted_unique_root",
            "inner": {
                "eta": candidate.inner.eta,
                "u_r1_v": candidate.inner.stage1_voltage_drop_v,
                "f_r2_v_per_mm": candidate.inner.stage2_field_v_per_mm,
            },
            "metrics": metrics,
            "accelerator_field_contrast": contrast,
            "boundary_limited": boundary,
            "jacobian_condition": condition,
            "post_root_audit": audit,
        }
    )
    return RowEvaluation(
        record,
        outer_values,
        candidate.inner,
        metrics,
        contrast,
        boundary,
        condition,
        True,
    )

def _performance_gate(
    candidate: Mapping[str, Any],
    benchmark: Mapping[str, Any],
    limits: Mapping[str, Any],
) -> dict[str, Any]:
    sigma_reduction = 1.0 - float(candidate["sigma_2p2_population_ns"]) / float(
        benchmark["sigma_2p2_population_ns"]
    )
    fwhm_reduction = 1.0 - float(candidate["fwhm_2p2_ns"]) / float(
        benchmark["fwhm_2p2_ns"]
    )
    one_mm_degradation = float(candidate["sigma_1p0_population_ns"]) / float(
        benchmark["sigma_1p0_population_ns"]
    ) - 1.0
    checks = {
        "sigma_2p2_passed": sigma_reduction
        >= float(limits["minimum_2p2mm_population_sigma_reduction"]),
        "fwhm_2p2_passed": fwhm_reduction
        >= float(limits["minimum_2p2mm_direct_fwhm_reduction"]),
        "sigma_1p0_passed": one_mm_degradation
        <= float(limits["maximum_1p0mm_population_sigma_degradation"]),
        "modes_2p2_passed": int(candidate["modes_2p2"])
        <= int(benchmark["modes_2p2"]),
        "modes_1p0_passed": int(candidate["modes_1p0"])
        <= int(benchmark["modes_1p0"]),
    }
    return {
        "passed": all(checks.values()),
        "sigma_2p2_reduction": sigma_reduction,
        "fwhm_2p2_reduction": fwhm_reduction,
        "sigma_1p0_degradation": one_mm_degradation,
        **checks,
    }

def _ranking_config(context: ThreeZoneNumerics) -> tuple[float, ...]:
    design = context.ranking_policy
    tiers = tuple(float(value) for value in design["contrast_tier_upper_bounds"])
    if tiers != (3.0, 4.0, 6.0, 10.0):
        raise ValueError("contrast tier bounds differ from frozen v1 identity")
    if tuple(design["ranking_tuple"]) != RANKING_TUPLE:
        raise ValueError("ranking tuple differs from frozen v1 identity")
    return tiers

def _rank_key(context: ThreeZoneNumerics, row: RowEvaluation) -> tuple[Any, ...]:
    if row.metrics is None:
        raise ValueError("cannot rank a row without exact metrics")
    tiers = _ranking_config(context)
    tier_index = next(
        (index for index, limit in enumerate(tiers) if row.contrast <= limit),
        len(tiers),
    )
    return (
        tier_index,
        row.boundary_limited,
        row.target_gate_failed,
        float(row.metrics["sigma_2p2_population_ns"]),
        float(row.metrics["fwhm_2p2_ns"]),
        float(row.metrics["sigma_1p0_population_ns"]),
        row.jacobian_condition,
        row.outer["d1_mm"],
        row.outer["l23_mm"],
        row.outer["delta_v1_v"],
        row.outer["lambda"],
    )

def _rank_rows(
    context: ThreeZoneNumerics,
    rows: Sequence[RowEvaluation],
    benchmark: Mapping[str, Any],
    limits: Mapping[str, Any],
) -> list[RowEvaluation]:
    prepared: list[RowEvaluation] = []
    for row in rows:
        if not row.eligible or row.metrics is None:
            continue
        gate = _performance_gate(row.metrics, benchmark, limits)
        row.record["target_gate"] = gate
        prepared.append(
            RowEvaluation(
                row.record,
                row.outer,
                row.inner,
                row.metrics,
                row.contrast,
                row.boundary_limited,
                row.jacobian_condition,
                not bool(gate["passed"]),
            )
        )
    return sorted(prepared, key=lambda row: _rank_key(context, row))

def _evaluate_outer(
    context: ThreeZoneNumerics,
    values: Mapping[str, Any],
    *,
    three_zone: bool,
    row_id: str,
) -> RowEvaluation:
    row = {
        "row_id": row_id,
        "sequence": 0,
        "arm_role": row_id,
        "outer": _outer_dict(values),
    }
    return _evaluate_row(context, row, three_zone=three_zone)


def evaluate_rows(context: ThreeZoneNumerics, rows: Sequence[Mapping[str, Any]],
                  three_zone_roles: set[str]) -> list[RowEvaluation]:
    return [_evaluate_row(context, row, three_zone=row["arm_role"] in three_zone_roles) for row in rows]


def decimal_grid(specification: Mapping[str, float]) -> list[float]:
    minimum = float(specification["minimum"])
    maximum = float(specification["maximum"])
    step = float(specification["step"])
    count = round((maximum - minimum) / step) + 1
    values = [minimum + index * step for index in range(count)]
    if not math.isclose(values[-1], maximum, rel_tol=0.0, abs_tol=1.0e-10):
        raise ValueError("grid does not close exactly at its declared maximum")
    return [round(value, 12) for value in values]
