"""Ready tracking recovery holds the manifest-bound unit closure."""
import json
import os
import tempfile
import unittest
from dataclasses import replace
from functools import partial
from pathlib import Path

from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.execution.native_source_guard import guard_tracking_recovery
from msplatform.execution.owner import run_managed_stage
from msplatform.backends.simion.tracking_units import inspect_tracking_recovery
from msplatform.io.manifest_records import file_record
from tests.contracts.test_support import tracking_recovery_store_fixture


def _create_ready_tracking(root, plan):
    from tests.contracts.test_execution_runtime import NormalOwnerTests

    helper=NormalOwnerTests();policy=root/'capacity.json'
    policy.write_text(json.dumps(helper._policy()),encoding='utf-8')
    context=replace(helper._context(root),capacity_policy_path=policy,
        host_state_path=Path(os.environ['MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH']))
    context.workspace.mkdir(parents=True)
    action=partial(tracking_recovery_store_fixture.stopped_tracking_action,plan=plan,status='success')
    args=helper._arguments(root,action)
    store=args['artifact_store']
    args.update(run_id='20261127_160000__test__python__tracking-success',
        expected_operation_ids=('track_fly__unit_0001',),operation_dependencies={},
        action_record=file_record(Path(tracking_recovery_store_fixture.__file__),'required_evidence'),
        completion_api=no_particle_batch_completion_api)
    reference=run_managed_stage(context,**args)['manifest']
    return store,reference,context


@unittest.skipUnless(os.name=='nt' and os.environ.get('MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH'),'shared Windows host ledger required')
class ReadyTrackingGuardTests(unittest.TestCase):
    def test_ready_index_and_unit_records_stay_held(self):
        from tests.contracts.test_simion_tracking_execution import TrackingExecutionPlanTests
        case=TrackingExecutionPlanTests();case.setUp();plan=case.plan(unit_size=50)
        with tempfile.TemporaryDirectory() as directory:
            store,reference,context=_create_ready_tracking(Path(directory),plan)
            manifest=json.loads(Path(reference['path']).read_text(encoding='utf-8'))
            index=next(Path(row['path']) for row in manifest['outputs'] if Path(row['path']).name=='tracking_units.json')
            unit=json.loads(index.read_text(encoding='utf-8'))['units'][0]
            with guard_tracking_recovery(store,reference,raw_root=context.workspace/'artifacts'):
                self.assertEqual(inspect_tracking_recovery(plan,reference)['reused_unit_keys'],['unit_0001'])
                for path in (index,Path(unit['stdout_record']['path']),Path(unit['process_record']['path'])):
                    with self.assertRaises(PermissionError): path.unlink()
            Path(unit['stdout_record']['path']).unlink()
            with self.assertRaises((OSError,ValueError)):
                with guard_tracking_recovery(store,reference,raw_root=context.workspace/'artifacts'): pass
