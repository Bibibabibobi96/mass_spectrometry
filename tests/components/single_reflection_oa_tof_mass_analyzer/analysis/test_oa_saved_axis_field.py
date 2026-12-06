"""Saved fields preserve observations and reject invalid source combinations."""

from contextlib import nullcontext
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import pyarrow.parquet as pq

from msplatform.inputs.oa_saved_axis_field import OaSavedAxisFieldRequest
from msplatform.io.manifest_records import file_record
from msplatform.results.oa_saved_axis_field import SCHEMA, write_saved_axis_field


def saved_observation_sources(root):
    """Seal source records on disk; inert model bytes must never reach a vendor."""
    from msplatform.adapters.simion.oa_axis_sampling import GEOMETRY_ROLE, ROLES
    from msplatform.applications import oa_saved_axis_field as app
    from msplatform.execution.terminal_publication import publish_terminal_state

    formal = root / 'formal'
    (formal / 'comsol').mkdir(parents=True)
    (formal / 'simion').mkdir()
    model = formal / 'comsol/model.mph'
    model.write_bytes(b'inert archived MPH; no vendor starts')
    diagnostic_root = root / 'historical-diagnostic'
    diagnostic_root.mkdir()
    geometry = diagnostic_root / 'resolved_geometry.json'
    geometry.write_bytes((Path(app.__file__).parents[1] / 'components/single_reflection_oa_tof/config/resolved_geometry.json').read_bytes())
    assets = {'comsol_model': file_record(model, 'solver_native_binary', recorded_path='comsol/model.mph')}
    names = [item['name'] for item in json.loads(geometry.read_text(encoding='utf-8'))['derived']['simion_instances']]
    for role, name in zip((*ROLES, GEOMETRY_ROLE), (*names, 'resolved_geometry.json'), strict=True):
        path = formal / 'simion' / name
        path.write_bytes(role.encode() if role in ROLES else geometry.read_bytes())
        assets[role] = file_record(path, 'solver_native_binary' if role in ROLES else 'required_evidence',
                                   recorded_path='simion/' + name)
    path = formal / 'asset_manifest.json'
    path.write_text(json.dumps(dict(schema_version=1, role='formal_asset_manifest', project=app.PROJECT, assets=assets)), encoding='utf-8')
    formal_record = file_record(path)

    def closed_run(directory, mode, inputs):
        directory.mkdir(exist_ok=True)
        config = directory / 'run_config.json'
        identity = dict(run_id=directory.name, project=app.PROJECT, mode=mode)
        config.write_text(json.dumps(dict(identity, inputs={k: str(v) for k, v in inputs.items()})), encoding='utf-8')
        manifest = dict(identity, schema_version=2, role='simulation_run_manifest', status='success',
                        run_config=file_record(config), inputs={k: file_record(v) for k, v in inputs.items()}, outputs=[])
        publish_terminal_state(directory, {'status': 'success'}, manifest)
        return file_record(directory / 'run_manifest.json')

    flight = closed_run(root / 'historical-flight', app.FLIGHT_MODE, {'candidate_mph': model})
    diagnostic = closed_run(diagnostic_root, app.DIAGNOSTIC_MODE,
                            {'formal_source_manifest': Path(flight['path']), 'formal_comsol_model': model,
                             'resolved_geometry': geometry})
    return formal_record, flight, diagnostic, model, geometry


class InertComsolSamplerSession:
    """Provide only the native process output; keep adapter/model checks real."""
    def __init__(self, run_dir, context, *, expected, writer):
        self.run_dir, self.context, self.writer = run_dir, context, writer
        self.run_id = run_dir.name
        self.expected_operation_ids = expected
        self.input_dir, self.result_dir, self.log_dir = (run_dir / name for name in ('inputs', 'results', 'logs'))
        for path in (self.input_dir, self.result_dir, self.log_dir):
            path.mkdir(parents=True)
        self.inputs, self.operations = {}, []
        self.native_transitions = []

    def native_work_directory(self):
        path = self.run_dir.with_name(self.run_id + '-native-work')
        path.mkdir(exist_ok=True)
        return path

    def mark_native_work_writer_uncertain(self, value):
        self.native_transitions.append(value)

    def add_input(self, name, record):
        self.inputs[name] = record

    def declare_file(self, path, role):
        return path

    def canonical_path(self, path):
        return path

    def run_process(self, operation, **options):
        self.operations.append({'operation_id': operation})
        args = options['arguments']
        def selected(flag):
            return Path(args[args.index(flag) + 1])
        self.writer(self, operation, selected)
        selected('-ReportPath').write_text('STATUS=PASS\n', encoding='utf-8')
        completion = dict(schema_version=1, role='comsol_launcher_completion', run_id=self.run_id,
            operations=[dict(operation_id='launcher-attempt-1', observation=dict(exit_confirmed=True, returncode=0,
                process_id=123, process_started_at_utc_ticks=456))],
            host_release=dict(inherited=True, token='fixture', result=None, error=None))
        selected('-CompletionPath').write_text(json.dumps(completion), encoding='utf-8')


