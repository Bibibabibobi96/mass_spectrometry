"""Exercise stopped PA source validation with an actual inert Store worker."""
import json
import os
import sys
import tempfile
import unittest
from dataclasses import replace
from functools import partial
from pathlib import Path

from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.execution.owner import run_managed_stage
from msplatform.execution.pa_producer_handoffs import guard_pa_stopped_source
from msplatform.io.manifest_records import file_record
from tests.contracts import test_execution_runtime as owner_fixture


def _failed_pa_action(session, *, transaction, asset_id):
    snapshot = session.declare_file(session.result_dir / 'pa_transaction_snapshot.json', 'required_evidence')
    program = """import hashlib,json,pathlib,sys
config=pathlib.Path(sys.argv[1]); snapshot=pathlib.Path(sys.argv[2]); transaction=pathlib.Path(sys.argv[3])
document={'cache_key':'fixture-key','status':'building','owner':sys.argv[4],
 'producer':{'run_config_path':str(config),'run_config_sha256':hashlib.sha256(config.read_bytes()).hexdigest()}}
data=json.dumps(document,sort_keys=True); transaction.write_text(data); snapshot.write_text(data)
"""
    session.run_process('unit', executable=Path(sys.executable), arguments=['-c', program,
        str(session.run_config), str(snapshot), str(transaction), asset_id],
        role='GATE', stage='software_tests', limits=None)
    failure = RuntimeError('inert PA producer failed')
    failure.failure_output_paths = [str(snapshot)]
    raise failure


@unittest.skipUnless(os.name == 'nt' and os.environ.get('MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH'),
                     'shared Windows host ledger required')
class StoppedPaSourceTests(unittest.TestCase):
    def test_worker_snapshot_and_stopped_stage_are_bound(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            helper = owner_fixture.NormalOwnerTests()
            policy = root / 'capacity.json'
            policy.write_text(json.dumps(helper._policy()), encoding='utf-8')
            context = replace(helper._context(root), capacity_policy_path=policy,
                host_state_path=Path(os.environ['MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH']))
            context.workspace.mkdir(parents=True)
            args = helper._arguments(root, _failed_pa_action)
            store = args['artifact_store']
            with store.inplace_asset('simion_pa_family', 'fixture-store-key') as (asset, pa_dir, _, _):
                transaction = pa_dir / 'transaction.json'
            args.update(action=partial(_failed_pa_action, transaction=transaction, asset_id=asset),
                run_id='20261127_150003__test__python__pa', expected_operation_ids=('unit',),
                operation_dependencies={}, action_record=file_record(Path(__file__), 'required_evidence'),
                completion_api=no_particle_batch_completion_api)
            with self.assertRaisesRegex(RuntimeError, 'inert PA producer failed'):
                run_managed_stage(context, **args)
            manifest_path = next(store.root.glob('assets/native_stage/*/*/runs/*/run_manifest.json'))
            manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
            snapshot = next(row for row in manifest['outputs'] if Path(row['path']).name == 'pa_transaction_snapshot.json')
            def select(path):
                self.assertEqual(path, transaction)
                self.assertEqual(store.asset_status(asset)['state'], 'publishing')
                return 'fixture-key', json.loads(path.read_text(encoding='utf-8'))
            arguments = dict(transaction_path=transaction, expected_cache_key='fixture-key', select_transaction=select)
            with guard_pa_stopped_source(store, file_record(manifest_path), snapshot, **arguments) as (source, _):
                self.assertEqual(source['status'], 'failed')
                with self.assertRaises(PermissionError):
                    transaction.unlink()
            with self.assertRaisesRegex(ValueError, 'snapshot differs'):
                with guard_pa_stopped_source(store, file_record(manifest_path), snapshot,
                        **dict(arguments, expected_cache_key='wrong')):
                    pass
            with store._db() as db:
                token = db.execute("SELECT work FROM assets WHERE path LIKE 'assets/native_stage/%'").fetchone()[0][8:]
                binding = db.execute('SELECT binding_id FROM native_binding_controls WHERE control_id=?',
                                     (token,)).fetchone()[0]
            with store._transaction() as db:
                db.execute("UPDATE native_bindings SET state='active' WHERE id=?", (binding,))
            try:
                with self.assertRaises(ValueError):
                    with guard_pa_stopped_source(store, file_record(manifest_path), snapshot, **arguments):
                        pass
            finally:
                with store._transaction() as db:
                    db.execute("UPDATE native_bindings SET state='complete' WHERE id=?", (binding,))
            transaction.write_text('{}', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'snapshot differs'):
                with guard_pa_stopped_source(store, file_record(manifest_path), snapshot, **arguments):
                    pass
