"""Small deterministic geometry/ranking facts; no root scan or execution owner."""
from __future__ import annotations
import hashlib
import json
import unittest
from msplatform.assembly.models.oa_tof.three_zone_numerics import ThreeZoneNumerics, RowEvaluation, RANKING_TUPLE
from msplatform.assembly.models.oa_tof.three_zone_search import search_rows, evaluate_search

AXES=dict(d1_values_mm=[3.,3.75,4.5,5.25,6.],l23_values_mm=[5.,8.,11.,14.,17.],
          delta_v1_values_v=[150.,250.,325.,400.,500.],lambda_values=[.2,.35,.5,.65,.8])
POINT=dict(d1_mm=4.5,l23_mm=11.,delta_v1_v=325.,**{'lambda':.5})
NEIGHBORHOOD=dict(offset_multipliers=[-1,0,1],full_domain_steps=dict(d1_mm=.25,l23_mm=1.,delta_v1_v=25.,**{'lambda':.05}))


def context():
    domain={key:dict(minimum=lo,maximum=hi,step=step) for key,lo,hi,step in (
        ('d1_mm',3.,6.,.25),('l23_mm',5.,17.,1.),('delta_v1_v',150.,500.,25.),('lambda',.2,.8,.05))}
    ranking=dict(contrast_tier_upper_bounds=[3.,4.,6.,10.],ranking_tuple=list(RANKING_TUPLE))
    limits=dict(minimum_2p2mm_population_sigma_reduction=.5,
        minimum_2p2mm_direct_fwhm_reduction=.3,maximum_1p0mm_population_sigma_degradation=.1,
        mode_count_must_not_increase=True)
    return ThreeZoneNumerics(None,None,100.,1000.,None,{},
        {'three_zone_performance_relative_to_best_two_zone':limits},
        dict(population_sample_counts=[501,1001,2001],population_sigma_relative_convergence=.01,
             mode_count_cross_sample_stability_required=True),domain,ranking)


def evaluated(row, *, sigma=1., status='accepted_unique_root', boundary=False):
    metrics=dict(sigma_2p2_population_ns=sigma,fwhm_2p2_ns=sigma,
                 sigma_1p0_population_ns=1.,modes_2p2=1,modes_1p0=1)
    record=dict(row_id=row['row_id'],sequence=row['sequence'],arm_role=row['arm_role'],
                row_status=status,outer=dict(row['outer']))
    return RowEvaluation(record,dict(row['outer']),None,metrics if status=='accepted_unique_root' else None,
                         2.,boundary,10.,True)


def outer_hash(rows):
    return hashlib.sha256(json.dumps([row['outer'] for row in rows],sort_keys=True,separators=(',',':')).encode()).hexdigest()


