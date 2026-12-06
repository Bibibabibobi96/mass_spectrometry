"""Independent T1 analytic calculation and sole common Store publication."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from msplatform.applications import oa_three_zone_oracle as oracle
from msplatform.inputs.oa_three_zone_oracle import OaThreeZoneOracleRequest
from msplatform.storage import ArtifactStore

FIXTURE = Path(__file__).parents[1]/'components/single_reflection_oa_tof_mass_analyzer/analysis/test_support/three_zone_oracle_input_v1.json'


class OaThreeZoneOracleTests(unittest.TestCase):
    def setUp(self):
        blocked = patch('msplatform.execution.run_session.RunSession.run_process',
                        side_effect=AssertionError('No managed/native action in software oracle test'))
        blocked.start(); self.addCleanup(blocked.stop)

    def store(self, root):
        return ArtifactStore(root/'store', safety_bytes=0,
            high_water_bytes=100_000_000, low_water_bytes=80_000_000)

    def test_scientific_failure_is_a_complete_cold_store_analysis_and_raw_input_is_held(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);source=root/'input.json';shutil.copyfile(FIXTURE,source)
            before=source.read_bytes();store=self.store(root)
            original=oracle.validate_three_zone_oracle
            def observed(*args,**kwargs):
                if sys.platform=='win32':
                    with self.assertRaises(PermissionError):source.write_bytes(b'cannot mutate held input')
                return original(*args,**kwargs)
            with patch.object(oracle,'validate_three_zone_oracle',side_effect=observed):
                result=oracle.evaluate_three_zone_oracle(OaThreeZoneOracleRequest(source),artifact_store=store)
            self.assertEqual(result['scientific_status'],'FAIL')
            self.assertEqual(result['execution_status'],'succeeded')
            cold=ArtifactStore(store.root).inspect_run(result['run_id'])
            report=json.loads((cold/'results/oracle_report.json').read_text())
            self.assertEqual(report['role'],'oa_three_zone_oracle_report')
            self.assertTrue(report['facts']['derivative_fixture_passed'])
            self.assertFalse(report['facts']['focus_translation_policy_passed'])
            self.assertNotIn('stage_id',report);self.assertNotIn('campaign_id',report)
            self.assertNotIn('models',report)
            self.assertFalse((cold/'stage_receipt.json').exists())
            manifest=json.loads((cold/'run_manifest.json').read_text())
            self.assertEqual(manifest['execution_status'],'succeeded')
            self.assertEqual((cold/'inputs/oracle_input.json').read_bytes(),before)
            self.assertEqual(source.read_bytes(),before)
            inventory=json.loads((cold/'inputs/source_inventory.json').read_text())
            self.assertIn('msplatform/assembly/models/oa_tof/three_zone_oracle.py',inventory)
            self.assertFalse(any('workflows/' in name for name in inventory))
            source.unlink()
            self.assertEqual(ArtifactStore(store.root).inspect_run(result['run_id']),cold)

    def test_campaign_facade_wrong_versions_and_nonpositive_budget_refused_before_owner(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);store=self.store(root);base=json.loads(FIXTURE.read_text())
            for change in ({'campaign_id':'legacy','stage_id':'T1'}, {'schema_version':True},
                           {'relative_tolerance':0.}, {'role':'oatof_three_zone_solver_free_funnel'}):
                with self.subTest(change=change):
                    source=root/'bad.json';source.write_text(json.dumps(dict(base,**change)))
                    with patch.object(store,'begin_run',side_effect=AssertionError('must refuse before owner')):
                        with self.assertRaises(ValueError):
                            oracle.evaluate_three_zone_oracle(OaThreeZoneOracleRequest(source),artifact_store=store)
            with self.assertRaisesRegex(ValueError,'positive integer'):
                oracle.evaluate_three_zone_oracle(OaThreeZoneOracleRequest(FIXTURE,budget_bytes=True),artifact_store=store)

    def test_retired_theory_cli_cannot_start_a_run(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            retired='msplatform.workflows.oa_tof_design.run_theory'
            result=subprocess.run([sys.executable,'-I','-B','-m',retired,
                str(root/'never_read_campaign.json'),'--execute','--stage','T1','--output-dir',str(root/'no_run')],
                cwd=root,capture_output=True,timeout=30)
            self.assertNotEqual(result.returncode,0)
            missing=(f': No module named {retired}', *(
                f'Error while finding module specification for {retired!r} '
                f'(ModuleNotFoundError: No module named {name!r})'
                for name in ('msplatform.workflows','msplatform.workflows.oa_tof_design',retired)
            ))
            stderr=result.stderr.decode('utf-8').strip()
            self.assertTrue(stderr.endswith(missing),stderr)
            self.assertFalse((root/'no_run').exists())

    def test_public_calculate_and_cli_publish_real_scientific_fail_with_exit_one(self):
        from msplatform.compute.api import calculate
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);source=root/'input.json';shutil.copyfile(FIXTURE,source)
            before=source.read_bytes();store=self.store(root)
            result=calculate(OaThreeZoneOracleRequest(source),artifact_store=store)
            self.assertEqual(result['scientific_status'],'FAIL')
            self.assertEqual(result['execution_status'],'succeeded')
            self.assertEqual(Path(result['published_run']),store.inspect_run(result['run_id']))
            command=[sys.executable,'-I','-B','-m','msplatform.cli','oa-three-zone-oracle',
                     '--input',str(source),'--artifact-root',str(root/'cli-store')]
            invoked=subprocess.run(command,cwd=root,capture_output=True,timeout=30)
            self.assertEqual(invoked.returncode,1,invoked.stdout+invoked.stderr)
            published=json.loads(invoked.stdout)
            self.assertEqual(published['scientific_status'],'FAIL')
            self.assertEqual(published['execution_status'],'succeeded')
            cold=ArtifactStore(root/'cli-store').inspect_run(published['run_id'])
            report=json.loads((cold/'results/oracle_report.json').read_text())
            self.assertFalse(report['facts']['fixture_passed'])
            self.assertFalse(report['facts']['focus_translation_policy_passed'])
            self.assertEqual((cold/'inputs/oracle_input.json').read_bytes(),before)
            self.assertEqual(source.read_bytes(),before)
            refused=subprocess.run([*command,'--stage','T1'],cwd=root,capture_output=True,timeout=30)
            self.assertEqual(refused.returncode,2)
            self.assertIn(b'unrecognized arguments',refused.stderr)
