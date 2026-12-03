"""Independent two-zone benchmark over a declared bounded outer domain."""
from __future__ import annotations
from dataclasses import dataclass
import itertools
from typing import Any, Mapping, Sequence
from .three_zone_numerics import (ThreeZoneNumerics, RowEvaluation, decimal_grid,
                                   evaluate_rows, _rank_rows)


@dataclass(frozen=True)
class TwoZoneBenchmarkOutcome:
    complete: bool
    conclusion: str
    rows: list[RowEvaluation]
    ranked: list[RowEvaluation]
    baseline_row_id: str | None
    best_row_id: str | None


def benchmark_rows(domain: Mapping[str, Any], baseline: Mapping[str, float]) -> list[dict]:
    """Use the original deterministic domain order and eta-zero split gauge."""
    rows = []
    for index, values in enumerate(itertools.product(decimal_grid(domain['zone1_length_mm']),
            decimal_grid(domain['downstream_length_mm']), decimal_grid(domain['zone1_voltage_drop_v'])), 1):
        d1, l23, drop = values
        rows.append(dict(row_id=f'two_zone_benchmark_{index:04d}', sequence=index,
            arm_role='two_zone_benchmark', outer=dict(d1_mm=d1,l23_mm=l23,delta_v1_v=drop,**{'lambda':.5})))
    rows.append(dict(row_id='reference_baseline',sequence=len(rows)+1,arm_role='reference_baseline',
        outer=dict(d1_mm=baseline['zone1_length_mm'],l23_mm=baseline['downstream_length_mm'],
                   delta_v1_v=baseline['zone1_voltage_drop_v'],**{'lambda':.5})))
    return rows


def compare_two_zone(context: ThreeZoneNumerics, requested_rows: Sequence[Mapping[str, Any]], *,
                     sufficiency_limits: Mapping[str, Any]) -> TwoZoneBenchmarkOutcome:
    """Retain root eligibility, baseline comparison and exact deterministic ranking."""
    rows = evaluate_rows(context, requested_rows, set())
    baseline = next((row for row in rows if row.record['arm_role']=='reference_baseline'),None)
    eligible = [row for row in rows if row.record['arm_role']=='two_zone_benchmark' and row.eligible]
    if baseline is None or not baseline.eligible or baseline.metrics is None or not eligible:
        return TwoZoneBenchmarkOutcome(False,'TWO_ZONE_BENCHMARK_INCOMPLETE',rows,[],
            None if baseline is None else baseline.record['row_id'],None)
    ranked = _rank_rows(context,eligible,baseline.metrics,sufficiency_limits)
    best = ranked[0]
    conclusion = ('TWO_ZONE_TARGET_MET_IN_FROZEN_DOMAIN_BRANCH' if not best.target_gate_failed
                  else 'TWO_ZONE_TARGET_NOT_MET_IN_FROZEN_DOMAIN_BRANCH')
    return TwoZoneBenchmarkOutcome(True,conclusion,rows,ranked,baseline.record['row_id'],best.record['row_id'])
