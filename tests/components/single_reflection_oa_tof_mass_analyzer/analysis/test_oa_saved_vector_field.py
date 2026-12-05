"""A different model or flight cannot drive an archived vector observation."""

from contextlib import nullcontext
import csv
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from msplatform.compute.api import calculate
from msplatform.inputs.oa_saved_axis_field import OaSavedVectorFieldRequest
from msplatform.io.manifest_records import file_record
from msplatform.storage import ArtifactStore
from tests.components.single_reflection_oa_tof_mass_analyzer.analysis.test_oa_saved_axis_field import (
    InertComsolSamplerSession, saved_observation_sources,
)


class SavedVectorFieldTests(unittest.TestCase):
    def test_comsol_wire_preserves_coordinate_text_without_mirroring_fields(self):
        from msplatform.applications.oa_saved_vector_field import _write_comsol_points

        with tempfile.TemporaryDirectory() as working:
            root = Path(working)
            wire, selection = root / 'simion.csv', root / 'coordinates.csv'
            wire.write_text('particle_id,time_us,x_mm,y_mm,z_mm,Ex_V_per_m,Ey_V_per_m,Ez_V_per_m\n'
                            '18,1.005,-2.4331225666992,0,3.8,4,0,-0.5\n', encoding='utf-8')
            _write_comsol_points(wire, selection)
            self.assertEqual(selection.read_bytes(), b'particle_id,time_us,x_mm,y_mm,z_mm\n18,1.005,-2.4331225666992,0,3.8\n')

    def test_external_trajectory_rejected_before_native_dispatch(self):
        with tempfile.TemporaryDirectory() as working:
            root = Path(working)
            records = {}
            for role in ('formal', 'flight', 'diagnostic', 'trajectory'):
                path = root / role / ('asset_manifest.json' if role == 'formal' else 'run_manifest.json')
                path.parent.mkdir()
                path.write_text('{}', encoding='utf-8')
                records[role] = file_record(path)
            request = OaSavedVectorFieldRequest(*(records[role] for role in ('formal', 'flight', 'diagnostic', 'trajectory')))
            context = SimpleNamespace(tools={})
            store = ArtifactStore(root / 'store')
            with (patch('msplatform.applications.oa_saved_vector_field.read_stage_policy',
                        return_value=({'limits': {'transient_run_directory_bytes': 1}}, {})),
                  patch('msplatform.applications.oa_saved_vector_field.available_simion_2020_executable',
                        side_effect=AssertionError('authority must fail before tool inspection')),
                  patch('msplatform.applications.oa_saved_vector_field.run_managed_stage') as dispatch):
                with self.assertRaisesRegex(ValueError, 'this ArtifactStore'):
                    calculate(request, context=context, artifact_store=store)
                dispatch.assert_not_called()

    def test_ready_vector_trajectory_requires_both_selected_tools_before_dispatch(self):
        from msplatform.adapters.comsol.oa_axis_sampling import VECTOR_OPERATION
        from msplatform.adapters.simion.oa_axis_sampling import VECTOR_OPERATIONS
        from msplatform.applications import oa_saved_vector_field as app
        from msplatform.execution.terminal_publication import publish_terminal_state
        from msplatform.results.oa_saved_trajectory import KIND, read_saved_trajectory, write_saved_trajectory
        from msplatform.results.vector_field_comparison import read_vector_field_comparison

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            formal, flight, diagnostic, model, geometry = saved_observation_sources(root)
            store = ArtifactStore(root / 'store')
            trajectory_csv = root / 'trajectory.csv'
            trajectory_csv.write_text('particle_id,time_us,x_mm,y_mm,z_mm\n18,1,-2.4331225666992,0,3.8\n18,2,2,0,3.9\n', encoding='utf-8')
            run_id = 'inert-saved-oa-trajectory'
            with store.inplace_asset('native_stage', 'vector-fixture', run_id=run_id) as (asset, path, _, seal):
                run = path / 'runs' / run_id
                run.mkdir(parents=True)
                table = write_saved_trajectory(trajectory_csv, run / 'trajectory.parquet', particle_ids=(18,))
                metadata = dict(dataset='pdset1', parent_model_saved=False, particle_ids=[18],
                    native_particle_solve_count=0, native_field_solve_count=0,
                    source_model=file_record(model, 'solver_native_binary'), source_manifest=flight, formal_manifest=formal)
                manifest = dict(schema_version=2, role='simulation_run_manifest', status='success', run_id=run_id,
                    inputs={}, outputs=[table], products={'saved_trajectory': dict(schema_version=1, kind=KIND,
                        status='complete', metadata=metadata, data={'trajectory': table})})
                publish_terminal_state(run, {'status': 'success'}, manifest)
                seal()
            trajectory = file_record(run / 'run_manifest.json')
            request = OaSavedVectorFieldRequest(formal, flight, diagnostic, trajectory)
            reference = {'manifest': trajectory, 'product_id': 'saved_trajectory'}
            protected = [model, geometry, *(Path(r['path']) for r in (formal, flight, diagnostic, trajectory, table))]
            originals = {path: path.read_bytes() for path in protected}
            with patch.object(app, 'comsol_tool_paths', side_effect=AssertionError('cold read must not probe')), \
                    patch.object(app, 'available_simion_2020_executable', side_effect=AssertionError('cold read must not probe')), \
                    patch('subprocess.Popen', side_effect=AssertionError('cold read cannot launch')):
                self.assertEqual(read_saved_trajectory(reference)['particle_id'].to_pylist(), [18, 18])

            simion, launcher, matlab = root / 'simion.exe', root / 'inert-launcher.ps1', root / 'bin/matlab.exe'
            simion.write_bytes(b'inert SIMION fixture'); launcher.write_bytes(b'# inert launcher'); matlab.parent.mkdir()
            unrelated = {name: root / f'{name}.exe' for name in ('solidworks', 'comsol')}
            real_is_file = Path.is_file
            def audit_file(path):
                if path in unrelated.values():
                    self.fail(f'vector sampling probed an unselected executable: {path}')
                return real_is_file(path)
            policy = {'limits': {'transient_run_directory_bytes': 1}, 'artifact_retention': {}}
            coordinates_seen = []
            states = {'failure': None}

            def fake_fields(source, target, xyz):
                with source.open(newline='', encoding='utf-8') as stream:
                    points = list(csv.reader(stream))
                with target.open('w', newline='', encoding='utf-8') as stream:
                    writer = csv.writer(stream, lineterminator='\n')
                    writer.writerow([*points[0], 'Ex_V_per_m', 'Ey_V_per_m', 'Ez_V_per_m'])
                    writer.writerows([*point, *xyz] for point in points[1:])
                return points

            def inert_comsol(session, operation, selected):
                self.assertEqual(operation, VECTOR_OPERATION)
                self.assertEqual(selected('-ComsolLauncherPath'), launcher)
                self.assertEqual(selected('-MatlabRootPath'), root)
                points = session.native_work_directory()/'accelerator_points.native.csv'
                output = session.native_work_directory()/'comsol_vector.native.csv'
                script = selected('-TaskScript').read_text(encoding='utf-8')
                self.assertIn(str(points), script); self.assertIn(str(model), script)
                self.assertIn(str(output), script)
                coordinates_seen.append(fake_fields(points, output, (1., 2., 3.)))

            test = self

            class BothInertSession(InertComsolSamplerSession):
                def native_work_directory(self):
                    if not hasattr(self, 'scratch'):
                        self.scratch = store.new_work()
                    return self.scratch

                def mark_native_work_writer_uncertain(self, value):
                    self.transitions.append(value)

                def declare_file(self, path, role):
                    test.assertNotEqual(path.suffix, '.csv', str(path))
                    return super().declare_file(path, role)

                def run_process(self, operation, **options):
                    if operation == VECTOR_OPERATION:
                        super().run_process(operation, **options)
                        flags = options['arguments']
                        completion = Path(flags[flags.index('-CompletionPath') + 1])
                        record = json.loads(completion.read_text())
                        record['operations'][0]['operation_id'] = 'launcher-attempt-1'
                        record['host_release'].update(token='fixture', result=None, error=None)
                        if states['failure'] == 'unknown':
                            completion.unlink()
                            raise RuntimeError('controlled native failure')
                        if states['failure'] == 'stopped':
                            record['operations'][0]['observation']['returncode'] = 1
                        completion.write_text(json.dumps(record))
                        if states['failure'] == 'stopped':
                            raise RuntimeError('controlled native failure')
                        return
                    self.operations.append({'operation_id': operation})
                    number = VECTOR_OPERATIONS.index(operation) + 1
                    if number == 1:
                        runtime = self.run_dir/'oa_vector_runtime'
                        (runtime/'recorded-fields.iob').write_bytes(b'inert IOB')
                        (runtime/'recorded-fields.fly2').write_bytes(b'inert Fly2')
                    if number <= 2:
                        phase = 'GEOMETRY_IOB' if number == 1 else 'GEOMETRY_IOB_REOPEN'
                        (self.log_dir/f'operation_{number:04d}.stdout.log').write_text(f'SINGLE_REFLECTION_{phase}=PASS', encoding='utf-8')
                    else:
                        env = options['environment']
                        coordinates_seen.append(fake_fields(Path(env['OATOF_ACCELERATOR_SAMPLE_CSV']),
                            Path(env['OATOF_SIMION_VECTOR_FIELD_CSV']), (2., 2., 3.)))
                        test.assertEqual(Path(env['OATOF_SIMION_VECTOR_FIELD_CSV']).parent, self.native_work_directory())
                        (self.log_dir/'simion_vector_sampling.log').write_text('STATUS=PASS\n', encoding='utf-8')

            def stage(context, **opts):
                for key in ('workspace', 'python_executable', 'powershell_executable', 'host_state_path', 'policy_path'):
                    setattr(context, key, root/key)
                session = BothInertSession(root/('inert-vector-' + str(states['failure'])), context,
                    expected=(*VECTOR_OPERATIONS, VECTOR_OPERATION), writer=inert_comsol)
                session.transitions = []
                coordinates_seen.clear()
                if states['failure'] is not None:
                    try:
                        return opts['action'](session)
                    finally:
                        self.assertEqual(session.transitions, [True] if states['failure'] == 'unknown' else [True, False])
                        self.assertTrue((session.scratch/'comsol_vector.native.csv').is_file())
                        self.assertFalse(any(session.run_dir.rglob('*.csv')))
                        self.assertFalse(any(session.result_dir.glob('*.parquet')))
                        # The inert fixture owns no external writer.
                        store.discard_work(session.scratch)
                observed = opts['action'](session)
                self.assertEqual(session.transitions, [True, False])
                self.assertEqual([r['operation_id'] for r in session.operations], [*VECTOR_OPERATIONS, VECTOR_OPERATION])
                self.assertEqual(coordinates_seen[0], coordinates_seen[1])
                self.assertEqual(observed['summary']['rows'], 2)
                self.assertEqual(observed['summary']['solve_calls'], 0)
                metrics = json.loads((session.result_dir/'accelerator_vector_field_metrics.json').read_text(encoding='utf-8'))
                self.assertEqual(metrics['aggregate']['Ex']['difference_mean_V_per_m'], 1.)
                evidence = observed['manifest_extra_fields']['products']['vector_field']['metadata']['private_transfer_fingerprints']
                for key, filename in {'simion_trajectory': 'trajectory.native.csv', 'simion_vector': 'simion_vector.native.csv',
                                      'comsol_points': 'accelerator_points.native.csv', 'comsol_vector': 'comsol_vector.native.csv'}.items():
                    record = file_record(session.scratch/filename)
                    self.assertEqual(set(evidence[key]), {'format', 'columns', 'rows', 'bytes', 'sha256'})
                    self.assertEqual(evidence[key]['rows'], 2)
                    self.assertEqual(evidence[key]['sha256'], record['sha256'])
                    self.assertEqual(evidence[key]['bytes'], record['bytes'])
                store.discard_work(session.scratch)
                self.assertFalse(any(session.run_dir.rglob('*.csv')))
                table = read_vector_field_comparison(session.result_dir, metrics['comparison_product'])
                self.assertEqual(table['particle_id'].to_pylist(), [18, 18])
                self.assertEqual(table['x_mm'].to_pylist(), [-2.4331225666992, 2.0])
                sources = json.loads(table.schema.metadata[b'msplatform'])['source_records']
                self.assertEqual(sources['SIMION']['path'], formal['path'])
                self.assertEqual(sources['COMSOL']['path'], str(model))
                return {'status': observed['status'], 'manifest': trajectory}

            with patch.object(Path, 'is_file', audit_file), \
                    patch.object(app, 'read_stage_policy', return_value=(policy, formal)), \
                    patch.object(app, 'standalone_native_store', return_value=nullcontext({'parent_run_id': 'inert'})) as owner, \
                    patch.object(app, 'run_managed_stage', side_effect=stage) as dispatch:
                for tools, error in (({}, 'configured SIMION executable'),
                    ({'simion': simion}, 'require explicit tool: comsol_launcher, matlab$'),
                    ({'simion': simion, 'comsol_launcher': launcher, 'matlab_root': root}, 'require explicit tool: matlab$')):
                    with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                        calculate(request, context=SimpleNamespace(tools=dict(unrelated, **tools)), artifact_store=store)
                    owner.assert_not_called(); dispatch.assert_not_called()
                matlab.write_bytes(b'inert MATLAB fixture')
                present = dict(unrelated, simion=simion, comsol_launcher=launcher, matlab_root=root)
                result = calculate(request, context=SimpleNamespace(tools=present), artifact_store=store)
                self.assertEqual(result['product_id'], 'vector_field')
                self.assertEqual(owner.call_args.kwargs['required_assets'], (asset,))
                self.assertEqual(dispatch.call_args.kwargs['expected_operation_ids'], (*VECTOR_OPERATIONS, VECTOR_OPERATION))
                self.assertEqual(dispatch.call_args.kwargs['operation_dependencies'][VECTOR_OPERATION], [VECTOR_OPERATIONS[-1]])
                selected = dispatch.call_args.kwargs['action'].keywords
                self.assertEqual(selected['coordinates']['particle_id'].tolist(), [18, 18])
                self.assertEqual(selected['coordinates']['x_mm'].tolist(), [-2.4331225666992, 2.0])
                self.assertEqual(selected['model']['sha256'], metadata['source_model']['sha256'])
                for status in ('stopped', 'unknown'):
                    states['failure'] = status
                    with self.subTest(status=status), self.assertRaisesRegex(RuntimeError, 'controlled native failure'):
                        calculate(request, context=SimpleNamespace(tools=present), artifact_store=store)
            self.assertEqual(originals, {path: path.read_bytes() for path in protected})

    def test_saved_trajectory_cannot_change_model_bytes_or_flight_identity(self):
        from msplatform.applications.oa_saved_vector_field import _require_same_source

        with tempfile.TemporaryDirectory() as working:
            root = Path(working)
            records = {}
            for role in ('source_model', 'source_manifest', 'formal_manifest'):
                path = root / role
                path.write_text(role, encoding='utf-8')
                records[role] = file_record(path)
            sources = {'model': records['source_model'], 'flight': records['source_manifest'],
                       'formal': records['formal_manifest']}
            _require_same_source(records, **sources)
            for role, field, value in (('source_model', 'sha256', '0' * 64),
                                       ('source_manifest', 'path', str(root / 'different_flight'))):
                wrong = {**records, role: {**records[role], field: value}}
                with self.subTest(role=role), self.assertRaisesRegex(ValueError, role):
                    _require_same_source(wrong, **sources)
