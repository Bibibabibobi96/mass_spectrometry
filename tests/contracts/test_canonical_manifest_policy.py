"""Actual installed-owner policy/publication/projection regression."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from msplatform.adapters.simion.native_completion import retention_api as native_policy
from msplatform.execution.retention import retention_api as generic_policy
from msplatform.execution.manifest_publication import publish_run_manifest
from msplatform.execution.manifest_verification import main as verify_main
from msplatform.io.manifest_records import verified_successful_run_reference

class CanonicalManifestPolicyTests(unittest.TestCase):
    def test_completed_failed_trace_requires_explicit_native_policy(self):
        with tempfile.TemporaryDirectory() as d:
            run=Path(d); (run/'logs').mkdir()
            trace=run/'logs/simion__batch01.trace.log'; trace.write_text('status,Fly completed.\n',encoding='utf-8')
            (run/'retention_actions.json').write_text(json.dumps(dict(schema_version=1,role='artifact_retention_actions',retention_class='compact',status='complete',preserved=[dict(path='logs/simion__batch01.trace.log',bytes=trace.stat().st_size,retention_role='dense_trajectory',action='retained_completed_native_trace_for_recovery')])),encoding='utf-8')
            config=run/'run_config.json';config.write_text(json.dumps(dict(schema_version=2,run_id='20261017_120000__test__python__manifest-read-reuse',project='fixture',mode='test',inputs={},artifact_retention=dict(policy_version=1,**{'class':'compact'},reason=None))),encoding='utf-8')
            with self.assertRaisesRegex(ValueError,'explicit completion policy'):
                publish_run_manifest(config,'failed',retention_api=generic_policy)
            self.assertFalse((run/'run_manifest.json').exists())
            publish_run_manifest(config,'failed',retention_api=native_policy,output_paths=[trace])
            argv=['verify',str(run/'run_manifest.json'),'--require-status','failed']
            with patch('sys.argv',argv),contextlib.redirect_stdout(io.StringIO()):
                verify_main(retention_api=native_policy)
            with patch('sys.argv',argv),self.assertRaisesRegex(ValueError,'explicit completion policy'):
                verify_main(retention_api=generic_policy)
            trace.write_text('status,Fly incomplete.\n',encoding='utf-8')
            with patch('sys.argv',argv),self.assertRaises(AssertionError):
                verify_main(retention_api=native_policy)

    def test_consumed_projection_and_shared_reference_ignore_only_unconsumed_bytes(self):
        with tempfile.TemporaryDirectory() as d:
            run=Path(d);a=run/'a.txt';b=run/'b.txt';a.write_text('a');b.write_text('b')
            c=run/'run_config.json';c.write_text(json.dumps(dict(schema_version=1,run_id='20261017_120000__test__python__manifest-read-reuse',project='fixture',mode='test',inputs={})))
            publish_run_manifest(c,'success',retention_api=generic_policy,output_paths=[a,b]);b.unlink()
            self.assertEqual(verified_successful_run_reference(run,'a.txt',project='fixture',mode='test'),a.resolve())
            argv=['verify',str(run/'run_manifest.json'),'--consumer-projection-id','fixture_v1','--consumed-output',str(a)]
            with patch('sys.argv',argv),contextlib.redirect_stdout(io.StringIO()):verify_main()
            with patch('sys.argv',['verify',str(run/'run_manifest.json')]),self.assertRaises(AssertionError):verify_main()
            a.write_text('x')
            with patch('sys.argv',argv),self.assertRaisesRegex(AssertionError,'SHA-256 changed'):verify_main()


    def test_managed_store_failed_run_preserves_native_trace_policy(self):
        import shutil
        import sys
        from msplatform.adapters.simion import native_completion
        from msplatform.execution.context import ExecutionContext
        from msplatform.execution.owner import run_managed_stage
        from msplatform.execution.resources import resource_path
        from msplatform.io.manifest_records import file_record
        from msplatform.storage import ArtifactStore

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = ArtifactStore(root / "store")
            budget = root / "budget.json"
            budget.write_text('{"bytes":1000000}', encoding="utf-8")
            context = ExecutionContext(workspace=root / "workspace", python_executable=Path(sys.executable),
                powershell_executable=Path(shutil.which("pwsh") or sys.executable), tools={},
                host_state_path=root / "host.sqlite3", policy_path=resource_path("host_resource_policy.json"))

            def action(session):
                trace = session.declare_file(session.log_dir / "simion__batch01.trace.log", "dense_trajectory")
                trace.write_bytes(b"status,Fly completed.\n")
                return dict(status="failed", summary={"failure_reason": "deliberate failed Store stage"},
                    output_paths=[trace], required_output_paths=[], retention_preserve_paths=[trace],
                    manifest_extra_fields={})

            result = run_managed_stage(context,
                descriptor=dict(project="instrument_assembly", mode="native_policy_fixture", software=[]),
                run_id="20261129_120000__test__python__managed-store-native-policy", payload={},
                committed_new_bytes=1000000, commitment_inputs=[file_record(budget, "required_evidence")],
                retention={"policy_version": 1, "class": "compact", "reason": None},
                expected_operation_ids=(), operation_dependencies={}, action=action,
                action_record=file_record(Path(__file__), "required_evidence"),
                completion_api=lambda: native_completion, artifact_store=store)
            run = Path(result["run_directory"])
            trace = run / "logs/simion__batch01.trace.log"
            self.assertEqual(trace.read_bytes(), b"status,Fly completed.\n")
            manifest = json.loads((run / "run_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["status"], "failed")
            self.assertNotIn("formal_eligible", manifest)
            self.assertNotIn("promotion_authorized", manifest)
            self.assertFalse((run / ".run_terminal_publication.json").exists())
            self.assertEqual(store.run_status(result["store_run_id"])["execution_status"], "failed")
            argv = ["verify", str(run / "run_manifest.json"), "--require-status", "failed",
                "--consumer-projection-id", "managed_store_native_policy_v1",
                "--consumed-output", str(trace)]
            with patch("sys.argv", argv), contextlib.redirect_stdout(io.StringIO()):
                verify_main(retention_api=native_policy)