class ThreeZoneSearchTests(unittest.TestCase):
    def test_original_coarse_and_explicit_full_grid_have_exact_ordered_outer_bytes(self):
        coarse=search_rows(context(),strategy='coarse',**AXES)
        self.assertEqual(len(coarse),625)
        self.assertEqual(outer_hash(coarse),'dd914db59184fdd054ba37463e5f8b1f7fea048ff89fb2805fafd9d7ca7f327a')
        full=search_rows(context(),strategy='expand')
        self.assertEqual(len(full),32955)
        self.assertEqual(outer_hash(full),'68230cb48f1370cd54c9bc9df204965609d4a8b846cabfbf00d3d984aa6c84a4')
        self.assertTrue(all('stage' not in row and 'receipt' not in row for row in coarse))

    def test_neighborhood_keeps_endpoints_clips_before_lexicographic_dedup(self):
        coarse=search_rows(context(),strategy='coarse',**AXES)
        selected=[coarse[0]['outer'],coarse[-1]['outer']]
        rows=search_rows(context(),strategy='refine',selected_points=selected+selected,**NEIGHBORHOOD)
        self.assertEqual(len(rows),32)
        self.assertEqual(outer_hash(rows),'0d8e16550bc70e4ae12d0ea3d1b031ad5ef30cdb7fbe418383cc95e9a687911c')
        tuples=[tuple(row['outer'][key] for key in ('d1_mm','l23_mm','delta_v1_v','lambda')) for row in rows]
        self.assertEqual(tuples,sorted(set(tuples)))
        self.assertEqual(rows[0]['outer'],selected[0]);self.assertEqual(rows[-1]['outer'],selected[-1])

    def test_strategy_axes_and_top_eight_are_explicit(self):
        for kwargs in ({'strategy':'T4c'}, {'strategy':'coarse'},
                       {'strategy':'expand',**AXES}, {'strategy':'refine'},
                       {'strategy':'refine','selected_points':[POINT]*9}):
            with self.subTest(kwargs=kwargs),self.assertRaises(ValueError):search_rows(context(),**kwargs)
        small=search_rows(context(),strategy='coarse',**{name:values[:2] for name,values in AXES.items()})
        self.assertEqual(len(small),16)
        independent=evaluate_search(context(),strategy='coarse',rows=[],best_two_zone=POINT,
            row_evaluator=lambda ctx,row,three_zone:evaluated(row))
        self.assertEqual(independent.conclusion,'COARSE_NO_VIABLE_CANDIDATE')
        self.assertEqual(independent.supplemental_rows,[])

    def test_supplemental_points_rank_but_never_enter_scan_census_and_top8(self):
        rows=[dict(row_id=f'scan_{i}',sequence=i,arm_role='three_zone_discovery',outer=dict(POINT,d1_mm=3.+i/10.)) for i in range(12)]
        calls=[]
        def evaluator(ctx,row,*,three_zone):
            calls.append((row['row_id'],three_zone))
            status='ambiguous_multiple_accepted_roots' if row['row_id']=='scan_10' else 'no_accepted_root' if row['row_id']=='scan_11' else 'accepted_unique_root'
            sigma=20. if not three_zone else .01 if row['row_id'].startswith('coarse_supplemental') else 1.+row['sequence']/10.
            return evaluated(row,sigma=sigma,status=status)
        result=evaluate_search(context(),strategy='coarse',rows=rows,best_two_zone=POINT,
                               supplemental_points=[POINT],row_evaluator=evaluator)
        self.assertEqual(result.selected_outer_points[0],POINT)
        self.assertTrue(result.ranked[0].record['row_id'].startswith('coarse_supplemental'))
        self.assertEqual(len(result.selected_outer_points),8)
        self.assertEqual((result.completed_rows,result.failed_rows),(12,2))
        self.assertEqual(result.scientific_assessment['ambiguous_root_rows'],1)
        self.assertEqual(result.scientific_assessment['no_accepted_root_rows'],1)
        self.assertEqual(len(result.rows),12);self.assertEqual(len(result.supplemental_rows),1)
        self.assertEqual(calls[-1],('propagated_best_feasible_two_zone',False))
        self.assertIsNone(result.frozen_primary)

    def test_original_refinement_and_expansion_scientific_conclusions(self):
        rows=[dict(row_id='candidate',sequence=1,arm_role='three_zone_discovery',outer=POINT)]
        for strategy,sigma,boundary,expected in (
            ('refine',4.,False,'FINITE_WIDTH_TARGET_CANDIDATE_FOUND'),
            ('refine',8.,True,'REFINEMENT_BOUNDARY_OR_COVERAGE_LIMITED'),
            ('refine',8.,False,'FINITE_WIDTH_IMPROVEMENT_FOUND_BELOW_TARGET'),
            ('expand',4.,False,'FULL_DOMAIN_TARGET_CANDIDATE_FOUND'),
            ('expand',8.,False,'FULL_DOMAIN_NO_TARGET_CANDIDATE')):
            with self.subTest(expected=expected):
                result=evaluate_search(context(),strategy=strategy,rows=rows,best_two_zone=POINT,
                    row_evaluator=lambda ctx,row,three_zone:evaluated(row,sigma=sigma if three_zone else 10.,boundary=boundary if three_zone else False))
                self.assertEqual(result.conclusion,expected);self.assertTrue(result.complete)
                self.assertEqual(result.frozen_primary,POINT if strategy=='expand' else None)

    def test_missing_benchmark_and_unusable_roots_remain_visible_not_optimized_away(self):
        row=dict(row_id='ambiguous',sequence=1,arm_role='three_zone_discovery',outer=POINT)
        unusable=lambda ctx,row,three_zone:evaluated(row,status='ambiguous_multiple_accepted_roots' if three_zone else 'no_accepted_root')
        result=evaluate_search(context(),strategy='expand',rows=[row],best_two_zone=POINT,row_evaluator=unusable)
        self.assertFalse(result.complete);self.assertEqual(result.conclusion,'FULL_DOMAIN_INCOMPLETE')
        self.assertEqual(result.failed_rows,1);self.assertEqual(result.rows[0].record['row_status'],'ambiguous_multiple_accepted_roots')
        self.assertEqual(result.ranked,[])
        coarse=evaluate_search(context(),strategy='coarse',rows=[row],best_two_zone=POINT,supplemental_points=[POINT],
            row_evaluator=lambda ctx,row,three_zone:evaluated(row,status='no_accepted_root' if three_zone else 'accepted_unique_root'))
        self.assertTrue(coarse.complete);self.assertEqual(coarse.conclusion,'COARSE_NO_VIABLE_CANDIDATE')


if __name__=='__main__':unittest.main()
