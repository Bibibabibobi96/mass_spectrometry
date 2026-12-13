"""Software tests for the actual Assembly geometry stage; no COMSOL launch."""
import copy
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from msplatform import assembly, components, examples
from msplatform.adapters.comsol import geometry_execution as subject
from msplatform.applications import comsol_tracing as application


def real_assembly():
    case = examples.load_example_document('rf_split_oatof_native_small_v1')
    parts = {key: components.resolve_component(value) for key, value in case['component_requests'].items()}
    return assembly.assemble(case['composition'], parts)


class ComsolResourceOwnershipTests(unittest.TestCase):
    def test_registered_resources_have_one_actual_adapter_owner(self):
        import importlib
        from msplatform.adapters.comsol import resources
        root = Path(resources.__file__).parent
        self.assertEqual(resources.native_resource_directory(), root / 'matlab')
        for name in resources.NATIVE_RESOURCES | resources.LAUNCHER_RESOURCES:
            directory = 'launcher' if name in resources.LAUNCHER_RESOURCES else 'matlab'
            self.assertEqual(resources.native_resource_path(name), root / directory / name)
            self.assertTrue(resources.native_resource_text(name))
        with self.assertRaises(ModuleNotFoundError):
            importlib.import_module('msplatform.backends.comsol.resources')

    def test_python_technology_has_one_actual_adapter_owner(self):
        import importlib
        import msplatform.adapters.comsol as adapter
        modules = (
            'native_execution', 'model_execution', 'ei_model', 'wehnelt_model',
            'geometry_execution', 'assembly_geometry',
            'assembly_electrostatic_model', 'assembly_field_solution', 'assembly_field_export',
            'assembly_particle_tracing', 'particle_data', 'detector_facts', 'ip_prism',
            'gas_flow', 'historical_detector_extraction', 'paired_static_model',
            'paired_static_model_source', 'rf_stationary_field', 'corridor_field',
        )
        for name in modules:
            with self.subTest(module=name):
                actual = importlib.import_module('msplatform.adapters.comsol.' + name)
                self.assertEqual(Path(actual.__file__).parent, Path(adapter.__file__).parent)
                with self.assertRaises(ModuleNotFoundError):
                    importlib.import_module('msplatform.backends.comsol.' + name)
        # Pre-pulse observation selection remains read-only; the export
        # operation and its adapter module are retired, not relocated.
        from msplatform.results.single_reflection_source import select_timed_pre_pulse_states
        self.assertEqual(select_timed_pre_pulse_states.__module__, 'msplatform.results.single_reflection_source')
        for namespace in ('adapters', 'backends'):
            with self.assertRaises(ModuleNotFoundError):
                importlib.import_module(f'msplatform.{namespace}.comsol.prepulse_replay')
        with self.assertRaises(ModuleNotFoundError):
            importlib.import_module('msplatform.adapters.comsol.assembly_native_scope')
        from msplatform.adapters.comsol import assembly_electrostatic_model, assembly_field_solution, assembly_geometry
        self.assertFalse(hasattr(assembly_electrostatic_model, 'prepare_model'))
        self.assertFalse(hasattr(assembly_field_solution, 'solve_stationary'))
        self.assertFalse(hasattr(assembly_geometry, 'project_assembly_geometry'))

    def test_unknown_or_missing_resource_has_no_checkout_fallback(self):
        from msplatform.adapters.comsol import resources
        for name in ('../matlab/solve_assembly_stationary.m', 'future_unknown.m'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                resources.native_resource_path(name)
        with TemporaryDirectory() as directory, patch.object(resources, 'files', return_value=Path(directory)):
            with self.assertRaises(FileNotFoundError):
                resources.native_resource_path('solve_assembly_stationary.m')
            with self.assertRaises(FileNotFoundError):
                resources.native_resource_directory()

    def test_actual_freezer_uses_adapter_sources_and_refuses_changed_copy(self):
        from msplatform.adapters.comsol.resources import native_resource_path
        from msplatform.adapters.comsol.native_execution import freeze_native_sources
        from msplatform.io.manifest_records import verify_record
        with TemporaryDirectory() as directory:
            inputs = []
            session = SimpleNamespace(input_dir=Path(directory), declare_file=lambda path, role: path,
                                      add_input=lambda name, record: inputs.append((name, record)))
            launcher, records = freeze_native_sources(session, ('assembly_geometry_stage.m',))
            expected = Path(directory) / 'native_sources/msplatform/adapters/comsol/launcher/run_comsol_r2025b.ps1'
            self.assertEqual(launcher, expected)
            self.assertEqual(launcher.read_bytes(), native_resource_path('run_comsol_r2025b.ps1').read_bytes())
            self.assertEqual(len(records), len(inputs))
            bootstrap = launcher.parent.parent / 'matlab/comsolstartup.m'
            self.assertEqual(bootstrap.read_bytes(), native_resource_path('comsolstartup.m').read_bytes())
            self.assertEqual(sum(Path(record['path']) == bootstrap for record in records), 1)
            implementation = Path(directory) / 'native_sources/msplatform/adapters/comsol/native_execution.py'
            from msplatform.adapters.comsol import native_execution
            self.assertEqual(implementation.read_bytes(), Path(native_execution.__file__).read_bytes())
            self.assertFalse((Path(directory) / 'native_sources/msplatform/backends/comsol/native_execution.py').exists())
            for record in records:
                verify_record('frozen implementation', record)
            selected = next(row for row in records if Path(row['path']) == launcher)
            launcher.write_bytes(launcher.read_bytes() + b'\n# changed frozen copy\n')
            with self.assertRaises(AssertionError):
                verify_record('frozen implementation', selected)


class ComsolAssemblyGeometryExecutionTests(unittest.TestCase):
    def test_public_stage_freezes_complete_projection_and_uses_existing_owner(self):
        from msplatform.examples import load_example_document

        study = load_example_document('rf_split_oatof_native_small_v1')
        parts = {key: components.resolve_component(value) for key, value in study['component_requests'].items()}
        instrument = assembly.assemble(study['composition'], parts)
        before = copy.deepcopy(instrument.composition_plan)
        with TemporaryDirectory() as folder:
            root = Path(folder)
            launcher = root / 'comsol.exe'
            launcher.write_bytes(b'fixture executable')
            context = SimpleNamespace(tools={
                'comsol_launcher': launcher, 'matlab_root': root,
                'simion': root / 'not-installed-simion.exe', 'solidworks': root / 'not-installed-solidworks.exe',
            })
            policy = {'limits': {'transient_run_directory_bytes': 1}, 'artifact_retention': {}}
            store = object()
            with patch.object(application, 'read_stage_policy', return_value=(policy, {'identity': 'policy'})), \
                 patch.object(application, 'run_managed_stage', return_value={'manifest': {'identity': 'manifest'}}) as owner, \
                 patch.object(application, 'open_artifact', return_value='opened') as reader:
                with self.assertRaisesRegex(ValueError, 'COMSOL geometry requires explicit available tool: matlab$'):
                    application.build_geometry(instrument, outer_box_mm={'min': [-1000]*3, 'max': [1000]*3},
                        geometry_validation={'position_mm': 1e-6, 'normal_abs': 1e-9}, context=context, artifact_store=store)
                owner.assert_not_called()
                (root / 'bin').mkdir()
                (root / 'bin' / 'matlab.exe').write_bytes(b'inert MATLAB fixture')
                output = application.build_geometry(instrument, outer_box_mm={'min': [-1000]*3, 'max': [1000]*3},
                    geometry_validation={'position_mm': 1e-6, 'normal_abs': 1e-9}, context=context, artifact_store=store)
            self.assertEqual(output, 'opened')
            self.assertEqual(instrument.composition_plan, before)
            call = owner.call_args.kwargs
            self.assertIs(call['artifact_store'], store)
            self.assertFalse(hasattr(subject, 'build_geometry'))
            self.assertIs(call['action'].func, subject.execute_geometry)
            self.assertEqual(call['action_record']['path'], str(Path(subject.__file__).resolve()))
            from msplatform.assembly import factory, resolve_assembly
            from msplatform.io.manifest_records import file_record

            self.assertEqual(call['commitment_inputs'][0], {'identity': 'policy'})
            self.assertCountEqual(call['commitment_inputs'][1:], [
                file_record(Path(module.__file__).resolve(), 'required_evidence')
                for module in (factory, resolve_assembly, application)
            ])
            self.assertEqual(call['expected_operation_ids'], ('build_geometry', 'reopen_geometry'))
            self.assertEqual(call['operation_dependencies'], {'reopen_geometry': ['build_geometry']})
            self.assertEqual(call['payload']['geometry_validation'], {'position_mm': 1e-6, 'normal_abs': 1e-9})
            projection = call['payload']['projection']
            self.assertEqual(len(projection['members']), 77)
            self.assertEqual(len(projection['electrode_groups']), 51)
            self.assertEqual({component['component_id'] for component in call['payload']['assembly']['composition_plan']['components'].values()},
                             {'rf_multipole_ion_optics', 'orthogonal_accelerator', 'single_reflection_tof'})
            self.assertEqual(call['payload']['assembly']['composition_plan'], before)
            reader.assert_called_once_with({'manifest': {'identity': 'manifest'}, 'product_id': 'geometry'},
                                           expected_kind='geometry_artifact')

    def test_box_and_sanity_errors_precede_owner(self):
        instrument = real_assembly()
        with patch.object(application, 'run_managed_stage') as owner:
            with self.assertRaises(ValueError):
                application.build_geometry(instrument, outer_box_mm={'min': [0]*3, 'max': [1]*3},
                    geometry_validation={'position_mm': 0, 'normal_abs': 0}, context=None)
            with self.assertRaises(ValueError):
                application.build_geometry(instrument, outer_box_mm={'min': [-1000]*3, 'max': [1000]*3},
                    geometry_validation={'position_mm': float('nan'), 'normal_abs': 0}, context=None)
            owner.assert_not_called()

    def test_report_identity_and_physics_fail_closed(self):
        projection = {'members': [{'member_id': 'a'}], 'electrode_groups': [
            {'instance_id': 'one', 'electrode_group_id': 'g', 'member_ids': ['a']}]}
        row = {'scope': 'geometry_only', 'operation': 'build', 'member_count': 1, 'group_count': 1,
               'group_keys': ['one/g'], 'model_path': str(Path.cwd() / 'model.mph'), 'geometry_domains': 1,
               'physics_count': 0, 'mesh_count': 0, 'study_count': 0, 'solver_count': 0,
               'group_faces': [[1, 2]], 'vacuum_domains': [1], 'outer_faces': [3]}
        subject._check_report(row, 'build', projection, Path(row['model_path']))
        for key, value in [('member_count', 2), ('group_keys', ['wrong/g']), ('mesh_count', 1),
                           ('group_faces', [[]]), ('outer_faces', [])]:
            bad = copy.deepcopy(row)
            bad[key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                subject._check_report(bad, 'build', projection, Path(row['model_path']))

    def test_native_launcher_failure_preserves_primary_error(self):
        with TemporaryDirectory() as folder:
            scratch = Path(folder) / 'private'
            scratch.mkdir()
            root = Path(folder) / 'run'
            root.mkdir()
            for name in ('inputs', 'results', 'logs'):
                (root / name).mkdir()
            launcher = root / 'native' / 'launcher' / 'run.ps1'
            launcher.parent.mkdir(parents=True)
            launcher.write_text('fixture', encoding='utf-8')
            comsol = root / 'comsol.exe'
            comsol.write_bytes(b'fixture')
            context = SimpleNamespace(workspace=root, python_executable=root / 'python.exe',
                host_state_path=root / 'host.sqlite', policy_path=root / 'policy.json',
                tools={'comsol_launcher': comsol, 'matlab_root': root}, powershell_executable=root / 'pwsh.exe')
            writer_states = []
            session = SimpleNamespace(expected_operation_ids=('build_geometry', 'reopen_geometry'),
                input_dir=root / 'inputs', result_dir=root / 'results', log_dir=root / 'logs', run_dir=root,
                context=context, run_id='fixture', declare_file=lambda path, role: path, add_input=lambda *args: None,
                native_work_directory=lambda: scratch, mark_native_work_writer_uncertain=writer_states.append)
            calls = []
            def fail(operation, **kwargs):
                calls.append(operation)
                raise RuntimeError('actual launcher refusal')
            session.run_process = fail
            projection = {'members': [], 'electrode_groups': [], 'outer_box_mm': {'min': [0, 0, 0], 'max': [1, 1, 1]}}
            with patch.object(subject, 'freeze_native_sources', return_value=(launcher, [])), \
                 patch('msplatform.adapters.comsol.native_execution.declare_launcher_diagnostics') as preserve, \
                 self.assertRaisesRegex(RuntimeError, 'actual launcher refusal'):
                subject.execute_geometry(session, projection=projection,
                    validation={'position_mm': 0, 'normal_abs': 0}, limits={})
            self.assertEqual(calls, ['build_geometry'])
            preserve.assert_called_once()
            self.assertEqual(writer_states, [True])

    def test_cold_selection_change_fails_closed(self):
        original = {'group_keys': ['rf/a'], 'group_faces': [[1, 2]], 'vacuum_domains': [1],
                    'outer_faces': [3], 'geometry_domains': 1}
        subject._check_cold_report(original, copy.deepcopy(original))
        for key, replacement in [('group_keys', ['other/a']), ('group_faces', [[1, 4]]),
                                 ('vacuum_domains', [2]), ('outer_faces', [4]), ('geometry_domains', 2)]:
            changed = copy.deepcopy(original)
            changed[key] = replacement
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, key):
                subject._check_cold_report(original, changed)

    def test_cold_operation_cannot_change_saved_geometry(self):
        import json
        with TemporaryDirectory() as folder:
            scratch = Path(folder) / 'private'
            scratch.mkdir()
            root = Path(folder) / 'run'
            root.mkdir()
            for name in ('inputs', 'results', 'logs'):
                (root / name).mkdir()
            launcher = root / 'native' / 'launcher' / 'run.ps1'
            launcher.parent.mkdir(parents=True)
            launcher.write_text('fixture', encoding='utf-8')
            comsol = root / 'comsol.exe'
            comsol.write_bytes(b'fixture')
            context = SimpleNamespace(workspace=root, python_executable=root / 'python.exe',
                host_state_path=root / 'host.sqlite', policy_path=root / 'policy.json',
                tools={'comsol_launcher': comsol, 'matlab_root': root}, powershell_executable=root / 'pwsh.exe')
            writer_states = []
            session = SimpleNamespace(expected_operation_ids=('build_geometry', 'reopen_geometry'),
                input_dir=root / 'inputs', result_dir=root / 'results', log_dir=root / 'logs', run_dir=root,
                context=context, run_id='fixture', declare_file=lambda path, role: path, add_input=lambda *args: None,
                native_work_directory=lambda: scratch, mark_native_work_writer_uncertain=writer_states.append)
            model = root / 'geometry-only.mph'
            descriptor = root / 'results' / 'geometry-descriptor.json'
            def simulate(operation, **kwargs):
                model.write_bytes(b'built' if operation == 'build_geometry' else b'modified')
                descriptor.write_bytes(b'descriptor')
                (root / 'logs' / (operation + '.bootstrap.log')).write_text('STATUS=PASS', encoding='utf-8')
                report = {'scope': 'geometry_only', 'operation': 'build', 'member_count': 1, 'group_count': 1,
                    'group_keys': ['one/g'], 'model_path': str(model), 'geometry_domains': 1,
                    'physics_count': 0, 'mesh_count': 0, 'study_count': 0, 'solver_count': 0,
                    'group_faces': [[1]], 'vacuum_domains': [1], 'outer_faces': [2]}
                (root / 'results' / (operation + '.json')).write_text(json.dumps(report), encoding='utf-8')
            session.run_process = simulate
            projection = {'members': [{'member_id': 'm'}], 'electrode_groups': [
                {'instance_id': 'one', 'electrode_group_id': 'g', 'member_ids': ['m']}],
                'outer_box_mm': {'min': [0, 0, 0], 'max': [1, 1, 1]}}
            with patch.object(subject, 'freeze_native_sources', return_value=(launcher, [])), \
                 patch('msplatform.adapters.comsol.native_execution.observe_private_comsol_writer', return_value=nullcontext()), \
                 patch.object(subject, 'require_launcher_completion'), \
                 self.assertRaisesRegex(AssertionError, 'byte count changed'):
                subject.execute_geometry(session, projection=projection,
                    validation={'position_mm': 0, 'normal_abs': 0}, limits={})

    def test_successful_inert_stage_binds_product_data(self):
        import json
        with TemporaryDirectory() as folder:
            scratch = Path(folder) / 'private'
            scratch.mkdir()
            root = Path(folder) / 'run'
            root.mkdir()
            for name in ('inputs', 'results', 'logs'):
                (root / name).mkdir()
            launcher = root / 'native' / 'launcher' / 'run.ps1'
            launcher.parent.mkdir(parents=True)
            launcher.write_text('fixture', encoding='utf-8')
            comsol = root / 'comsol.exe'
            comsol.write_bytes(b'fixture')
            context = SimpleNamespace(workspace=root, python_executable=root / 'python.exe',
                host_state_path=root / 'host.sqlite', policy_path=root / 'policy.json',
                tools={'comsol_launcher': comsol, 'matlab_root': root}, powershell_executable=root / 'pwsh.exe')
            inputs, declared = {}, {}
            def declare(path, role):
                declared[path] = role
                return path
            writer_states = []
            session = SimpleNamespace(expected_operation_ids=('build_geometry', 'reopen_geometry'),
                input_dir=root / 'inputs', result_dir=root / 'results', log_dir=root / 'logs', run_dir=root,
                context=context, run_id='fixture', declare_file=declare,
                add_input=lambda name, record: inputs.update({name: record}),
                native_work_directory=lambda: scratch, mark_native_work_writer_uncertain=writer_states.append)
            model = root / 'geometry-only.mph'
            descriptor = root / 'results' / 'geometry-descriptor.json'
            def simulate(operation, **kwargs):
                self.assertTrue(kwargs['run_in_native_work'])
                self.assertFalse(writer_states and writer_states[-1], 'hold uncertainty only after outer process admission')
                args = kwargs['arguments']
                self.assertEqual(Path(args[args.index('-WorkingDirectory') + 1]), root)
                runtime = Path(args[args.index('-RunDir') + 1])
                self.assertEqual(runtime, scratch / operation)
                for name in ('comsol_tmp', 'comsol_recovery', 'comsol_configuration'):
                    private = runtime / name
                    private.mkdir()
                    (private / 'sentinel').write_bytes(b'vendor scratch')
                bootstrap = Path(args[args.index('-ReportPath') + 1])
                Path(str(bootstrap) + '.launcher.attempt1.stdout.log').write_bytes(b'diagnostic')
                completion = Path(args[args.index('-CompletionPath') + 1])
                completion.write_text(json.dumps(dict(schema_version=1, role='comsol_launcher_completion',
                    run_id=session.run_id, operations=[dict(operation_id=operation, observation=dict(
                        exit_confirmed=True, returncode=0, process_id=7, process_started_at_utc_ticks=1))],
                    host_release=dict(inherited=True, token='inert', error=None, result=None))), encoding='utf-8')
                if operation == 'build_geometry':
                    model.write_bytes(b'inert geometry bytes')
                    descriptor.write_bytes(b'inert descriptor')
                (root / 'logs' / (operation + '.bootstrap.log')).write_text('STATUS=PASS', encoding='utf-8')
                report = {'scope': 'geometry_only', 'operation': 'build' if operation == 'build_geometry' else 'reopen',
                    'member_count': 1, 'group_count': 1, 'group_keys': ['one/g'], 'model_path': str(model),
                    'geometry_domains': 1, 'physics_count': 0, 'mesh_count': 0, 'study_count': 0, 'solver_count': 0,
                    'group_faces': [[1]], 'vacuum_domains': [1], 'outer_faces': [2]}
                (root / 'results' / (operation + '.json')).write_text(json.dumps(report), encoding='utf-8')
            session.run_process = simulate
            projection = {'assembly_frame_id': 'world', 'members': [{'member_id': 'm'}], 'electrode_groups': [
                {'instance_id': 'one', 'electrode_group_id': 'g', 'member_ids': ['m']}],
                'outer_box_mm': {'min': [0, 0, 0], 'max': [1, 1, 1]}}
            with patch.object(subject, 'freeze_native_sources', return_value=(launcher, [])):
                result = subject.execute_geometry(session, projection=projection,
                    validation={'position_mm': 0, 'normal_abs': 0}, limits={})
            product = result['manifest_extra_fields']['products']['geometry']
            self.assertEqual(product['kind'], 'geometry_artifact')
            self.assertEqual(product['status'], 'complete')
            self.assertEqual(product['data']['projection'], inputs['projection'])
            self.assertEqual(product['data']['geometry_validation'], inputs['geometry_validation'])
            self.assertEqual(set(product['data']), {'projection', 'geometry_validation', 'model', 'descriptor',
                                                    'build_geometry', 'reopen_geometry'})
            self.assertEqual(len(result['required_output_paths']), 4)
            self.assertEqual(writer_states, [True, False, True, False])
            self.assertEqual(len(list(scratch.rglob('sentinel'))), 6)
            self.assertFalse(list(root.rglob('sentinel')))
            self.assertFalse(any(path.is_relative_to(scratch) for path in declared))
            for operation in ('build_geometry', 'reopen_geometry'):
                diagnostic = root / 'logs' / (operation + '.bootstrap.log.launcher.attempt1.stdout.log')
                self.assertEqual(declared[diagnostic], 'required_evidence')
