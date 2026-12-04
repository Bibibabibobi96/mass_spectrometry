"""Read exact recorded RF Run state without authoring or selecting a study."""
from pathlib import Path
import json
import shutil
import sys
import tempfile
import unittest

PROJECT_ID='rf_multipole_ion_optics'
RUN_ID='20260731_143000__sim__simion__quad-noacc-radial-h15-r015-z020-t160'

class RecordedRunStatusTests(unittest.TestCase):
    def _status_context(self, root):
        from msplatform.execution.context import ExecutionContext
        from msplatform.execution.resources import resource_path
        from msplatform.storage import ArtifactStore
        context = ExecutionContext(workspace=root/"workspace", python_executable=Path(sys.executable),
            powershell_executable=Path(sys.executable), tools={}, host_state_path=root/"host.sqlite3",
            policy_path=resource_path("host_resource_policy.json"))
        return context, ArtifactStore(root/"store")


    def test_explicit_recorded_status_holds_same_store_source_and_rejects_tampering(self):
        from msplatform.applications.rf_comparison_admission import hold_comparison_run_sources
        from msplatform.results.rf_run_status import read_run_status
        from msplatform.io.manifest_records import file_record
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);_context,store=self._status_context(root)
            with store.inplace_asset("native_stage","explicit-status-test",run_id=RUN_ID) as (_asset,asset,_claim,seal):
                run=asset/"runs"/RUN_ID;run.mkdir(parents=True)
                config=run/"run_config.json";config.write_text(json.dumps(dict(project=PROJECT_ID,run_id=RUN_ID)))
                output=run/"observation.txt";output.write_text("observed")
                manifest=run/"run_manifest.json";manifest.write_text(json.dumps(dict(project=PROJECT_ID,run_id=RUN_ID,status="success",run_config=file_record(config),inputs={},outputs=[file_record(output)])));seal()
            with patch.object(store,"claim",wraps=store.claim) as claim,patch.object(store,"claim_verified",side_effect=AssertionError("unconsumed payload rehash")):
                with hold_comparison_run_sources(store,[RUN_ID]) as sources:
                    result=read_run_status(project_id=PROJECT_ID,run_id=RUN_ID,**sources[RUN_ID])
                claim.assert_called_once_with(_asset)
            self.assertEqual(result,("SUCCESS",str(manifest.resolve())))
            output.write_text("tampered")
            with hold_comparison_run_sources(store,[RUN_ID]) as sources,self.assertRaisesRegex(AssertionError,"SHA-256 changed"):
                read_run_status(project_id=PROJECT_ID,run_id=RUN_ID,**sources[RUN_ID])
            output.write_text("observed");manifest.unlink()
            with hold_comparison_run_sources(store,[RUN_ID]) as sources:
                self.assertEqual(read_run_status(project_id=PROJECT_ID,run_id=RUN_ID,**sources[RUN_ID])[0],"PRESENT_WITHOUT_MANIFEST")
            shutil.rmtree(run)
            with hold_comparison_run_sources(store,[RUN_ID]) as sources,self.assertRaisesRegex(FileNotFoundError,"Selected ready run directory is missing"):
                read_run_status(project_id=PROJECT_ID,run_id=RUN_ID,**sources[RUN_ID])


    def test_explicit_recorded_status_keeps_nonready_source_states(self):
        from msplatform.applications.rf_comparison_admission import hold_comparison_run_sources
        from msplatform.results.rf_run_status import read_run_status
        for state,expected in (("publishing","PRESENT_UNPUBLISHED"),("failed","UNAVAILABLE"),("deleted","UNAVAILABLE")):
            with self.subTest(state=state),tempfile.TemporaryDirectory() as temporary:
                root=Path(temporary);_context,store=self._status_context(root)
                with store.inplace_asset("native_stage","nonready-status-test",run_id=RUN_ID) as (_asset,asset,_claim,seal):
                    (asset/"retained-fact.txt").write_text("software-only status fixture")
                    if state=="failed":seal(failure_reason="explicit fixture publication failure")
                    elif state=="deleted":seal()
                if state=="deleted":store.collect(target_bytes=1)
                with hold_comparison_run_sources(store,[RUN_ID]) as sources:
                    self.assertEqual(sources[RUN_ID]["source_state"],state)
                    self.assertEqual(read_run_status(project_id=PROJECT_ID,run_id=RUN_ID,**sources[RUN_ID])[0],expected)


    def test_explicit_cold_status_reports_nonready_sources_conservatively(self):
        from msplatform.results.rf_run_status import read_run_status
        missing = Path("explicit-unavailable-source")
        for state, expected in ((None,"NOT_STARTED"),("publishing","PRESENT_UNPUBLISHED"),
                                ("failed","UNAVAILABLE"),("deleted","UNAVAILABLE")):
            self.assertEqual(read_run_status(None if state is None else missing, source_state=state,
                project_id=PROJECT_ID,run_id=RUN_ID), (expected,None))
        with self.assertRaises(ValueError):
            read_run_status(missing, source_state=None,project_id=PROJECT_ID,run_id=RUN_ID)
