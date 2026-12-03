"""Versioned stage-wire structure; no source admission is implied."""
import unittest
from msplatform.contracts.stage_wire import (stage_wire_version, request_stage_action,
    completion_runtime, require_current_stage_wire)


class StageWireTests(unittest.TestCase):
    def test_exact_current_and_historical_roles_and_fields(self):
        old = dict(schema_version=1, role="run_artifact_workflow_request",
                   package={"run_id":"old"}, prepared={"owner_kind":"managed_action"})
        new = dict(schema_version=2, role="managed_stage_request",
                   stage={"run_id":"new"}, action={"owner_kind":"managed_action"})
        self.assertEqual(request_stage_action(old)[0]["run_id"], "old")
        self.assertEqual(request_stage_action(new)[0]["run_id"], "new")
        require_current_stage_wire(new, "request")
        with self.assertRaisesRegex(ValueError, "version 2"):
            require_current_stage_wire(old, "request")
        self.assertEqual(completion_runtime(dict(schema_version=1, role="run_artifact_workflow_completion")), {})
        self.assertEqual(completion_runtime(dict(schema_version=2, role="managed_stage_completion",runtime={"x":1})), {"x":1})
        self.assertEqual(stage_wire_version(dict(schema_version=2,role="managed_stage_result"),"result"),2)

    def test_mixed_and_mismatched_or_unversioned_documents_refuse(self):
        for document, kind in [
            (dict(schema_version=1, role="managed_stage_request", stage={}, action={}), "request"),
            (dict(schema_version=2, role="managed_stage_request", stage={}, action={}, package={}), "request"),
            (dict(role="run_artifact_workflow_request", package={}, prepared={}), "request"),
            (dict(schema_version=2, role="managed_stage_completion", package={}), "completion"),
            (dict(schema_version=True, role="run_artifact_workflow_result"), "result"),
        ]:
            with self.subTest(document=document), self.assertRaises(ValueError):
                stage_wire_version(document, kind)


class ManagedStageWireTests(unittest.TestCase):
    def test_real_gate_current_wire_success_and_failed_result(self):
        import hashlib
        import json
        import os
        import sys
        import tempfile
        from dataclasses import replace
        from pathlib import Path
        from msplatform.execution.completion import no_particle_batch_completion_api
        from msplatform.execution.owner import run_managed_stage
        from msplatform.io.manifest_records import file_record
        from msplatform.storage import ArtifactStore
        from tests.contracts import test_execution_runtime

        host=os.environ.get("MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH")
        if os.name != "nt" or not host:
            self.skipTest("shared Windows host ledger required")
        sources=[Path(__file__).resolve(), Path(__import__('msplatform.execution.owner',fromlist=['']).__file__),
                 Path(__import__('msplatform.execution.stage_publication',fromlist=['']).__file__),
                 Path(__import__('msplatform.contracts.stage_wire',fromlist=['']).__file__)]
        before={str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in sources}
        for exit_code in (0,7):
            with self.subTest(exit_code=exit_code), tempfile.TemporaryDirectory() as directory:
                root=Path(directory); helper=test_execution_runtime.NormalOwnerTests();policy=root/'capacity.json'
                policy.write_text(json.dumps(helper._policy()),encoding='utf-8')
                context=replace(helper._context(root),capacity_policy_path=policy,host_state_path=Path(host))
                context.workspace.mkdir(parents=True)
                store=ArtifactStore(root/'store')
                def action(session):
                    session.run_process('fixture',executable=Path(sys.executable),
                        arguments=['-c',f'import sys;sys.exit({exit_code})'],role='GATE',stage='software_tests',limits=None)
                    return dict(status='success',summary={'fixture':'inert'},output_paths=[],
                                required_output_paths=[],retention_preserve_paths=[],manifest_extra_fields={})
                args=helper._arguments(root,action)
                args.update(artifact_store=store, run_id=f'20261203_12000{exit_code}__test__python__stage',
                    expected_operation_ids=('fixture',), operation_dependencies={},
                    action_record=file_record(Path(__file__),'required_evidence'),
                    completion_api=no_particle_batch_completion_api)
                if exit_code:
                    with self.assertRaises(Exception): run_managed_stage(context,**args)
                else:
                    result=run_managed_stage(context,**args)
                    self.assertEqual((result['schema_version'],result['role'],result['status']),
                                     (2,'managed_stage_result','success'))
                with store._db() as db:
                    asset_id=db.execute('SELECT asset_id FROM native_run_ids WHERE run_id=?',(args['run_id'],)).fetchone()[0]
                run=store.asset_status(asset_id)['path']/'runs'/args['run_id']
                request=json.loads((run/'inputs/execution_request.json').read_text(encoding='utf-8-sig'))
                completion=json.loads((run/'results/execution_completion.json').read_text(encoding='utf-8-sig'))
                self.assertEqual((request['schema_version'],request['role']),(2,'managed_stage_request'))
                self.assertEqual((completion['schema_version'],completion['role']),(2,'managed_stage_completion'))
                self.assertEqual(completion['status'],'failed' if exit_code else 'success')
                self.assertEqual(completion['writer_completion']['operations'][0]['observation']['returncode'],exit_code)
                self.assertTrue(completion['writer_completion']['resource_releases'])
                self.assertIn('runtime',completion);self.assertNotIn('package',completion)
                self.assertEqual(stage_wire_version(request,'request'),2)
        self.assertEqual(before,{str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in sources})
