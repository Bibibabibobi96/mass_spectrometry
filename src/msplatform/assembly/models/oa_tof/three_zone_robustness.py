"""Pure four-arm confirmation of an explicitly selected three-zone point.

This owner neither chooses a point from earlier results nor authorizes another
calculation. Root ambiguity and ideal-theory limitations remain scientific facts.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from msplatform.analysis.peak_metrics import compute_peak_metrics
from msplatform.components.orthogonal_accelerator.three_zone_ideal_theory import derive_three_zone_state
from msplatform.assembly.models.oa_tof.ideal_time_of_flight import build_exact_cohort
from . import three_zone_numerics as numerics
from .three_zone_search import RowEvaluator, _outer_evaluation


@dataclass(frozen=True)
class ThreeZoneRobustnessOutcome:
    complete: bool
    conclusion: str
    rows: list[numerics.RowEvaluation]
    primary_vs_best_two_zone: dict[str, Any] | None
    sampling_convergence: dict[str, Any]
    required_sampling_convergence_passed: bool | None
    same_outer_control_available: bool
    current_baseline_available: bool
    primary: dict[str, float] | None
    best_two_zone: dict[str, float] | None


def sampling_convergence(context: numerics.ThreeZoneNumerics, row: numerics.RowEvaluation) -> dict[str, Any]:
    """Retain population-sigma and mode checks; sampled FWHM is non-gating."""
    if row.inner is None:
        raise ValueError('sampling convergence requires a selected inner root')
    sampling = context.sampling_policy
    counts = tuple(int(value) for value in sampling['population_sample_counts'])
    if counts != (501, 1001, 2001):
        raise ValueError('population sample counts differ from frozen v1 identity')
    source = context.source
    reflectron = context.reflectron
    outer = numerics._outer(context, row.outer)
    state = derive_three_zone_state(source, outer, row.inner.eta)
    widths: dict[str, Any] = {}
    overall_passed = True
    for width, label in ((2.2, '2p2'), (1.0, '1p0')):
        per_count: dict[str, Any] = {}
        sigmas: list[float] = []
        modes: list[int] = []
        for count in counts:
            cohort = build_exact_cohort(source, state, reflectron, row.inner, width_mm=width, sample_count=count)
            peak, _ = compute_peak_metrics(cohort.tof_us, float(context.mass_to_charge_th))
            sigma = cohort.population_sigma_ns
            mode_count = int(peak['significant_kde_modes'])
            sigmas.append(sigma)
            modes.append(mode_count)
            per_count[str(count)] = {'population_sigma_ns': sigma, 'significant_kde_modes': mode_count, 'direct_fwhm_tof_ns_non_gating': float(peak['direct_fwhm_tof_ns'])}
        reference_sigma = sigmas[-1]
        maximum_relative_difference = max(abs(value / reference_sigma - 1.0) for value in sigmas)
        sigma_passed = maximum_relative_difference <= float(sampling['population_sigma_relative_convergence'])
        modes_stable = len(set(modes)) == 1
        modes_passed = modes_stable if sampling['mode_count_cross_sample_stability_required'] else True
        width_passed = sigma_passed and modes_passed
        overall_passed = overall_passed and width_passed
        widths[label] = {'per_sample_count': per_count, 'sigma_reference_sample_count': counts[-1], 'sigma_relative_difference_definition': 'max_N(abs(sigma_N/sigma_2001-1))', 'maximum_sigma_relative_difference': maximum_relative_difference, 'sigma_convergence_passed': sigma_passed, 'mode_count_stable': modes_stable, 'mode_stability_passed': modes_passed, 'fwhm_cross_sample_gating': False, 'passed': width_passed}
    return {'widths': widths, 'passed': overall_passed}


def evaluate_robustness(
    context: numerics.ThreeZoneNumerics, *, primary: Mapping[str, float] | None,
    best_two_zone: Mapping[str, float] | None, current_baseline: Mapping[str, float],
    row_evaluator: RowEvaluator | None = None,
) -> ThreeZoneRobustnessOutcome:
    """Evaluate primary, best two-zone, same-outer control and current baseline.

    No root is selected here. The shared evaluator must already find the unique
    admissible root; unavailable primary/reference roots defer confirmation.
    """
    selected = None if primary is None else numerics._outer_dict(primary)
    best_outer = None if best_two_zone is None else numerics._outer_dict(best_two_zone)
    rows = []
    if primary is not None and best_two_zone is not None:
        evaluate = numerics._evaluate_row if row_evaluator is None else row_evaluator
        for row_id, outer, three_zone in (
            ('frozen_primary', primary, True),
            ('best_feasible_two_zone', best_two_zone, False),
            ('same_outer_two_zone_control', primary, False),
            ('current_exact_baseline', current_baseline, False),
        ):
            rows.append(_outer_evaluation(context, outer, row_id=row_id,
                        three_zone=three_zone, row_evaluator=evaluate))
    if not rows or not rows[0].eligible or not rows[1].eligible or rows[0].metrics is None or rows[1].metrics is None:
        return ThreeZoneRobustnessOutcome(False, 'PRIMARY_CONFIRMATION_DEFERRED_TO_SOLVER', rows,
            None, {}, None, bool(rows and rows[2].eligible), bool(rows and rows[3].eligible), selected, best_outer)
    primary_row, best, same_outer, current = rows
    limits = context.scientific_gates['three_zone_performance_relative_to_best_two_zone']
    gate = numerics._performance_gate(primary_row.metrics, best.metrics, limits)
    sampling_audits = {row.record['row_id']: sampling_convergence(context, row) for row in rows if row.eligible}
    required_sampling_passed = all(sampling_audits[row_id]['passed'] for row_id in ('frozen_primary', 'best_feasible_two_zone'))
    if gate['passed'] and required_sampling_passed:
        conclusion = 'PRIMARY_CONFIRMATION_PASSED_OVER_BEST_TWO_ZONE'
    elif gate['passed'] or gate['sigma_2p2_reduction'] > 0.0 or gate['fwhm_2p2_reduction'] > 0.0:
        conclusion = 'PRIMARY_THEORY_ONLY_SUPPORTED'
    else:
        conclusion = 'PRIMARY_CONFIRMATION_FAILED'
    return ThreeZoneRobustnessOutcome(True, conclusion, rows, gate, sampling_audits,
        required_sampling_passed, same_outer.eligible, current.eligible, selected, best_outer)
