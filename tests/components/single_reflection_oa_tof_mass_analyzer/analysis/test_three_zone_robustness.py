"""Four-arm and sampling mathematics only; no root solve, Store or worker."""
from dataclasses import replace
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from msplatform.assembly.models.oa_tof import three_zone_robustness as robustness
from msplatform.assembly.models.oa_tof.ideal_time_of_flight import InnerSolution
from tests.components.single_reflection_oa_tof_mass_analyzer.analysis.test_three_zone_search import context,POINT,evaluated


class ThreeZoneRobustnessTests(unittest.TestCase):
    def test_four_explicit_roles_same_point_control_and_unavailable_optional_arm(self):
        calls=[]
        def evaluator(ctx,row,*,three_zone):
            calls.append((row['row_id'],dict(row['outer']),three_zone))
            return evaluated(row,sigma=4. if three_zone else 10.,
                status='no_accepted_root' if row['row_id']=='same_outer_two_zone_control' else 'accepted_unique_root')
        baseline=dict(POINT,d1_mm=3.)
        with patch.object(robustness,'sampling_convergence',return_value={'passed':True}) as sampling:
            outcome=robustness.evaluate_robustness(context(),primary=POINT,best_two_zone=POINT,current_baseline=baseline,row_evaluator=evaluator)
        self.assertEqual([x[0] for x in calls],['frozen_primary','best_feasible_two_zone','same_outer_two_zone_control','current_exact_baseline'])
        self.assertEqual([x[2] for x in calls],[True,False,False,False])
        self.assertEqual(calls[0][1],calls[2][1]);self.assertEqual(calls[3][1],baseline)
        self.assertEqual(outcome.conclusion,'PRIMARY_CONFIRMATION_PASSED_OVER_BEST_TWO_ZONE')
        self.assertFalse(outcome.same_outer_control_available);self.assertTrue(outcome.current_baseline_available)
        self.assertEqual(sampling.call_count,3)

    def test_missing_or_ambiguous_primary_defers_without_reselection_or_sampling(self):
        with patch.object(robustness,'sampling_convergence') as sample:
            absent=robustness.evaluate_robustness(context(),primary=None,best_two_zone=POINT,current_baseline=POINT)
            self.assertEqual(absent.rows,[]);self.assertFalse(absent.complete)
            outcome=robustness.evaluate_robustness(context(),primary=POINT,best_two_zone=POINT,current_baseline=POINT,
                row_evaluator=lambda ctx,row,three_zone:evaluated(row,status='ambiguous_multiple_accepted_roots' if three_zone else 'accepted_unique_root'))
            self.assertEqual(len(outcome.rows),4)
            self.assertEqual(outcome.conclusion,'PRIMARY_CONFIRMATION_DEFERRED_TO_SOLVER')
            self.assertEqual(outcome.primary,POINT);self.assertIsNone(outcome.primary_vs_best_two_zone)
            sample.assert_not_called()

    def test_improvement_and_sampling_failure_keep_theory_only_or_failed_conclusion(self):
        for sigma,sampling_passed,expected in (
            (4.,False,'PRIMARY_THEORY_ONLY_SUPPORTED'),
            (8.,True,'PRIMARY_THEORY_ONLY_SUPPORTED'),
            (11.,True,'PRIMARY_CONFIRMATION_FAILED')):
            with self.subTest(expected=expected),patch.object(robustness,'sampling_convergence',return_value={'passed':sampling_passed}):
                outcome=robustness.evaluate_robustness(context(),primary=POINT,best_two_zone=POINT,current_baseline=POINT,
                    row_evaluator=lambda ctx,row,three_zone:evaluated(row,sigma=sigma if three_zone else 10.))
                self.assertEqual(outcome.conclusion,expected)
                self.assertEqual(outcome.required_sampling_convergence_passed,sampling_passed)

    def test_exact_sampling_counts_sigma_definition_and_non_gating_fwhm(self):
        row=evaluated(dict(row_id='selected',sequence=0,arm_role='selected',outer=POINT))
        row=replace(row,inner=InnerSolution(100.,10.,0.))
        calls=[]
        def cohort(source,state,reflectron,inner,*,width_mm,sample_count):
            calls.append((width_mm,sample_count))
            return SimpleNamespace(tof_us=[sample_count],population_sigma_ns={501:1.005,1001:1.001,2001:1.}[sample_count])
        def metrics(tof,mq):
            return dict(significant_kde_modes=1,direct_fwhm_tof_ns=float(tof[0])),None
        with patch.object(robustness,'derive_three_zone_state',return_value=object()),patch.object(robustness,'build_exact_cohort',side_effect=cohort),patch.object(robustness,'compute_peak_metrics',side_effect=metrics):
            result=robustness.sampling_convergence(context(),row)
        self.assertEqual(calls,[(w,n) for w in (2.2,1.0) for n in (501,1001,2001)])
        self.assertTrue(result['passed'])
        for width in result['widths'].values():
            self.assertAlmostEqual(width['maximum_sigma_relative_difference'],.005)
            self.assertEqual(width['sigma_reference_sample_count'],2001)
            self.assertFalse(width['fwhm_cross_sample_gating'])
            self.assertEqual(width['per_sample_count']['2001']['direct_fwhm_tof_ns_non_gating'],2001.)
        def varying_modes(tof,mq):
            return dict(significant_kde_modes=2 if tof[0]==1001 else 1,direct_fwhm_tof_ns=1.),None
        with patch.object(robustness,'derive_three_zone_state',return_value=object()),patch.object(robustness,'build_exact_cohort',side_effect=cohort),patch.object(robustness,'compute_peak_metrics',side_effect=varying_modes):
            unstable=robustness.sampling_convergence(context(),row)
            optional=robustness.sampling_convergence(replace(context(),sampling_policy=dict(context().sampling_policy,mode_count_cross_sample_stability_required=False)),row)
        self.assertFalse(unstable['passed']);self.assertTrue(optional['passed'])
        self.assertFalse(optional['widths']['2p2']['mode_count_stable'])
        with self.assertRaisesRegex(ValueError,'selected inner root'):
            robustness.sampling_convergence(context(),replace(row,inner=None))
        with self.assertRaisesRegex(ValueError,'sample counts differ'):
            robustness.sampling_convergence(replace(context(),sampling_policy=dict(context().sampling_policy,population_sample_counts=[501,2001])),row)


if __name__=='__main__':unittest.main()
