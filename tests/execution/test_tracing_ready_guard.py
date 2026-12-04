"""Ready tracing recovery holds the manifest-bound unit closure."""
import json
import os
import tempfile
import unittest
from dataclasses import replace
from functools import partial
from pathlib import Path

from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.execution.native_source_guard import guard_tracing_recovery
from msplatform.execution.owner import run_managed_stage
from msplatform.applications.tracing_recovery import inspect_tracing_recovery
from msplatform.results.simion_tracing_units import select_tracing_recovery_records
from msplatform.io.manifest_records import file_record
from tests.contracts.test_support import tracing_recovery_store_fixture


def _create_ready_tracing(root, plan):
    from tests.contracts.test_execution_runtime import NormalOwnerTests

    helper=NormalOwnerTests();policy=root/'capacity.json'
    policy.write_text(json.dumps(helper._policy()),encoding='utf-8')
    context=replace(helper._context(root),capacity_policy_path=policy,
        host_state_path=Path(os.environ['MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH']))
    context.workspace.mkdir(parents=True)
    action=partial(tracing_recovery_store_fixture.stopped_tracing_action,plan=plan,status='success')
    args=helper._arguments(root,action)
    store=args['artifact_store']
    args.update(run_id='20261127_160000__test__python__tracing-success',
        expected_operation_ids=('tracing_fly__unit_0001',),operation_dependencies={},
        action_record=file_record(Path(tracing_recovery_store_fixture.__file__),'required_evidence'),
        completion_api=no_particle_batch_completion_api)
    reference=run_managed_stage(context,**args)['manifest']
    return store,reference,context


@unittest.skipUnless(os.name=='nt' and os.environ.get('MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH'),'shared Windows host ledger required')
class ReadyTracingGuardTests(unittest.TestCase):
    def test_ready_index_and_unit_records_stay_held(self):
        from tests.contracts.test_simion_tracing_execution import TracingExecutionPlanTests
        case=TracingExecutionPlanTests();case.setUp();plan=case.plan(unit_size=50)
        with tempfile.TemporaryDirectory() as directory:
            store,reference,context=_create_ready_tracing(Path(directory),plan)
            manifest=json.loads(Path(reference['path']).read_text(encoding='utf-8'))
            index=next(Path(row['path']) for row in manifest['outputs'] if Path(row['path']).name=='tracing_units.json')
            unit=json.loads(index.read_text(encoding='utf-8'))['units'][0]
            with guard_tracing_recovery(store,reference,raw_root=context.workspace/'artifacts',
                recovery_reader=select_tracing_recovery_records):
                self.assertEqual(inspect_tracing_recovery(plan,reference)['reused_unit_keys'],['unit_0001'])
                for path in (index,Path(unit['stdout_record']['path']),Path(unit['process_record']['path'])):
                    with self.assertRaises(PermissionError): path.unlink()
            Path(unit['stdout_record']['path']).unlink()
            with self.assertRaises((OSError,ValueError)):
                with guard_tracing_recovery(store,reference,raw_root=context.workspace/'artifacts',
                recovery_reader=select_tracing_recovery_records): pass