class SavedAxisFieldTests(unittest.TestCase):
    def test_application_holds_exact_formal_family_and_rejects_bad_hash(self):
        import ast
        import os
        from msplatform.applications.oa_saved_axis_field import guard_saved_simion_fields, PROJECT
        from msplatform.adapters.simion import oa_axis_sampling as adapter
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            formal = root / 'formal'
            (formal / 'simion').mkdir(parents=True)
            assets = {}
            for role in (*adapter.ROLES, adapter.GEOMETRY_ROLE):
                path = formal / 'simion' / (role + '.bin')
                path.write_bytes(role.encode())
                assets[role] = file_record(path, 'solver_native_binary' if role in adapter.ROLES else 'required_evidence',
                                           recorded_path='simion/' + path.name)
            manifest = formal / 'asset_manifest.json'
            manifest.write_text(json.dumps(dict(schema_version=1, role='formal_asset_manifest', project=PROJECT, assets=assets)))
            record = file_record(manifest)
            before = {p: p.read_bytes() for p in formal.rglob('*') if p.is_file()}
            with guard_saved_simion_fields(record) as binding:
                self.assertEqual(set(binding['source_paths']), {*adapter.ROLES, adapter.GEOMETRY_ROLE})
                self.assertTrue(Path(binding['native_path_record']['path']).is_file())
                if os.name == 'nt':
                    for p in before:
                        with self.assertRaises(PermissionError):
                            p.write_bytes(b'changed')
            self.assertEqual(before, {p: p.read_bytes() for p in formal.rglob('*') if p.is_file()})
            # Exercise the actual public application scope: Store publication exits
            # before the real formal source guard releases its OS handles.
            from contextlib import contextmanager
            from msplatform.applications import oa_saved_axis_field as application
            simion = root / 'simion.exe'
            simion.write_bytes(b'inert SIMION presence fixture')
            unrelated = {'comsol_launcher': root / 'not-selected-launcher.ps1',
                         'matlab_root': root / 'not-selected-matlab'}
            original_is_file = Path.is_file
            checked = []
            def audit_file(path):
                if path in (unrelated['comsol_launcher'], unrelated['matlab_root'] / 'bin/matlab.exe'):
                    self.fail('SIMION-only axis request must not probe LiveLink')
                if path == simion:
                    checked.append(path)
                return original_is_file(path)
            stages = []
            def assert_held():
                if os.name == 'nt':
                    with self.assertRaises(PermissionError):
                        manifest.write_bytes(b'changed')
            @contextmanager
            def owner(*args, **kwargs):
                assert_held()
                yield {'parent_run_id': 'inert-publication'}
                assert_held()
                stages.append('published_while_guarded')
            def stage(*args, **kwargs):
                assert_held()
                selected = kwargs['action'].keywords['sample'].keywords
                self.assertEqual(selected['source_paths'], binding['source_paths'])
                self.assertEqual(selected['native_path_record'], binding['native_path_record'])
                return {'status': 'success', 'manifest': {'fixture': 'no native launched'}}
            with patch.object(application, 'read_stage_policy', return_value=({'limits': {'transient_run_directory_bytes': 1}, 'artifact_retention': {}}, record)), \
                 patch.object(application, 'standalone_native_store', owner), \
                 patch.object(application, 'run_managed_stage', stage), patch.object(Path, 'is_file', audit_file):
                application.sample_saved_axis_field(OaSavedAxisFieldRequest('simion', record),
                    context=SimpleNamespace(tools=dict(unrelated, simion=simion)), artifact_store=object())
            self.assertEqual(checked, [simion])
            self.assertEqual(stages, ['published_while_guarded'])
            self.assertEqual(before, {p: p.read_bytes() for p in formal.rglob('*') if p.is_file()})
            corrupt = dict(record, sha256='0' * 64)
            with self.assertRaises(ValueError):
                with guard_saved_simion_fields(corrupt):
                    self.fail('bad manifest must fail before sampling')
            selected = formal / 'simion' / (next(iter(adapter.ROLES)) + '.bin')
            selected.write_bytes(b'bad PA bytes')
            with self.assertRaises(ValueError):
                with guard_saved_simion_fields(record):
                    self.fail('bad PA must fail before sampling')
            with patch.object(application, 'read_stage_policy', return_value=({'limits': {'transient_run_directory_bytes': 1}}, record)), \
                    patch.object(application, 'available_simion_2020_executable', side_effect=AssertionError('source must fail first')), \
                    patch.object(application, 'standalone_native_store') as owner:
                with self.assertRaises(ValueError):
                    application.sample_saved_axis_field(OaSavedAxisFieldRequest('simion', record),
                        context=SimpleNamespace(tools={}), artifact_store=object())
                owner.assert_not_called()
            tree = ast.parse(Path(adapter.__file__).read_text(encoding='utf-8'))
            self.assertFalse(any(isinstance(n, ast.ImportFrom) and (n.module or '').startswith('msplatform.execution')
                                 for n in ast.walk(tree)))

    def test_comsol_axis_checks_only_selected_tools_after_real_source_admission(self):
        from msplatform.adapters.comsol.oa_axis_sampling import OPERATION
        from msplatform.applications import oa_saved_axis_field as app
        from msplatform.compute.api import calculate
        from msplatform.execution.terminal_publication import publish_terminal_state
        from msplatform.results.oa_saved_axis_field import read_saved_axis_field
        from msplatform.storage import ArtifactStore

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            formal, flight, diagnostic, model, geometry = saved_observation_sources(root)
            request = OaSavedAxisFieldRequest('comsol', formal, flight, diagnostic)
            store = ArtifactStore(root / 'store')
            launcher, matlab = root / 'inert-launcher.ps1', root / 'bin/matlab.exe'
            launcher.write_bytes(b'# inert'); matlab.parent.mkdir()
            unrelated = {name: root / f'{name}.exe' for name in ('simion', 'solidworks', 'comsol')}
            context = SimpleNamespace(tools=dict(unrelated, comsol_launcher=launcher, matlab_root=root),
                workspace=root, python_executable=root/'inert-python', powershell_executable=root/'inert-powershell',
                policy_path=root/'policy', host_state_path=root/'host.sqlite')
            policy = {'limits': {'transient_run_directory_bytes': 1}, 'artifact_retention': {}}
            real_is_file = Path.is_file
            def audit_file(path):
                if path in unrelated.values():
                    self.fail(f'COMSOL-only axis sampling probed unselected software: {path}')
                return real_is_file(path)
            def inert_receipt(session, operation, selected):
                self.assertEqual(operation, OPERATION)
                self.assertEqual(selected('-ComsolLauncherPath'), launcher)
                self.assertEqual(selected('-MatlabRootPath'), root)
                script = selected('-TaskScript').read_text(encoding='utf-8')
                self.assertIn(str(model), script); self.assertIn(str(geometry), script)
                wire = session.native_work_directory()/'comsol_axis.native.csv'
                self.assertIn(str(wire), script)
                wire.write_text(
                    'region,sample_index,x_mm,y_mm,z_mm,potential_V,Ez_V_per_m\n'
                    'accelerator_source,1,1,0,-0.75,2,-1.25\naccelerator_full,1,1,0,-2.5,-4,2\n'
                    'reflectron,1,3,0,9,0,0\n', encoding='utf-8')

            def stage(*args, **kwargs):
                session = InertComsolSamplerSession(root/'inert-axis', context, expected=(OPERATION,), writer=inert_receipt)
                result = kwargs['action'](session)
                self.assertEqual(session.operations, [{'operation_id': OPERATION}])
                self.assertEqual(result['summary']['solve_calls'], 0)
                self.assertEqual(session.native_transitions, [True, False])
                self.assertFalse(any(session.run_dir.rglob('*.csv')))
                product = result['manifest_extra_fields']['products']
                manifest = dict(schema_version=2, role='simulation_run_manifest', status='success', inputs={},
                    outputs=list(product['axis_field']['data'].values()), products=product)
                publish_terminal_state(session.run_dir, {'status': 'success'}, manifest)
                return {'status': 'success', 'manifest': file_record(session.run_dir/'run_manifest.json')}

            with patch.object(Path, 'is_file', audit_file), \
                    patch.object(app, 'read_stage_policy', return_value=(policy, formal)), \
                    patch.object(app, 'standalone_native_store', return_value=nullcontext({'parent_run_id': 'inert'})) as owner, \
                    patch.object(app, 'run_managed_stage', side_effect=stage) as dispatch:
                with self.assertRaisesRegex(ValueError, 'requires explicit tool: matlab$'):
                    calculate(request, context=context, artifact_store=store)
                owner.assert_not_called(); dispatch.assert_not_called()
                matlab.write_bytes(b'inert MATLAB fixture')
                result = calculate(request, context=context, artifact_store=store)
                self.assertEqual(result['product_id'], 'axis_field')
                self.assertEqual(dispatch.call_args.kwargs['expected_operation_ids'], (OPERATION,))
                sample = dispatch.call_args.kwargs['action'].keywords['sample'].keywords
                self.assertEqual(sample['model']['sha256'], file_record(model)['sha256'])
                self.assertEqual(sample['geometry']['sha256'], file_record(geometry)['sha256'])
                matlab.unlink()
                with patch.object(app, 'comsol_tool_paths', side_effect=AssertionError('cold axis cannot probe')), \
                        patch('subprocess.Popen', side_effect=AssertionError('cold axis cannot launch')):
                    table = read_saved_axis_field({key: result[key] for key in ('manifest', 'product_id')})
                self.assertEqual(table['potential_V'].to_pylist(), [2., -4., 0.])
                owner.reset_mock(); dispatch.reset_mock()
                original = model.read_bytes()
                model.write_bytes(b'!' + original[1:])
                with patch.object(app, 'comsol_tool_paths', side_effect=AssertionError('source must fail first')):
                    with self.assertRaisesRegex(ValueError, 'guarded file SHA-256 does not match'):
                        calculate(request, context=SimpleNamespace(tools={}), artifact_store=store)
                owner.assert_not_called(); dispatch.assert_not_called()

    def test_axis_wire_remains_private_on_both_post_write_failures(self):
        from msplatform.adapters.comsol.oa_axis_sampling import OPERATION, execute_saved_axis_sampling
        from msplatform.applications.oa_saved_axis_field import _publish_observations
        from msplatform.execution.artifact_retention import apply_retention
        from msplatform.execution.completion import no_particle_batch_completion_api
        from msplatform.storage.store import _records
        from functools import partial

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            formal, flight, diagnostic, model_path, geometry_path = saved_observation_sources(root)
            record = lambda path: file_record(path, 'required_evidence')
            sources = dict(source_formal_manifest=formal, source_flight_manifest=flight,
                           source_diagnostic_manifest=diagnostic)
            context = SimpleNamespace(workspace=root, python_executable=root/'inert-python',
                powershell_executable=root/'inert-powershell', policy_path=root/'policy',
                host_state_path=root/'host', tools={'comsol_launcher': root/'inert-comsol', 'matlab_root': root})
            sample = partial(execute_saved_axis_sampling, model=record(model_path), geometry=record(geometry_path),
                             flight_manifest=flight, formal_manifest=formal, diagnostic_manifest=diagnostic)
            for failure in ('bad_table_after_stop', 'unknown_writer'):
                with self.subTest(failure=failure):
                    run = root / 'runs' / failure

                    def write_then_fail(session, operation, selected):
                        self.assertEqual(operation, OPERATION)
                        wire = session.native_work_directory() / 'comsol_axis.native.csv'
                        self.assertIn(str(wire), selected('-TaskScript').read_text(encoding='utf-8'))
                        wire.write_text('invalid,header\n1,2\n', encoding='utf-8')
                        if failure == 'unknown_writer':
                            raise RuntimeError('controlled missing writer receipt')

                    session = InertComsolSamplerSession(run, context, expected=(OPERATION,), writer=write_then_fail)
                    error = (ValueError, 'native wire columns differ') if failure == 'bad_table_after_stop' else (
                        RuntimeError, 'controlled missing writer receipt')
                    with self.assertRaisesRegex(*error):
                        _publish_observations(session, sample=sample, backend='comsol',
                                              manifests=sources, limits={})
                    expected = [True, False] if failure == 'bad_table_after_stop' else [True]
                    self.assertEqual(session.native_transitions, expected)
                    self.assertTrue((session.native_work_directory()/'comsol_axis.native.csv').is_file())
                    if failure == 'bad_table_after_stop':
                        from msplatform.execution.retention import classify_file

                        config = run / 'run_config.json'
                        config.write_text(json.dumps(dict(schema_version=2, artifact_retention={
                            'policy_version': 1, 'class': 'compact', 'reason': None})))
                        apply_retention(config, classifier=classify_file, failed_run=True,
                                        completion_api=no_particle_batch_completion_api)
                        inventory = _records(run)
                        self.assertFalse(any(path.endswith('.csv') for path in inventory))
                    self.assertFalse(any(run.rglob('*.csv')))
                    self.assertFalse((session.result_dir/'axis_field.parquet').exists())

    def test_simion_axis_uses_only_private_wire_with_canonical_null_potential(self):
        from contextlib import contextmanager
        from msplatform.adapters.simion import oa_axis_sampling as adapter
        from msplatform.applications.oa_saved_axis_field import _publish_observations
        import pyarrow.parquet as pq

        with tempfile.TemporaryDirectory() as working:
            root = Path(working)
            session = InertComsolSamplerSession(root/'run', SimpleNamespace(), expected=adapter.OPERATIONS, writer=None)
            source = root/'source.json'
            source.write_text('{}')
            record = file_record(source, 'required_evidence')
            contract = dict(geometry_mm=dict(accelerator_repeller_z=0, accelerator_grid2_z=2,
                            L_flight=10, L_reflectron=2), particle_source=dict(center_z_mm=1, size_z_mm=1),
                            coordinate_convention=dict(accelerator_axis_x=1, reflectron_axis=[3]))

            def operate(operation, arguments, prepared, *, environment, run_in_native_work):
                self.assertEqual(operation, adapter.OPERATIONS[2])
                self.assertIs(run_in_native_work, True)
                wire = Path(environment['OATOF_SIMION_FIELD_CSV'])
                self.assertEqual(wire, session.native_work_directory()/'simion_axis.native.csv')
                wire.write_text('region,sample_index,x_mm,y_mm,z_mm,Ez_V_per_m\n'
                                'accelerator_source,1,1,0,1,-1.25\naccelerator_full,1,1,0,2,2\n'
                                'reflectron,1,3,0,11,0\n')
                Path(environment['OATOF_SIMION_FIELD_REPORT']).write_text('STATUS=PASS\n')

            @contextmanager
            def fixture_workbench(*args, **kwargs):
                yield dict(evidence=dict(geometry=record, no_historical_iob_or_program=True),
                           output=root/'inert.iob', sampler=root/'inert.lua', contract=contract,
                           operation=operate, prepared=[])

            def sample(session, *, limits):
                return adapter.execute_historical_axis_sampling(session, manifest_record=record,
                    admitted_manifest={}, source_paths={}, native_path_record=record, simion_executable=root/'inert',
                    limits=limits)

            with patch.object(adapter, '_historical_sampling_workbench', fixture_workbench):
                result = _publish_observations(session, sample=sample, backend='simion',
                                               manifests={'source_formal_manifest': record}, limits={})
            self.assertEqual(result['summary']['solve_calls'], 0)
            self.assertFalse(any(session.run_dir.rglob('*.csv')))
            table = pq.read_table(session.result_dir/'axis_field.parquet')
            self.assertEqual(table['potential_V'].to_pylist(), [None]*3)
            self.assertEqual(table['Ez_V_per_m'].to_pylist(), [-1.25, 2., 0.])

    def test_shared_comsol_sampler_accepts_existing_vector_private_contract(self):
        from contextlib import contextmanager
        from msplatform.adapters.comsol import oa_axis_sampling as adapter
        from msplatform.io.manifest_records import verify_record

        with tempfile.TemporaryDirectory() as working:
            root = Path(working)
            formal, flight, diagnostic, model, geometry = saved_observation_sources(root)
            context = SimpleNamespace(workspace=root, python_executable=root/'inert-python',
                powershell_executable=root/'inert-powershell', policy_path=root/'policy',
                host_state_path=root/'host', tools={'comsol_launcher': root/'inert-comsol', 'matlab_root': root})

            def write_vector(session, operation, selected):
                self.assertEqual(operation, adapter.VECTOR_OPERATION)
                script = selected('-TaskScript').read_text(encoding='utf-8')
                self.assertIn(str(points), script)
                self.assertIn(str(wire), script)
                wire.write_bytes(b'unchanged vector wire')

            session = InertComsolSamplerSession(root/'vector', context, expected=(adapter.VECTOR_OPERATION,),
                                                writer=write_vector)
            work = session.native_work_directory()
            points, wire = work/'points.csv', work/'vector.native.csv'
            points.write_bytes(b'frozen vector sample coordinates')

            @contextmanager
            def software_identity(path, *, expected_bytes, expected_sha256):
                verify_record('inert vector coordinates', dict(file_record(path), bytes=expected_bytes,
                                                              sha256=expected_sha256))
                yield

            with patch.object(adapter, 'guarded_file_identity', software_identity):
                result = adapter.execute_saved_vector_sampling(session,
                    model=file_record(model), geometry=file_record(geometry), flight_manifest=flight,
                    formal_manifest=formal, diagnostic_manifest=diagnostic, sample_record=file_record(points),
                    limits={}, output=wire)
            self.assertEqual(result['csv'].read_bytes(), b'unchanged vector wire')
            self.assertEqual(session.native_transitions, [True, False])
            self.assertFalse(any(session.run_dir.rglob('*.csv')))

    def test_requires_exact_backend_source_roles(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            assets = root / 'asset_manifest.json'
            flight = root / 'run_manifest.json'
            for path in (assets, flight):
                path.write_text('{}', encoding='utf-8')
            formal, source = map(file_record, (assets, flight))
            request = OaSavedAxisFieldRequest('simion', formal)
            original_hash = request.formal_manifest['sha256']
            formal['sha256'] = '0' * 64
            self.assertEqual(request.formal_manifest['sha256'], original_hash)
            OaSavedAxisFieldRequest('comsol', formal, source, source)
            for options in (('simion', formal, source), ('comsol', formal, source), ('comsol', source, source, source)):
                with self.subTest(options=options), self.assertRaises(ValueError):
                    OaSavedAxisFieldRequest(*options)

    def test_native_wire_preserves_signed_field_and_absent_potential(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            csv = root / 'wire.csv'
            table = root / 'axis.parquet'
            header = 'region,sample_index,x_mm,y_mm,z_mm,Ez_V_per_m\n'
            rows = 'accelerator_source,1,1,0,-0.75,-1.25\naccelerator_full,1,1,0,-2.5,2\nreflectron,1,3,0,9,0\n'
            csv.write_text(header + rows, encoding='utf-8')
            write_saved_axis_field(csv, table, backend='simion')
            actual = pq.read_table(table)
            self.assertTrue(actual.schema.equals(SCHEMA, check_metadata=True))
            self.assertEqual(actual.column('potential_V').to_pylist(), [None, None, None])
            self.assertEqual(actual.column('Ez_V_per_m').to_pylist(), [-1.25, 2, 0])
            for bad in (rows.replace('reflectron,1', 'reflectron,2'), rows.replace('-1.25', 'inf'),
                        rows.replace('reflectron', 'accelerator_full'), rows.replace(',0,-0.75,', ',1,-0.75,')):
                csv.write_text(header + bad, encoding='utf-8')
                with self.assertRaises(ValueError):
                    write_saved_axis_field(csv, root / 'bad.parquet', backend='simion')
                self.assertFalse((root / 'bad.parquet').exists())
            self.assertEqual(actual, pq.read_table(table))

    def test_comsol_preserves_explicit_potential(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            csv, table = root / 'wire.csv', root / 'axis.parquet'
            csv.write_text('region,sample_index,x_mm,y_mm,z_mm,potential_V,Ez_V_per_m\n'
                           'accelerator_source,1,1,0,-0.75,2,-1.25\n'
                           'accelerator_full,1,1,0,-2.5,-4,2\nreflectron,1,3,0,9,0,0\n', encoding='utf-8')
            write_saved_axis_field(csv, table, backend='comsol')
            self.assertEqual(pq.read_table(table).column('potential_V').to_pylist(), [2, -4, 0])
