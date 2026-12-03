"""Pure deterministic three-zone coarse, neighborhood and full-domain searches.

Only outer-row science lives here. Callers explicitly select a strategy and may
persist the existing row evaluator; no execution or authorization state is read.
"""
from __future__ import annotations

from dataclasses import dataclass
import itertools
import math
from typing import Any, Callable, Literal, Mapping, Sequence

from . import three_zone_numerics as numerics

SearchStrategy = Literal['coarse', 'refine', 'expand']
RowEvaluator = Callable[..., numerics.RowEvaluation]
_AXIS_NAMES = ('d1_mm', 'l23_mm', 'delta_v1_v', 'lambda')
SEARCH_TOP_K = 8


@dataclass(frozen=True)
class ThreeZoneSearchOutcome:
    complete: bool
    conclusion: str
    rows: list[numerics.RowEvaluation]
    ranked: list[numerics.RowEvaluation]
    supplemental_rows: list[numerics.RowEvaluation]
    benchmark: numerics.RowEvaluation | None
    selected_outer_points: list[dict[str, float]]
    frozen_primary: dict[str, float] | None
    best_feasible_two_zone: dict[str, float] | None
    completed_rows: int
    failed_rows: int
    scientific_assessment: dict[str, Any]


def _strategy(strategy: str) -> None:
    if strategy not in ('coarse', 'refine', 'expand'):
        raise ValueError('Search strategy must be coarse, refine or expand')


def _row(index: int, strategy: str, values: Sequence[float]) -> dict[str, Any]:
    d1, l23, drop, split = values
    return dict(sequence=index, row_id=f'{strategy}_search_{index:05d}',
                arm_role='three_zone_discovery',
                outer=dict(d1_mm=float(d1), l23_mm=float(l23),
                           delta_v1_v=float(drop), **{'lambda': float(split)}))


def search_rows(
    context: numerics.ThreeZoneNumerics, *, strategy: SearchStrategy,
    d1_values_mm: Sequence[float] | None = None,
    l23_values_mm: Sequence[float] | None = None,
    delta_v1_values_v: Sequence[float] | None = None,
    lambda_values: Sequence[float] | None = None,
    selected_points: Sequence[Mapping[str, float]] = (),
    offset_multipliers: Sequence[float] | None = None,
    full_domain_steps: Mapping[str, float] | None = None,
) -> list[dict[str, Any]]:
    """Generate rows without roots; only explicit expand selects the full grid.

    Neighborhood inclusion, twelve-decimal de-duplication, and lexicographic
    order match the original bounded refinement. Domain endpoints are included.
    """
    _strategy(strategy)
    axes = (d1_values_mm, l23_values_mm, delta_v1_values_v, lambda_values)
    if strategy != 'coarse' and any(axis is not None for axis in axes):
        raise ValueError('Coarse axes apply only to the coarse strategy')
    if strategy != 'refine' and (selected_points or offset_multipliers is not None or full_domain_steps is not None):
        raise ValueError('Neighborhood inputs apply only to the refine strategy')
    if strategy == 'coarse':
        if any(axis is None or not len(axis) for axis in axes):
            raise ValueError('Coarse search requires four explicit nonempty axes')
        resolved = tuple(tuple(float(value) for value in axis) for axis in axes)
        if any(not math.isfinite(value) for axis in resolved for value in axis):
            raise ValueError('Search axes must be finite')
        if any(len(set(axis)) != len(axis) for axis in resolved):
            raise ValueError('Coarse search axes must contain distinct values')
        candidates = itertools.product(*resolved)
    elif strategy == 'expand':
        candidates = itertools.product(*(numerics.decimal_grid(context.theory_domain[name]) for name in _AXIS_NAMES))
    else:
        if not 1 <= len(selected_points) <= SEARCH_TOP_K:
            raise ValueError('Refinement requires one to eight selected outer points')
        if offset_multipliers is None or full_domain_steps is None:
            raise ValueError('Refinement requires explicit offsets and full-domain steps')
        offsets = offset_multipliers
        steps = full_domain_steps
        unique: set[tuple[float, ...]] = set()
        for point in selected_points:
            for multipliers in itertools.product(offsets, repeat=4):
                values = tuple(float(point[name]) + multiplier * steps[name]
                               for name, multiplier in zip(_AXIS_NAMES, multipliers, strict=True))
                if all(float(context.theory_domain[name]['minimum']) <= value <= float(context.theory_domain[name]['maximum'])
                       for name, value in zip(_AXIS_NAMES, values, strict=True)):
                    unique.add(tuple(round(value, 12) for value in values))
        candidates = iter(sorted(unique))
    return [_row(index, strategy, values) for index, values in enumerate(candidates, 1)]


