"""Software boundaries for saved OA trajectory extraction; no native solver."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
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
        record = {'path':str(Path('run_manifest.json').absolute()), 'bytes':1, 'sha256':'a'*64, 'exists':True}
        formal = {'path':str(Path('asset_manifest.json').absolute()), 'bytes':1, 'sha256':'b'*64, 'exists':True}
        request = OaSavedTrajectoryRequest(record,(18,52,97),formal)
        self.assertEqual(request.dataset,'pdset1')
        for ids, dataset in [((18,18),'pdset1'),((True,),'pdset1'),((18,),'wrong')]:
            with self.assertRaises(ValueError): OaSavedTrajectoryRequest(record,ids,formal,dataset)

    def test_exact_particle_id_boundary_in_writer_and_cold_reader(self):
        import pyarrow as pa
        from msplatform.execution.terminal_publication import publish_terminal_state
        from msplatform.results.oa_saved_trajectory import KIND, SCHEMA

        maximum = 2**53
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = ArtifactStore(root / 'store')
            wire = root / 'wire.csv'
            wire.write_text(f'particle_id,time_us,x_mm,y_mm,z_mm\n{maximum + 1},0,1.25,2.5,3.75\n')
            invalid = root / 'invalid.parquet'
            with self.assertRaises(ValueError):
                write_saved_trajectory(wire, invalid, particle_ids=(maximum,))
            self.assertFalse(invalid.exists())
            # Accept exact decimal notation without treating a fractional token as an integer.
            for token in (f'{maximum}.0', f'{maximum}.1'):
                wire.write_text(f'particle_id,time_us,x_mm,y_mm,z_mm\n{token},0,1.25,2.5,3.75\n')
                if token.endswith('.1'):
                    with self.assertRaises(ValueError):
                        write_saved_trajectory(wire, invalid, particle_ids=(maximum,))
                    continue
                write_saved_trajectory(wire, root / 'control.parquet', particle_ids=(maximum,))
            source = file_record(wire)
            for observed in (maximum, maximum + 1):
                run_id = f'inert-trajectory-{observed}'
                with store.inplace_asset('native_stage', run_id, run_id=run_id) as (_, path, _, seal):
                    run = path / 'runs' / run_id
                    run.mkdir(parents=True)
                    trajectory = run / 'trajectory.parquet'
                    pq.write_table(pa.Table.from_arrays([[observed], [0.], [1.25], [2.5], [3.75]], schema=SCHEMA),
                                   trajectory)
                    table = file_record(trajectory, 'required_evidence')
                    metadata = dict(dataset='pdset1', parent_model_saved=False, particle_ids=[maximum],
                        native_particle_solve_count=0, native_field_solve_count=0,
                        source_model=source, source_manifest=source, formal_manifest=source)
                    manifest = dict(schema_version=2, role='simulation_run_manifest', status='success', run_id=run_id,
                        inputs={}, outputs=[table], products={'saved_trajectory': dict(schema_version=1, kind=KIND,
                            status='complete', metadata=metadata, data={'trajectory': table})})
                    publish_terminal_state(run, {'status': 'success'}, manifest)
                    seal()
                reference = dict(manifest=file_record(run / 'run_manifest.json'), product_id='saved_trajectory')
                if observed == maximum:
                    self.assertEqual(read_saved_trajectory(reference)['particle_id'].to_pylist(), [maximum])
                else:
                    with self.assertRaisesRegex(ValueError, 'saved trajectory IDs'):
                        read_saved_trajectory(reference)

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

    def test_native_wire_is_private_and_nested_unknown_exit_cannot_finalize(self):
        for state in ('success', 'stopped_failure', 'unknown_writer', 'outer_success_invalid_receipt'):
            with self.subTest(state=state), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                store = ArtifactStore(root / 'store', high_water_bytes=10_000_000,
                                      low_water_bytes=8_000_000, safety_bytes=0)
                scratch = store.new_work()
                run = root / 'run'
                run.mkdir()
                model = root / 'model.mph'
                model.write_bytes(b'INERT MODEL')
                launcher = root / 'launcher.ps1'
                source = dict(file_record(model))
                declared = []
                writer_uncertain = []

                def declare(path, role):
                    declared.append(path)
                    self.assertNotEqual(path.suffix, '.csv')
                    path.parent.mkdir(parents=True, exist_ok=True)
                    return path

                def transport(_operation, *, arguments, **options):
                    self.assertEqual(writer_uncertain, [True])
                    task = Path(arguments[arguments.index('-TaskScript') + 1])
                    wire = scratch / 'saved_trajectory.native.csv'
                    self.assertIn(f"setenv('OATOF_COMSOL_TRAJECTORY_CSV','{wire}');", task.read_text())
                    wire.write_text('particle_id,time_us,x_mm,y_mm,z_mm\n18,0,1.25,2.5,3.75\n'
                                    '18,1,1.5,2.5,3.75\n', encoding='utf-8')
                    if state != 'unknown_writer':
                        logs = run / 'logs'
                        (logs / 'saved_trajectory.bootstrap.log').write_text('STATUS=PASS\n')
                        (logs / 'saved_trajectory.launcher.json').write_text(json.dumps(dict(schema_version=1,
                            role='comsol_launcher_completion', run_id='fixture',
                            operations=[{'operation_id': 'comsol_attempt_1', 'observation': dict(exit_confirmed=True,
                                returncode=1 if state == 'stopped_failure' else 0,
                                process_id=0 if state == 'outer_success_invalid_receipt' else 111,
                                process_started_at_utc_ticks=222)}],
                            host_release=dict(inherited=True, result=None, error=None, token='owner-token'))))
                    if state in ('stopped_failure', 'unknown_writer'):
                        raise RuntimeError('inert outer process failure')

                ctx = SimpleNamespace(workspace=root, python_executable=Path(sys.executable),
                    powershell_executable=Path(sys.executable), host_state_path=root / 'host.sqlite3',
                    policy_path=root / 'policy.json', tools={'comsol_launcher': Path(sys.executable),
                    'matlab_root': Path(sys.executable).parent})
                session = SimpleNamespace(run_id='fixture', run_dir=run, result_dir=run / 'results',
                    input_dir=run / 'inputs', log_dir=run / 'logs', context=ctx,
                    declare_file=declare, add_input=lambda name, rec: None, native_work_directory=lambda: scratch,
                    mark_native_work_writer_uncertain=writer_uncertain.append, run_process=transport,
                    canonical_path=lambda path: path)
                request = OaSavedTrajectoryRequest(dict(source, path=str(root / 'run_manifest.json')),
                                                   (18,), dict(source, path=str(root / 'asset_manifest.json')))
                with patch.object(application, 'freeze_native_sources', return_value=(launcher, [])):
                    if state == 'success':
                        result = application._action(session, request=request, model=source, limits={})
                        self.assertEqual(result['summary']['solve_calls'], 0)
                        table, = map(Path, result['required_output_paths'])
                        shutil.rmtree(scratch)
                        self.assertEqual(pq.read_table(table)['x_mm'].to_pylist(), [1.25, 1.5])
                    elif state == 'outer_success_invalid_receipt':
                        with self.assertRaisesRegex(ValueError, 'actual process'):
                            application._action(session, request=request, model=source, limits={})
                    else:
                        with self.assertRaisesRegex(RuntimeError, 'inert outer process failure') as error:
                            application._action(session, request=request, model=source, limits={})
                        self.assertEqual(bool(getattr(error.exception, '__notes__', ())), state == 'unknown_writer')
                    if state != 'success':
                        self.assertFalse((session.result_dir / 'saved_trajectory.parquet').exists())
                unconfirmed = state in ('unknown_writer', 'outer_success_invalid_receipt')
                self.assertEqual(writer_uncertain, [True] if unconfirmed else [True, False])
                self.assertEqual(list(run.rglob('*.csv')), [])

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
run, run_id, wire = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
wire.write_text(
    'particle_id,time_us,x_mm,y_mm,z_mm\\n18,0,1.25,2.5,3.75\\n18,1,1.5,2.5,3.75\\n', encoding='utf-8')
(run/'logs/saved_trajectory.bootstrap.log').write_text('STATUS=PASS\\n', encoding='utf-8')
(run/'logs/saved_trajectory.launcher.json').write_text(json.dumps(dict(schema_version=1,
    role='comsol_launcher_completion',run_id=run_id,operations=[{'operation_id':'comsol_attempt_1','observation':dict(exit_confirmed=True,
    returncode=0,process_id=111,process_started_at_utc_ticks=222)}],host_release=dict(inherited=True,result=None,error=None,token='owner-token'))),encoding='utf-8')
'''
            calls = []

            def transport(session, operation, **options):
                calls.append(operation)
                self.assertEqual((options['role'], options['stage']), ('COMSOL', 'solver'))
                private = session.native_work_directory()
                self.assertFalse(private.is_relative_to(session.artifact_run_dir))
                wire = private / 'saved_trajectory.native.csv'
                task = Path(options['arguments'][options['arguments'].index('-TaskScript') + 1])
                self.assertIn(str(wire), task.read_text())
                return run_process(session, operation, executable=Path(sys.executable),
                    arguments=['-c', child, str(session.run_dir), session.run_id, str(wire)], role='GATE',
                    stage='saved_trajectory_fixture', limits=options['limits'],
                    immutable_input_records=options['immutable_input_records'])

            # The fixture has its own scheduler DB. An inherited Changed-test grant belongs
            # to the outer state file and must not be presented to this real process owner.
            private_environment = dict(
                MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN='',
                MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH=str(context.host_state_path),
                MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_OWNER_PID='',
                MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_ROLE='',
            )
            with patch.dict(os.environ, private_environment), patch.object(RunSession, 'run_process', transport):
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
