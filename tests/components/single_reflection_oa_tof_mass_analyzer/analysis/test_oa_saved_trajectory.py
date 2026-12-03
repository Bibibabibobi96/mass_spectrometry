"""Software boundaries for saved OA trajectory extraction; no native solver."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd
import pyarrow.parquet as pq
from msplatform.applications import oa_saved_trajectory as application
from msplatform.execution.context import ExecutionContext
from msplatform.execution.resources import resource_path
from msplatform.execution.run_session import RunSession
from msplatform.inputs.oa_saved_trajectory import OaSavedTrajectoryRequest
from msplatform.io.manifest_records import file_record
from msplatform.results.oa_saved_trajectory import read_saved_trajectory, write_saved_trajectory
from msplatform.storage import ArtifactStore

class SavedTrajectoryTests(unittest.TestCase):
    def test_explicit_dataset_and_ids(self):
        record = {'path':str(Path('C:/test/run_manifest.json')), 'bytes':1, 'sha256':'a'*64, 'exists':True}
        formal = {'path':str(Path('C:/test/asset_manifest.json')), 'bytes':1, 'sha256':'b'*64, 'exists':True}
        request = OaSavedTrajectoryRequest(record,(18,52,97),formal)
        self.assertEqual(request.dataset,'pdset1')
        for ids, dataset in [((18,18),'pdset1'),((True,),'pdset1'),((18,),'wrong')]:
            with self.assertRaises(ValueError): OaSavedTrajectoryRequest(record,ids,formal,dataset)

    def test_original_rows_and_rejections(self):
        original=Path(r'C:\Users\Liao\mass_spectrometry\artifacts\projects\single_reflection_oa_tof_mass_analyzer\runs\20260801_011500__analysis__cross__formal-diagnostics\results\comsol_selected_trajectories.csv')
        if not original.is_file(): self.skipTest('historical witness unavailable')
        before=original.read_bytes()
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary); output=root/'data.parquet'
            write_saved_trajectory(original,output,particle_ids=(18,52,97))
            actual=pq.read_table(output).to_pandas(); expected=pd.read_csv(original,float_precision='round_trip')
            pd.testing.assert_frame_equal(actual,expected,check_dtype=False)
            self.assertEqual(original.read_bytes(),before)
            with self.assertRaises(ValueError): write_saved_trajectory(original,root/'wrong.parquet',particle_ids=(18,))
            changed=root/'changed.csv'; changed.write_text('particle_id,time_us,x_mm,y_mm,z_mm\n18,0,nan,0,0\n',encoding='utf8')
            with self.assertRaises(ValueError): write_saved_trajectory(changed,root/'bad.parquet',particle_ids=(18,))

    @unittest.skipUnless(os.name == 'nt' and shutil.which('pwsh'), 'Windows managed source guard required')
    def test_explicit_cold_source_publishes_once_and_rejects_mismatched_model(self):
        with tempfile.TemporaryDirectory(prefix='oa-trajectory-') as temporary:
            root = Path(temporary)
            flight = root / 'runs' / 'source-flight'
            flight.mkdir(parents=True)
            original = flight / 'model.mph'
            original.write_bytes(b'INERT MODEL IDENTITY FOR SOFTWARE TEST')
            original_record = file_record(original)
            formal = root / 'formal'
            model = formal / 'comsol' / 'model.mph'
            model.parent.mkdir(parents=True)
            shutil.copyfile(original, model)
            original.unlink()
            model_manifest = formal / 'asset_manifest.json'
            model_manifest.write_text(json.dumps(dict(schema_version=1, role='formal_asset_manifest',
                project=application.PROJECT, assets={'comsol_model': dict(file_record(model), path='comsol/model.mph')})),
                encoding='utf-8')
            source_config = flight / 'run_config.json'
            source_config.write_text(json.dumps(dict(project=application.PROJECT, run_id=flight.name,
                mode=application.MODE, inputs={'candidate_mph': str(original)})), encoding='utf-8')
            source_manifest = flight / 'run_manifest.json'
            document = dict(schema_version=2, role='simulation_run_manifest', status='success',
                project=application.PROJECT, mode=application.MODE, run_id=flight.name,
                run_config=file_record(source_config), inputs={'candidate_mph': original_record}, outputs=[])
            source_manifest.write_text(json.dumps(document), encoding='utf-8')
            policy = root / 'policy.json'
            policy.write_text(json.dumps(dict(schema_version=1, role='execution_stage_policy',
                stages={'oa_saved_trajectory': {'limits': dict(wall_clock_seconds=60,
                    transient_run_directory_bytes=40_000_000, process_tree_working_set_bytes=2_000_000_000,
                    minimum_system_available_memory_bytes=100_000_000, compact_final_retained_bytes=20_000_000,
                    automatic_retry_count=0), 'artifact_retention': dict(policy_version=1,
                    **{'class': 'solver_review'}, reason='inert saved-trajectory test')}})), encoding='utf-8')
            context = ExecutionContext(workspace=root, python_executable=Path(sys.executable),
                powershell_executable=Path(shutil.which('pwsh')), tools={'comsol_launcher': Path(sys.executable),
                'matlab_root': Path(sys.executable).parent}, host_state_path=root / 'host.sqlite3',
                policy_path=resource_path('host_resource_policy.json'), stage_policy_path=policy)
            store = ArtifactStore(root / 'store', high_water_bytes=200_000_000,
                                  low_water_bytes=150_000_000, safety_bytes=0)
            expected = {p: p.read_bytes() for p in (model, model_manifest, source_config, source_manifest)}
            run_process = RunSession.run_process
            child = '''import json, sys
from pathlib import Path
run, run_id = Path(sys.argv[1]), sys.argv[2]
(run/'results/saved_trajectory.native.csv').write_text(
    'particle_id,time_us,x_mm,y_mm,z_mm\\n18,0,1.25,2.5,3.75\\n18,1,1.5,2.5,3.75\\n', encoding='utf-8')
(run/'logs/saved_trajectory.bootstrap.log').write_text('STATUS=PASS\\n', encoding='utf-8')
(run/'logs/saved_trajectory.launcher.json').write_text(json.dumps(dict(schema_version=1,
    role='comsol_launcher_completion',run_id=run_id,operations=[{'observation':dict(exit_confirmed=True,
    returncode=0,process_id=111,process_started_at_utc_ticks=222)}],host_release={'inherited':True})),encoding='utf-8')
'''
            calls = []

            def transport(session, operation, **options):
                calls.append(operation)
                self.assertEqual((options['role'], options['stage']), ('COMSOL', 'solver'))
                return run_process(session, operation, executable=Path(sys.executable),
                    arguments=['-c', child, str(session.run_dir), session.run_id], role='GATE',
                    stage='saved_trajectory_fixture', limits=options['limits'],
                    immutable_input_records=options['immutable_input_records'])

            with patch.object(RunSession, 'run_process', transport):
                request = OaSavedTrajectoryRequest(file_record(source_manifest), (18,), file_record(model_manifest))
                product = application.extract_saved_trajectory(request, context=context, artifact_store=store)
                self.assertEqual(calls, ['saved_trajectory'])
                self.assertEqual(store.run_status(product['parent_run_id'])['execution_status'], 'succeeded')
                stage_manifest = Path(product['manifest']['path'])
                result = json.loads(stage_manifest.read_bytes())['products']['saved_trajectory']
                self.assertEqual(result['metadata']['native_particle_solve_count'], 0)
                table = read_saved_trajectory(dict(manifest=product['manifest'], product_id=product['product_id']))
                self.assertEqual(table.column('x_mm').to_pylist(), [1.25, 1.5])
                self.assertFalse((stage_manifest.parent / 'results/saved_trajectory.native.csv').exists())
                self.assertEqual({p: p.read_bytes() for p in expected}, expected)
                document['inputs']['candidate_mph']['sha256'] = '0' * 64
                source_manifest.write_text(json.dumps(document), encoding='utf-8')
                request = OaSavedTrajectoryRequest(file_record(source_manifest), (18,), file_record(model_manifest))
                with self.assertRaisesRegex(ValueError, 'model and historical flight identity differ'):
                    application.extract_saved_trajectory(request, context=context, artifact_store=store)
                self.assertEqual(calls, ['saved_trajectory'])

if __name__ == '__main__': unittest.main()
