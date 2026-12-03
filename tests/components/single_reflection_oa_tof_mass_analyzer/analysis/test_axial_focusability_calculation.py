"""Bounded tests for the explicit two-source axial scientific calculation."""
import csv
import json
import tempfile
import unittest
from pathlib import Path

from msplatform.applications.oa_axial_focusability import load_c2_axial_source
from msplatform.assembly.models.oa_tof.axial_focusability import evaluate_axial_focusability
from msplatform.workflows.oa_tof_design.analyze_paper1_c2_stage import _designs, analyze_c2_stage

class AxialCalculationTests(unittest.TestCase):
    def test_explicit_calculation_matches_original_recorded_renderer(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            sources = []
            assessments = []
            for k in range(2):
                table = root / f'source{k}.csv'
                with table.open('w', encoding='utf-8', newline='') as stream:
                    w = csv.DictWriter(stream, fieldnames=['particle_id','sample_index','survival_status','z_mm','vz_mm_per_us'])
                    w.writeheader()
                    for i in range(1,241):
                        z = -61 + (i-120)/200
                        w.writerow({'particle_id':i,'sample_index':1,'survival_status':'alive','z_mm':z,'vz_mm_per_us':0.01+0.0001*z+(i%5)*0.00001*(k+1)})
                path = root / f'assessment{k}.json'
                path.write_text(json.dumps({'qualification':'DETECTOR_BLIND_SOURCE_ONLY','source_id':f'source_{k}','anchor':{'time_series_sample_index':1},'state_table':{'path':str(table)},'selected_model':{'degree':1},'cohort':{'salt':'c2-test'}}),encoding='utf-8')
                assessments.append(path)
                sources.append(load_c2_axial_source(assessment_path=path,mass_to_charge_th=100,release_position_mm=1.498375640839315))
            phase={'frozen_phase_space_input':{'mass_to_charge_Th':100,'release_position_mm':1.498375640839315}}
            phase_path=root/'phase.json';phase_path.write_text(json.dumps(phase),encoding='utf-8')
            campaign={'frozen_source':{'center_velocity_m_per_s':-2.9323518410018137,'velocity_slope_m_per_s_per_mm':228.80604377795845,'nominal_energy_per_charge_v':2000}, 'fixtures':{'low_contrast_anchor':{'outer':{'d1_mm':3.25,'l23_mm':17,'lambda':0.3,'delta_v1_v':250},'inner':{'eta':-1.0391326394747527,'u_r1_v':1701.7426470171715,'f_r2_v_per_mm':9.880402594968652}}},'reflectron_geometry':{'stage1_length_mm':120,'stage2_length_mm':96.1563,'upstream_drift_mm':600,'downstream_drift_mm':600}}
            campaign_path=root/'geometry.json';campaign_path.write_text(json.dumps(campaign),encoding='utf-8')
            actual=evaluate_axial_focusability(sources,_designs(campaign,phase),bootstrap_replicates=10)
            original=analyze_c2_stage(first_assessment=assessments[0],second_assessment=assessments[1],theory_campaign=campaign_path,phase_match=phase_path,bootstrap_replicates=10)
            self.assertEqual(actual['conclusion'],original['conclusion'])
            self.assertEqual(actual['metrics'],original['metrics'])
            self.assertEqual(actual['failures'],original['failures'])
            self.assertNotIn('stage_id',actual)
            self.assertNotIn('inputs',actual)
            self.assertEqual(len(actual['metrics']['rows']),4)
            with self.assertRaises(ValueError):
                evaluate_axial_focusability(sources,tuple(reversed(_designs(campaign,phase))),bootstrap_replicates=10)
            with self.assertRaises(ValueError):
                evaluate_axial_focusability(sources[:1],_designs(campaign,phase),bootstrap_replicates=10)
            with self.assertRaises(ValueError):
                evaluate_axial_focusability(sources,_designs(campaign,phase),bootstrap_replicates=0)
