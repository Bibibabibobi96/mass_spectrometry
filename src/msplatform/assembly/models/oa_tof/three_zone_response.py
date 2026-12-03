"""Independent third-direction and finite-width OA–TOF response calculation."""
from __future__ import annotations
from dataclasses import dataclass
import itertools
from typing import Any,Mapping,Sequence
from .three_zone_numerics import ThreeZoneNumerics,RowEvaluation,evaluate_rows,_evaluate_outer,_rank_rows


@dataclass(frozen=True)
class ThreeZoneResponseOutcome:
    complete: bool
    conclusion: str
    rows: list[RowEvaluation]
    ranked: list[RowEvaluation]
    reference_row_id: str
    panel_rows: int
    accelerator_zones_by_row: dict[str,int]


def response_rows(panel: Mapping[str,Sequence[float]], baseline: Mapping[str,float]) -> list[dict]:
    """Retain the declared Cartesian panel and one matched eta-zero control per triple."""
    triples=list(itertools.product(panel['d1_values_mm'],panel['l23_values_mm'],panel['delta_v1_values_v']))
    control_ids={triple:f'matched_two_zone_control_{index:02d}' for index,triple in enumerate(triples,1)}
    rows=[]
    for d1,l23,drop,split in itertools.product(panel['d1_values_mm'],panel['l23_values_mm'],
                                              panel['delta_v1_values_v'],panel['lambda_values']):
        rows.append(dict(row_id=f'three_zone_response_{len(rows)+1:02d}',sequence=len(rows)+1,
            arm_role='three_zone_response',outer=dict(d1_mm=d1,l23_mm=l23,delta_v1_v=drop,**{'lambda':split}),
            matched_control_row_id=control_ids[(d1,l23,drop)],accelerator_zones=3))
    for d1,l23,drop in triples:
        rows.append(dict(row_id=control_ids[(d1,l23,drop)],sequence=len(rows)+1,
            arm_role='matched_two_zone_control',outer=dict(d1_mm=d1,l23_mm=l23,delta_v1_v=drop,**{'lambda':.5}),accelerator_zones=2))
    rows.append(dict(row_id='reference_baseline',sequence=len(rows)+1,arm_role='reference_baseline',
        outer=dict(d1_mm=baseline['d1_mm'],l23_mm=baseline['l23_mm'],delta_v1_v=baseline['delta_v1_v'],**{'lambda':.5}),
        accelerator_zones=2))
    return rows


def evaluate_three_zone_response(context: ThreeZoneNumerics, requested_rows: Sequence[Mapping[str,Any]], *,
                                 reference_outer: Mapping[str,float], performance_limits: Mapping[str,Any],
                                 qualified_benchmark: bool) -> ThreeZoneResponseOutcome:
    """Choose root branches without performance; only then compare finite widths."""
    rows=evaluate_rows(context,requested_rows,{'three_zone_response'})
    for requested,evaluated in zip(requested_rows,rows,strict=True):
        if 'matched_control_row_id' in requested:
            evaluated.record['matched_control_row_id']=requested['matched_control_row_id']
    reference_id='response_reference_two_zone'
    reference=_evaluate_outer(context,reference_outer,three_zone=False,row_id=reference_id)
    reference.record['sequence']=len(requested_rows)+1
    zones={row['row_id']:row['accelerator_zones'] for row in requested_rows};zones[reference_id]=2
    actual=[*rows,reference]
    three_rows=[row for row in rows if row.record['arm_role']=='three_zone_response']
    if not reference.eligible or reference.metrics is None:
        return ThreeZoneResponseOutcome(False,'SPARSE_SCREEN_INCOMPLETE',actual,[],reference_id,len(rows),zones)
    ranked=_rank_rows(context,three_rows,reference.metrics,performance_limits)
    if ranked:
        conclusion=('SPARSE_THIRD_DIRECTION_AND_FINITE_WIDTH_SIGNAL_SUPPORTED' if not ranked[0].target_gate_failed else
                    'SPARSE_NO_FINITE_WIDTH_SIGNAL_OVER_BEST_TWO_ZONE' if qualified_benchmark else
                    'SPARSE_NO_FINITE_WIDTH_SIGNAL_OVER_EXPLICIT_REFERENCE')
        complete=True
    elif any(row.record['clustered_root_count']>0 for row in three_rows):
        conclusion='THIRD_DIRECTION_DEGENERATE_OR_ILL_CONDITIONED';complete=True
    else:
        conclusion='SPARSE_SCREEN_INCOMPLETE';complete=False
    return ThreeZoneResponseOutcome(complete,conclusion,actual,ranked,reference_id,len(rows),zones)
