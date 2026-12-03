"""Bounded real response math and explicit Store-backed research admission."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from msplatform.applications import oa_three_zone_response as response
from msplatform.inputs.oa_three_zone_response import OaThreeZoneResponseRequest,load_response_input
from msplatform.applications.oa_three_zone_oracle import evaluate_three_zone_oracle
from msplatform.inputs.oa_three_zone_oracle import OaThreeZoneOracleRequest
from msplatform.applications.oa_two_zone_benchmark import evaluate_two_zone_benchmark
from msplatform.inputs.oa_two_zone_benchmark import OaTwoZoneBenchmarkRequest
from msplatform.results.oa_ideal_evaluations import read_ideal_evaluation_products
from msplatform.io.manifest_records import file_record
from msplatform.storage import ArtifactStore

FIXTURES=Path(__file__).parents[1]/'components/single_reflection_oa_tof_mass_analyzer/analysis/test_support'

class OaThreeZoneResponseTests(unittest.TestCase):
    def setUp(self):
        blocked=patch('msplatform.execution.run_session.RunSession.run_process',side_effect=AssertionError('software math only'))
        blocked.start();self.addCleanup(blocked.stop)

    def store(self,root):
        return ArtifactStore(root,safety_bytes=0,high_water_bytes=100000000,low_water_bytes=80000000)

    def test_public_independent_response_is_cold_typed_and_preserves_input(self):
        from msplatform.compute.api import calculate
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);store=self.store(root/'store');source=FIXTURES/'three_zone_independent_response_input_v1.json'
            before=source.read_bytes()
            result=calculate(OaThreeZoneResponseRequest(source),artifact_store=store)
            self.assertTrue(result['comparison_complete'])
            cold=ArtifactStore(store.root).inspect_run(result['run_id'])
            report=json.loads((cold/'results/response_report.json').read_text())
            tables=read_ideal_evaluation_products(cold/'results',report['products']);rows=tables['rows'].to_pylist()
            self.assertEqual(len(rows),4);self.assertEqual(report['coverage'],{'requested_panel_rows':3,'evaluated_panel_rows':3,'supplemental_reference_rows':1,'total_evaluated_rows':4})
            self.assertFalse(report['research_authorization_asserted']);self.assertIsNone(report['operator_decision'])
            self.assertEqual(rows[0]['matched_control_row_id'],rows[1]['row_id'])
            self.assertEqual(rows[0]['accelerator_zones'],3)
            self.assertEqual(report['selected_row_ids'],[rows[0]['row_id']])
            self.assertNotIn('rows',report);self.assertNotIn('stage_id',report)
            self.assertEqual(before,source.read_bytes())

    def basis(self,root,store):
        oracle=evaluate_three_zone_oracle(OaThreeZoneOracleRequest(FIXTURES/'three_zone_oracle_numerical_fixture_v1.json'),artifact_store=store)
        benchmark_source=FIXTURES/'two_zone_benchmark_numerical_fixture_v1.json'
        benchmark=evaluate_two_zone_benchmark(OaTwoZoneBenchmarkRequest(benchmark_source,oracle['run_id']),artifact_store=store)
        doc=json.loads((FIXTURES/'three_zone_authorized_response_input_v1.json').read_text())
        basis=json.loads(benchmark_source.read_text());doc['numerics']['source']=basis['source']
        doc['numerics']['domain'].update({key:basis['domain'][value] for key,value in [('d1_mm','zone1_length_mm'),('l23_mm','downstream_length_mm'),('delta_v1_v','zone1_voltage_drop_v')]})
        doc['benchmark_input_sha256']=file_record(benchmark_source)['sha256']
        source=root/'response.json';source.write_text(json.dumps(doc))
        decision=dict(schema_version=1,role='oa_three_zone_extension_decision',decision='authorize_third_direction',benchmark_run_id=benchmark['run_id'],benchmark_input_sha256=doc['benchmark_input_sha256'],benchmark_report_sha256=file_record(Path(benchmark['report_path']))['sha256'],approved_by='software fixture operator',reason='Admission-only fixture; no authorized-original scientific conclusion')
        approval=root/'decision.json';approval.write_text(json.dumps(decision))
        return source,approval,decision,benchmark

    def test_research_admission_uses_real_benchmark_oracle_and_explicit_report_bound_human_choice(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);store=self.store(root/'store');source,approval,decision,basis=self.basis(root,store)
            before={p:p.read_bytes() for p in (source,approval,Path(basis['report_path']))}
            request=OaThreeZoneResponseRequest(source,basis['run_id'],approval)
            with patch.object(store,'begin_run',side_effect=AssertionError('admission only')):
                with response.prepare_three_zone_response(request,artifact_store=store) as prepared:
                    self.assertEqual(len(prepared.rows),41);self.assertEqual(prepared.references['benchmark']['run_id'],basis['run_id'])
                    self.assertEqual(prepared.references['benchmark']['report']['sha256'].lower(),decision['benchmark_report_sha256'].lower())
                decision['benchmark_report_sha256']='0'*64;approval.write_text(json.dumps(decision))
                with self.assertRaisesRegex(ValueError,'different benchmark result'):
                    with response.prepare_three_zone_response(request,artifact_store=store):pass
            self.assertEqual(before[source],source.read_bytes());self.assertEqual(before[Path(basis['report_path'])],Path(basis['report_path']).read_bytes())

    def test_research_requires_choice_and_stop_never_creates_a_run(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);store=self.store(root/'store');source=FIXTURES/'three_zone_authorized_response_input_v1.json'
            doc=json.loads(source.read_text());decision=dict(schema_version=1,role='oa_three_zone_extension_decision',decision='stop',benchmark_run_id='a'*32,benchmark_input_sha256=doc['benchmark_input_sha256'],benchmark_report_sha256='b'*64,approved_by='operator',reason='Stop before evaluation')
            approval=root/'decision.json';approval.write_text(json.dumps(decision))
            with patch.object(store,'begin_run',side_effect=AssertionError('no calculation owner')):
                with self.assertRaisesRegex(ValueError,'explicit benchmark and human'):
                    response.evaluate_three_zone_response(OaThreeZoneResponseRequest(source),artifact_store=store)
                result=response.evaluate_three_zone_response(OaThreeZoneResponseRequest(source,'a'*32,approval),artifact_store=store)
                self.assertEqual(result['status'],'cancelled');self.assertIsNone(result['run_id'])
                with self.assertRaisesRegex(ValueError,'does not consume'):
                    response.evaluate_three_zone_response(OaThreeZoneResponseRequest(FIXTURES/'three_zone_independent_response_input_v1.json','a'*32),artifact_store=store)

    def test_original_panel_order_and_matched_controls_preserve_the_scientific_design(self):
        _,_,rows=load_response_input(FIXTURES/'three_zone_authorized_response_input_v1.json')
        self.assertEqual(len(rows),41)
        self.assertEqual([row['accelerator_zones'] for row in rows],[3]*32+[2]*9)
        controls={row['row_id']:row for row in rows[32:40]}
        for row in rows[:32]:
            control=controls[row['matched_control_row_id']]
            self.assertEqual({key:value for key,value in row['outer'].items() if key!='lambda'},
                             {key:value for key,value in control['outer'].items() if key!='lambda'})
            self.assertEqual(control['outer']['lambda'],.5)
        self.assertEqual([row['outer']['lambda'] for row in rows[:4]],[.3,.35,.4,.45])

    def test_wrong_version_is_refused(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);doc=json.loads((FIXTURES/'three_zone_independent_response_input_v1.json').read_text());source=root/'input.json'
            for version in (2,True):
                doc['schema_version']=version;source.write_text(json.dumps(doc))
                with self.assertRaises(ValueError):load_response_input(source)

    def test_offcheckout_current_cli_and_retired_stage_entrance(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            result=subprocess.run([sys.executable,'-I','-m','msplatform.cli','oa-three-zone-response','--input',str(FIXTURES/'three_zone_independent_response_input_v1.json'),'--artifact-root',str(root/'store')],cwd=root,text=True,capture_output=True,timeout=120,check=False)
            self.assertEqual(result.returncode,0,result.stderr)
            for action in ('--plan','--execute'):
                old=subprocess.run([sys.executable,'-I','-m','msplatform.workflows.oa_tof_design.run_theory','absent.json','--stage','T3',action],cwd=root,text=True,capture_output=True,timeout=30,check=False)
                self.assertNotEqual(old.returncode,0);self.assertIn('No module named',old.stderr)