def _outer_evaluation(context, outer, *, row_id, three_zone, row_evaluator):
    row = dict(row_id=row_id, sequence=0, arm_role=row_id, outer=numerics._outer_dict(outer))
    return row_evaluator(context, row, three_zone=three_zone)


def evaluate_search(
    context: numerics.ThreeZoneNumerics, *, strategy: SearchStrategy,
    rows: Sequence[Mapping[str, Any]], best_two_zone: Mapping[str, float] | None,
    supplemental_points: Sequence[Mapping[str, float]] = (),
    row_evaluator: RowEvaluator | None = None,
) -> ThreeZoneSearchOutcome:
    """Evaluate one declared scan with the sole root/metrics/ranking kernels.

    Supplemental coarse points participate in ranking, never the scan census.
    An expanded search freezes its best ranked point; other strategies only
    return their top eight for an independently selected subsequent calculation.
    """
    _strategy(strategy)
    numerics._ranking_config(context)
    evaluate = numerics._evaluate_row if row_evaluator is None else row_evaluator
    evaluated = [evaluate(context, row, three_zone=True) for row in rows]
    supplemental = [_outer_evaluation(context, point, row_id=f'coarse_supplemental_selected_{index:02d}',
                    three_zone=True, row_evaluator=evaluate) for index, point in enumerate(supplemental_points, 1)]
    benchmark = None if best_two_zone is None else _outer_evaluation(context, best_two_zone,
        row_id='propagated_best_feasible_two_zone', three_zone=False, row_evaluator=evaluate)
    incomplete = {'coarse':'COARSE_SEARCH_INCOMPLETE', 'refine':'REFINEMENT_INCOMPLETE', 'expand':'FULL_DOMAIN_INCOMPLETE'}
    ranked = []
    if benchmark is None or not benchmark.eligible or benchmark.metrics is None:
        conclusion = incomplete[strategy]
    else:
        limits = context.scientific_gates['three_zone_performance_relative_to_best_two_zone']
        ranked = numerics._rank_rows(context, [*evaluated, *supplemental], benchmark.metrics, limits)
        if strategy == 'coarse':
            conclusion = 'COARSE_THREE_ZONE_CANDIDATES_IDENTIFIED' if ranked else 'COARSE_NO_VIABLE_CANDIDATE'
        elif strategy == 'refine':
            if not ranked:
                conclusion = 'REFINEMENT_INCOMPLETE'
            elif not ranked[0].target_gate_failed:
                conclusion = 'FINITE_WIDTH_TARGET_CANDIDATE_FOUND'
            elif ranked[0].boundary_limited:
                conclusion = 'REFINEMENT_BOUNDARY_OR_COVERAGE_LIMITED'
            else:
                conclusion = 'FINITE_WIDTH_IMPROVEMENT_FOUND_BELOW_TARGET'
        elif not ranked:
            conclusion = 'FULL_DOMAIN_INCOMPLETE'
        elif not ranked[0].target_gate_failed:
            conclusion = 'FULL_DOMAIN_TARGET_CANDIDATE_FOUND'
        else:
            conclusion = 'FULL_DOMAIN_NO_TARGET_CANDIDATE'
    selected = [dict(row.outer) for row in ranked[:SEARCH_TOP_K]]
    assessment = dict(
        accepted_unique_root_rows=sum(row.eligible for row in evaluated),
        ambiguous_root_rows=sum(row.record['row_status'] == 'ambiguous_multiple_accepted_roots' for row in evaluated),
        no_accepted_root_rows=sum(row.record['row_status'] == 'no_accepted_root' for row in evaluated),
        ranking_tuple=list(numerics.RANKING_TUPLE), supplemental_rows_in_planned_census=False,
    )
    return ThreeZoneSearchOutcome(
        not conclusion.endswith('INCOMPLETE'), conclusion, evaluated, ranked, supplemental,
        benchmark, selected, dict(ranked[0].outer) if strategy == 'expand' and ranked else None,
        None if best_two_zone is None else numerics._outer_dict(best_two_zone),
        len(rows), sum(not row.eligible for row in evaluated), assessment,
    )
