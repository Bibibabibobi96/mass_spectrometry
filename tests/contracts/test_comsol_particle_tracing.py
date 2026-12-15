"""COMSOL co-resident basis and native observation boundary tests."""
import csv
import copy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from msplatform.adapters.comsol.assembly_particle_tracing import _basis_mesh_limit, _comsol_version_label, _freeze_particle_epoch, _native_exact_count, _rows, _validate_failed_basis_evidence, _bind_detector_geometry, _declare_particle_outputs, prepare_assembly_pulse
from msplatform.adapters.comsol.assembly_field_export import validate_grid
from msplatform.results.comsol_field_source import validate_field_solution_source
from msplatform.adapters.comsol.assembly_field_solution import validate_solution_readback
from msplatform.adapters.comsol.particle_data import read_observations
from msplatform.physics import CONSTANTS
from tests.contracts.test_support.species import fixture_ion_species, fixture_ion_species_from_amu
from msplatform.results.particle_data import write_particle_data, read_particle_data, summarize_particle_data

COLUMNS = ('particle_id','native_particle_index','instrument_time_us','x_mm','y_mm','z_mm',
           'vx_m_per_s','vy_m_per_s','vz_m_per_s','state_present','solver_raw_status','solver_stop_time_us')


class ComsolParticleTracingTests(unittest.TestCase):
    def test_public_and_worker_admission_share_selected_comsol_files(self):
        import sys
        from importlib.resources import files
        from msplatform.adapters.comsol.assembly_particle_tracing import _require_tools
        from msplatform.applications.native_tracing import preflight_native
        from msplatform.inputs.tracing_author import read_trace_author

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            example = files("msplatform.examples").joinpath("oa_split_tof_comsol_small_v1.json")
            author = root / example.name
            author.write_bytes(example.read_bytes())
            inputs = read_trace_author(author).to_dict()
            tools = {name: root / path for name, path in {
                "comsol": "comsol.exe", "comsol_launcher": "launch.ps1", "matlab_root": "MATLAB",
                "simion": "simion.exe", "solidworks": "SLDWORKS.exe",
            }.items()}
            paths = (tools["comsol"], tools["comsol_launcher"], tools["matlab_root"] / "bin" / "matlab.exe")
            for path in paths[:2]:
                path.write_bytes(b"inert file")
            context = SimpleNamespace(tools=tools, python_executable=Path(sys.executable),
                                      powershell_executable=Path(sys.executable), workspace=root)
            is_file = Path.is_file

            def selected_only(path):
                if path in (tools["simion"], tools["solidworks"]):
                    raise AssertionError("COMSOL probed an unselected vendor")
                return is_file(path)

            with patch.object(Path, "is_file", selected_only):
                for root_exists in (False, True):
                    with self.subTest(root_exists=root_exists):
                        if root_exists:
                            tools["matlab_root"].mkdir()
                        with self.assertRaisesRegex(ValueError, "execution tool required: matlab$"):
                            _require_tools(context)
                        self.assertFalse(preflight_native(inputs, context=context)["host_available"])
                paths[-1].parent.mkdir()
                paths[-1].write_bytes(b"inert MATLAB file")
                _require_tools(context)
                ready = preflight_native(inputs, context=context)
                self.assertTrue(ready["host_available"])
                self.assertFalse(ready["native_verified"])
                tools["comsol"].unlink()
                _require_tools(context)  # This operation uses the explicit launcher, not direct binary identity.
                self.assertFalse(preflight_native(inputs, context=context)["host_available"])

    def test_actual_comsol_version_label_is_accepted_without_widening(self):
        self.assertEqual(_comsol_version_label('COMSOL Multiphysics 6.4 (Build: 293)'),
                         'COMSOL Multiphysics 6.4 (Build: 293)')
        self.assertEqual(_comsol_version_label('6.4'), 'COMSOL 6.4')
        for value in ('6.40', '6.3', 'COMSOL Multiphysics 6.4.1', 'prefix 6.4', True):
            with self.subTest(value=value), self.assertRaises(ValueError):
                _comsol_version_label(value)

    def test_epoch_without_role_is_frozen_in_native_owner(self):
        from msplatform.io.manifest_records import file_record
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); work = root / 'work'; work.mkdir()
            native = root / 'native'; native.mkdir()
            source = work / 'epoch.json'; source.write_bytes(b'{\"instrument_time_us\":0.0}')
            original = file_record(source)
            seen = {}
            session = SimpleNamespace(input_dir=native,
                declare_file=lambda path, role: path,
                add_input=lambda name, record: seen.update({name: record}))
            frozen = _freeze_particle_epoch(session, original)
            self.assertEqual(frozen['retention_role'], 'required_evidence')
            self.assertEqual(frozen['sha256'], original['sha256'])
            self.assertEqual(seen['clock_epoch_source']['retention_role'], 'required_evidence')
            self.assertEqual(seen['clock_epoch'], frozen)
            self.assertTrue(Path(frozen['path']).is_relative_to(native))
            source.unlink()
            self.assertEqual(json.loads(Path(frozen['path']).read_text()), {'instrument_time_us': 0.0})
            source.write_bytes(b'{\"instrument_time_us\":1.0}')
            with self.assertRaises(AssertionError):
                _freeze_particle_epoch(session, original)

    def test_failed_pulse_basis_contains_vendor_scratch_and_keeps_launcher_diagnostics(self):
        # Inert failure: test production routing/receipt logic, not native COMSOL.
        import sys
        from msplatform.adapters.comsol.assembly_particle_tracing import _execute_basis
        from msplatform.execution.context import ExecutionContext
        from msplatform.execution.run_session import RunSession
        from msplatform.io.manifest_records import file_record
        from msplatform.storage.store import ArtifactStore

        for stopped in (True, False):
            with self.subTest(stopped=stopped), tempfile.TemporaryDirectory() as directory:
                workspace = Path(directory).resolve()
                root = workspace / 'run'
                for name in ('inputs', 'logs', 'results'):
                    (root / name).mkdir(parents=True)
                (root / 'run_config.json').write_text('{"inputs":{}}', encoding='utf-8')
                store = ArtifactStore(workspace / 'store')
                context = ExecutionContext(workspace=workspace, python_executable=Path(sys.executable),
                    powershell_executable=Path(sys.executable),
                    tools={'comsol_launcher': workspace/'unused-launcher', 'matlab_root': workspace/'unused-matlab'},
                    host_state_path=workspace/'unused-state', policy_path=workspace/'unused-policy')
                session = RunSession(context=context, artifact_root=store.root, run_id='basis-failure',
                    project='fixture', mode='software', package={'run_dir': str(root), 'artifact_run_dir': str(root)},
                    capacity_session={'status': 'active'}, execution_request=root/'request.json', result_path=root/'result.json')
                session._store_managed = True
                session._native_work_store = store
                session._store_account = lambda path: None
                source = workspace / 'source'; source.mkdir()
                for name in ('manifest', 'descriptor', 'reopen_geometry', 'geometry_validation'):
                    (source / (name + '.json')).write_text('{}', encoding='utf-8')
                model = source / 'unsolved.mph'; model.write_bytes(b'inert-input')
                artifact = SimpleNamespace(reference={'manifest': file_record(source/'manifest.json', 'required_evidence')},
                    manifest_location=source/'manifest.json', data_records={'model': file_record(model, 'solver_native_binary')},
                    data_locations={'model': model}, data_path=lambda name: source/(name+'.json'))
                bootstrap = root/'logs/solve_pulse_basis.bootstrap.log'
                diagnostic = Path(str(bootstrap) + '.launcher.attempt1.stderr.log')
                crash_log = root/'logs/hs_err_pid17.log'
                mesh = root/'results/mesh_facts.json'

                def fail(operation, *, arguments, run_in_native_work=False, **options):
                    self.assertEqual(operation, 'solve_pulse_basis')
                    self.assertTrue(run_in_native_work)
                    self.assertEqual(Path(arguments[arguments.index('-WorkingDirectory') + 1]), root)
                    runtime = Path(arguments[arguments.index('-RunDir') + 1])
                    scratch = session.native_work_directory()
                    self.assertEqual(runtime.parent, scratch)
                    self.assertFalse(scratch.is_relative_to(root))
                    eclipse = runtime/'comsol_configuration/org.eclipse.core.runtime/.contributions.1'
                    eclipse.parent.mkdir(parents=True)
                    eclipse.write_bytes(b'private vendor configuration')
                    bootstrap.write_text('STATUS=FAIL', encoding='utf-8')
                    diagnostic.write_text('inert launcher failure', encoding='utf-8')
                    crash_log.write_text('inert JVM evidence', encoding='utf-8')
                    mesh.write_text('{"mesh_element_count":469788}', encoding='utf-8')
                    if stopped:
                        completion = Path(arguments[arguments.index('-CompletionPath') + 1])
                        completion.write_text(json.dumps(dict(schema_version=1, role='comsol_launcher_completion',
                            run_id=session.run_id, operations=[dict(operation_id='inert-attempt',
                                observation=dict(exit_confirmed=True, returncode=1, process_id=17,
                                                 process_started_at_utc_ticks=45))],
                            host_release=dict(inherited=False, token='owner',
                                result=dict(status='released', token='owner'), error=None))), encoding='utf-8')
                    raise RuntimeError('inert basis failure')

                with patch.object(session, 'run_process', side_effect=fail) as process, \
                     self.assertRaisesRegex(RuntimeError, 'inert basis failure') as raised:
                    _execute_basis(session, source=artifact, off={}, on={}, projection={},
                                   maximum_mesh_elements=5000000, limits={'wall_clock_seconds': 600})
                process.assert_called_once()
                self.assertIn(mesh, raised.exception.failure_output_paths)
                for path in (mesh, bootstrap, diagnostic, crash_log):
                    self.assertEqual(session.classify_file(path), 'required_evidence')
                scratch = session.native_work_directory()
                vendor = list(scratch.rglob('.contributions.1'))
                self.assertEqual(len(vendor), 1)
                self.assertNotIn(str(vendor[0]), session.file_roles)
                self.assertFalse((root/'comsol_runtime').exists())
                self.assertEqual(session.writers_stopped, stopped)
                if stopped:
                    session.discard_native_work()
                    self.assertFalse(scratch.exists())
                else:
                    self.assertIn('Private COMSOL writer unconfirmed', raised.exception.__notes__[0])
                    with self.assertRaisesRegex(ValueError, 'unconfirmed'):
                        session.discard_native_work()
                    self.assertTrue(vendor[0].is_file())

    def test_failed_basis_recovery_requires_declared_stopped_source(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve(); (root / 'results').mkdir()
            model = root / 'assembly-pulse-basis.mph'; model.write_bytes(b'model')
            report = root / 'results' / 'solve_pulse_basis.json'; report.write_text('{}')
            manifest = {'status': 'failed', 'run_id': 'run'}
            summary = {'status': 'failed', 'run_id': 'run', 'writers_stopped': True}
            host = {'host_release': {'inherited': False, 'result': {'status': 'released', 'token': 't'}, 'token': 't', 'error': None}}
            completion = {'status': 'failed', 'run_id': 'run', 'file_roles': {str(model): 'solver_native_binary', str(report): 'required_evidence'},
                'writer_completion': {'operations': [{'operation_id': 'solve_pulse_basis', 'observation': {'exit_confirmed': True, 'returncode': 0}, 'resource_release_id': 'r'}],
                                      'resource_releases': [{'release_id': 'r', 'completion_receipt': host}]}}
            _validate_failed_basis_evidence(manifest, summary, completion, root, model, report)
            for change in ('wrong_root', 'missing_role', 'bad_exit', 'missing_report'):
                bad = copy.deepcopy(completion); selected = report
                if change == 'wrong_root': selected = root / 'other.json'; selected.write_text('{}')
                elif change == 'missing_role': del bad['file_roles'][str(model)]
                elif change == 'bad_exit': bad['writer_completion']['operations'][0]['observation']['returncode'] = 1
                else: report.unlink()
                with self.subTest(change=change), self.assertRaises((ValueError, FileNotFoundError)):
                    _validate_failed_basis_evidence(manifest, summary, bad, root, model, selected)

    @unittest.skipUnless(__import__('os').name == 'nt', 'Windows immutable file handle required')
    def test_recovery_identity_rejects_changed_file(self):
        from msplatform.io.file_identity import guarded_file_identity
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'captured.mph'; path.write_bytes(b'old')
            with guarded_file_identity(path) as guard:
                size, digest = guard.bytes_count, guard.sha256
            path.write_bytes(b'new')
            with self.assertRaises(ValueError), guarded_file_identity(path, expected_bytes=size, expected_sha256=digest):
                pass

    def test_matlab_scientific_notation_count_is_exact(self):
        self.assertEqual(_native_exact_count(6.27792e6), 6277920)
        for value in (True, -1, 1.5, float('inf'), 2**53 + 1):
            with self.subTest(value=value), self.assertRaises(ValueError):
                _native_exact_count(value)

    def test_mesh_guard_is_explicit_in_engineering_policy(self):
        self.assertEqual(_basis_mesh_limit({'runtime': {'maximum_mesh_elements': 5000000}}), 5000000)
        for policy in ({}, {'runtime': {}}, {'runtime': {'maximum_mesh_elements': True}},
                       {'runtime': {'maximum_mesh_elements': 0}},
                       {'runtime': {'maximum_mesh_elements': 1, 'other': 2}}):
            with self.subTest(policy=policy), self.assertRaisesRegex(ValueError, 'maximum mesh'):
                _basis_mesh_limit(policy)

    def test_export_selects_cold_reopened_co_resident_workpoint(self):
        def solution(study, tag, dataset):
            return {'study_tag': study, 'solution_tag': tag, 'dataset_tag': dataset,
                    'dataset_solution': tag, 'solution_empty': False, 'solution_count': 1,
                    'stored_main_solutions': 1, 'solution_dofs': 12}
        off, on = solution('std1', 'sol1', 'off'), solution('std2', 'sol2', 'on')
        report = {'operation': 'reopen', 'compute_calls': 0, 'off_solution': off, 'on_solution': on,
                  'mesh_identity': {'sha256': 'a'}, 'vacuum_domains': [1], 'group_keys': ['oa/grid'],
                  'off_voltages_v': [0], 'on_voltages_v': [100]}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            def write(value):
                (root / 'reopen_pulse_basis.json').write_text(json.dumps(value))
                (root / 'reopen_solution.json').write_text(json.dumps({'co_resident_workpoint': 'on', 'solution': on}))
                (root / 'request.json').write_text(json.dumps({'group_voltages': [
                    {'instance_id': 'oa', 'electrode_group_id': 'grid', 'voltage_v': 100}]}))
            write(report)
            metadata = {'backend': 'comsol', 'scope': 'co_resident_stationary_workpoint',
                        'field_status': 'solved', 'native_reopen_verified': True,
                        'co_resident_workpoint': 'on', 'solution': on}
            source = SimpleNamespace(product_schema_version=1, metadata=metadata, data_path=lambda name: root / (name + '.json'))
            self.assertEqual(validate_field_solution_source(source, readback_validator=validate_solution_readback), on)
            grid = {'frame_id': 'world', 'origin_mm': [0, 0, 0], 'pitch_mm': [1, 1, 1],
                    'dimensions': [3, 3, 3], 'block_points': 10,
                    'study_tag': 'std2', 'solution_tag': 'sol2', 'dataset_tag': 'on'}
            projection = {'assembly_frame_id': 'world', 'outer_box_mm': {'min': [0, 0, 0], 'max': [2, 2, 2]}}
            self.assertEqual(validate_grid(grid, projection, on)['point_count'], 27)
            for mutation in ('same_solution', 'wrong_selection', 'wrong_dataset', 'no_mesh', 'wrong_voltage'):
                changed = copy.deepcopy(report)
                if mutation == 'same_solution':
                    changed['on_solution'] = copy.deepcopy(changed['off_solution'])
                elif mutation == 'wrong_selection':
                    changed['on_solution']['study_tag'] = 'unrelated'
                elif mutation == 'wrong_dataset':
                    changed['on_solution']['dataset_solution'] = 'wrong'
                elif mutation == 'no_mesh':
                    changed['mesh_identity'] = None
                else:
                    changed['on_voltages_v'] = [101]
                write(changed)
                with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                    validate_field_solution_source(source, readback_validator=validate_solution_readback)
            duplicate = '{"compute_calls": 1, ' + json.dumps(report)[1:]
            path = root / 'reopen_pulse_basis.json'
            path.write_text(duplicate, encoding='utf-8')
            before = path.read_bytes()
            with self.assertRaisesRegex(ValueError, 'duplicate JSON key'):
                validate_field_solution_source(source, readback_validator=validate_solution_readback)
            self.assertEqual(path.read_bytes(), before)

    def test_prepare_preserves_background_and_rejects_mismatched_bases(self):
        projection = {'outer_box_mm': {}, 'assembly_frame_id': 'world', 'members': [], 'electrode_groups': [
            {'instance_id': 'oa', 'electrode_group_id': 'pulse'},
            {'instance_id': 'tof', 'electrode_group_id': 'mirror'}]}
        off_request = {'group_voltages': [{'instance_id': 'oa', 'electrode_group_id': 'pulse', 'voltage_v': 0},
                                         {'instance_id': 'tof', 'electrode_group_id': 'mirror', 'voltage_v': 200}],
                       'relative_permittivity': 1, 'exterior': {}, 'mesh': {}, 'study': {}}
        on_request = copy.deepcopy(off_request)
        on_request['group_voltages'][0]['voltage_v'] = 100
        off = {'model': {'sha256': 'a' * 64, 'bytes': 100}, 'projection': projection, 'descriptor': {'members': []},
               'request': off_request, 'solution_tag': 'sol_off', 'reference': {}}
        on = {**copy.deepcopy(off), 'request': on_request, 'solution_tag': 'sol_on'}
        row = {'particle_id': 1, 'state_event': 'source_birth', 'parent_particle_id': None,
               'clock_epoch_id': 'epoch', 'frame_id': 'world', 'instrument_time_us': 0.0,
               'mass_amu': 100.0, 'charge_state': 1, 'species_id': 'ion'}
        source = {'rows': [row], 'clock': {'clock_epoch_id': 'epoch', 'authority_sha256': 'A' * 64},
                  'constants_version': CONSTANTS['version'], 'species': fixture_ion_species_from_amu([row])}
        kwargs = dict(detector_face=None, pulse_groups=[{'instance_id': 'oa', 'electrode_group_id': 'pulse'}],
                      drive={'on_us': 1.0, 'off_us': 2.0}, source=source,
                      numerics={'maximum_step_us': .01, 'relative_tolerance': 1e-6, 'absolute_tolerance': 1e-7},
                      observation_times_us=[0.0, 1.0, 2.0, 3.0])
        with patch('msplatform.adapters.comsol.assembly_particle_tracing.validate_component_particle_state_rows', return_value=SimpleNamespace(rows=[row])):
            with patch('msplatform.adapters.comsol.assembly_particle_tracing._workpoint', side_effect=[off, on]):
                plan = prepare_assembly_pulse(projection, None, None, **kwargs)
            self.assertEqual(plan['background']['request']['group_voltages'][1]['voltage_v'], 200)
            self.assertEqual(plan['native']['background_solution_tag'], 'sol_off')
            self.assertEqual(plan['field_study'], 'transient')
            rows = plan['native_electrode_voltages']
            self.assertEqual([row['electrode_group_id'] for row in rows], ['pulse', 'mirror'])
            self.assertEqual(rows[1]['waveform'], {'kind': 'constant', 'voltage_v': 200.0})
            self.assertEqual(rows[0]['waveform'], {'kind': 'pulse', 'off_v': 0.0, 'on_v': 100.0,
                             'start_us': 1.0, 'width_us': 1.0, 'rise_us': 0, 'fall_us': 0})
            nonzero_off = copy.deepcopy(off)
            nonzero_off['request']['group_voltages'][0]['voltage_v'] = 500
            with patch('msplatform.adapters.comsol.assembly_particle_tracing._workpoint', side_effect=[nonzero_off, on]), \
                 self.assertRaisesRegex(ValueError, 'requires zero OFF voltage'):
                prepare_assembly_pulse(projection, None, None, **kwargs)
            missing_species = {key: value for key, value in source.items() if key != 'species'}
            with patch('msplatform.adapters.comsol.assembly_particle_tracing._workpoint', side_effect=[off, on]), \
                 self.assertRaisesRegex(ValueError, 'explicit species'):
                prepare_assembly_pulse(projection, None, None, **{**kwargs, 'source': missing_species})
            wrong_species = copy.deepcopy(source)
            wrong_species['species'][0]['mass_kg'] *= 2
            with patch('msplatform.adapters.comsol.assembly_particle_tracing._workpoint', side_effect=[off, on]), \
                 self.assertRaisesRegex(ValueError, 'disagree with declared species'):
                prepare_assembly_pulse(projection, None, None, **{**kwargs, 'source': wrong_species})
            changed = copy.deepcopy(on)
            changed['request']['group_voltages'][1]['voltage_v'] = 0
            with patch('msplatform.adapters.comsol.assembly_particle_tracing._workpoint', side_effect=[off, changed]), self.assertRaises(ValueError):
                prepare_assembly_pulse(projection, None, None, **kwargs)
            changed = copy.deepcopy(on)
            changed['model']['sha256'] = 'b' * 64
            with patch('msplatform.adapters.comsol.assembly_particle_tracing._workpoint', side_effect=[off, changed]), self.assertRaisesRegex(ValueError, 'independent MPH'):
                prepare_assembly_pulse(projection, None, None, **kwargs)

    def test_direct_plan_requires_exact_unsolved_v9_projection_and_group_order(self):
        from contextlib import contextmanager, nullcontext
        from importlib.resources import files as package_files
        from msplatform.adapters.comsol.assembly_particle_tracing import _prepare_direct_particle_plan
        from msplatform.applications.comsol_tracing import compile_trace_requirements, trace_prepared_assembly_pulse
        from msplatform.assembly.detector_surface import resolve_detector_surface
        from msplatform.io.manifest_records import file_record
        from tests.contracts.test_comsol_workflow import ComsolWorkflowTests

        ComsolWorkflowTests.setUpClass()
        fixture = ComsolWorkflowTests()
        recipe = fixture.recipe()
        recipe['drive']['groups']['oa']['repeller'].update(off_voltage_v=500, on_voltage_v=750)
        recipe['drive']['groups']['tof']['reflectron_backplate']['voltage_v'] = 200
        expected = compile_trace_requirements(recipe, fixture.instrument, fixture.particles)
        projection = expected['projection']
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            files = dict(projection=projection, request=expected['requests']['off'],
                         descriptor={'members': [dict(member, feature_tag=f'member{index}')
                                                  for index, member in enumerate(projection['members'], 1)]},
                         geometry_validation=expected['geometry']['geometry_validation'])
            for name, value in files.items():
                (root / name).write_text(json.dumps(value), encoding='utf-8')
            artifact = SimpleNamespace(reference=dict(manifest={}, product_id='model'),
                manifest_location=root / 'run_manifest.json', data_path=lambda name: root / name,
                metadata=dict(backend='comsol', scope='assembly_electrostatic_unsolved', field_status='not_solved',
                              native_reopen_verified=True, compute_calls_requested=0))
            controls = {key: expected[key] for key in ('drive', 'source', 'numerics', 'pulse_groups', 'observation_times_us')}
            detector_face = resolve_detector_surface(fixture.instrument, projection['members'])
            controls.update(detector_face=detector_face, projection=projection, off_request=expected['requests']['off'],
                            on_request=expected['requests']['on'], maximum_mesh_elements=1000,
                            native_electrode_voltages=expected['native_electrode_voltages'])
            held = []

            @contextmanager
            def hold(_context, _store, *, sources, records):
                self.assertEqual(sources, (({}, 'prepared_model'),))
                self.assertEqual(records[0]['sha256'], epoch['sha256'])
                held.append(artifact)
                try:
                    yield None, (artifact,), lambda _budget: nullcontext()
                finally:
                    held.pop()

            def submit(_context, **kwargs):
                self.assertEqual(held, [artifact])
                self.assertIs(kwargs['action'].keywords['background'], artifact)
                self.assertEqual(kwargs['expected_operation_ids'], ('trace_assembly_particles',))
                return {'manifest': kwargs['payload']['plan']}

            epoch = file_record(Path(str(package_files('msplatform').joinpath('examples/instrument_epoch_v1.json'))))
            stage = {'limits': {'transient_run_directory_bytes': 10}, 'artifact_retention': {}}
            with (patch('msplatform.applications.comsol_tracing.require_supported_artifact') as guard,
                  patch('msplatform.adapters.comsol.assembly_particle_tracing._native_store_scope', hold),
                  patch('msplatform.adapters.comsol.assembly_particle_tracing.direct_assembly_mesh_policy',
                        return_value=(1000, {})),
                  patch('msplatform.adapters.comsol.assembly_particle_tracing._require_tools'),
                  patch('msplatform.execution.stage_policy.read_stage_policy', return_value=(stage, {})),
                  patch('msplatform.execution.owner.run_managed_stage', side_effect=submit),
                  patch('msplatform.results.artifacts.open_artifact', side_effect=lambda ref, **_: ref['manifest'])):
                plan = trace_prepared_assembly_pulse({}, context=None, epoch_record=epoch,
                    position_atol_m=1e-12, velocity_atol_m_s=1e-5,
                    **{k: v for k, v in controls.items() if k != 'maximum_mesh_elements'})
                guard.assert_called_once_with(artifact)
                self.assertEqual(plan['schema_version'], 2)
                self.assertEqual(plan['detector_active_face'], dict(detector_face,
                    geometry_validation=files['geometry_validation'],
                    qualification='authored_surface_native_boundary_unverified'))
                self.assertEqual(set(plan['native']), {'vacuum_selection', 'members'})
                self.assertEqual(plan['native_electrode_voltages'], expected['native_electrode_voltages'])
                self.assertEqual(plan['prepared']['request'], expected['requests']['off'])
                waveforms = {(row['instance_id'], row['electrode_group_id']): row['waveform']
                             for row in plan['native_electrode_voltages']}
                self.assertEqual((waveforms['oa', 'repeller']['off_v'], waveforms['oa', 'repeller']['on_v']),
                                 (500, 750))
                self.assertEqual(waveforms['tof', 'reflectron_backplate'], {'kind': 'constant', 'voltage_v': 200})
                self.assertIn({'kind': 'constant', 'voltage_v': 0}, waveforms.values())
                self.assertEqual(plan['maximum_mesh_elements'], 1000)
                bad = copy.deepcopy(files['request'])
                next(row for row in bad['group_voltages'] if (row['instance_id'], row['electrode_group_id'])
                     == ('oa', 'repeller'))['voltage_v'] = 0
                (root / 'request').write_text(json.dumps(bad), encoding='utf-8')
                with self.assertRaisesRegex(ValueError, 'OFF request'):
                    _prepare_direct_particle_plan(artifact, **controls)
                artifact.metadata.update(field_status='solved')
                with self.assertRaisesRegex(ValueError, 'verified unsolved'):
                    _prepare_direct_particle_plan(artifact, **controls)

    def test_changed_source_refuses_before_particle_plan_or_writer(self):
        import os
        from contextlib import ExitStack
        from msplatform.applications.comsol_tracing import trace_assembly_pulse, trace_prepared_assembly_pulse
        from msplatform.execution.owner import managed_native_store
        from msplatform.io.manifest_records import file_record
        from msplatform.storage import ArtifactStore

        if os.name != 'nt':
            self.skipTest('the native source guard requires Windows write exclusion')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / 'artifacts' / 'producer' / 'run_manifest.json'
            manifest.parent.mkdir(parents=True)
            manifest.write_bytes(b'{}')
            old = file_record(manifest)
            manifest.write_bytes(b'[]')
            epoch = root / 'epoch.json'
            epoch.write_bytes(b'{"instrument_time_us":0}')
            options = dict(detector_face=None, projection={}, pulse_groups=[], drive={}, source={}, numerics={},
                           observation_times_us=[], epoch_record=file_record(epoch), position_atol_m=1e-12,
                           velocity_atol_m_s=1e-5, context=SimpleNamespace(workspace=root))
            store = ArtifactStore(root / 'store')
            with (ExitStack() as scope, managed_native_store(store, task_key='inert-trace',
                        lifetime=scope, account=lambda _: None),
                  patch('msplatform.applications.comsol_tracing.require_supported_artifact') as check,
                  patch('msplatform.execution.owner.run_managed_stage') as submit,
                  patch('msplatform.execution.owner.standalone_native_store') as writer):
                for operation, arguments in (
                    (trace_prepared_assembly_pulse, dict(prepared_model={'manifest': old, 'product_id': 'model'},
                        off_request={}, on_request={}, native_electrode_voltages=[])),
                    (trace_assembly_pulse, dict(background={'manifest': old, 'product_id': 'background'},
                                               on={'manifest': old, 'product_id': 'on'})),
                ):
                    with self.subTest(operation=operation.__name__), self.assertRaisesRegex(ValueError, 'SHA-256'):
                        operation(artifact_store=store, **options, **arguments)
                with self.assertRaisesRegex(ValueError, 'parent Store'):
                    trace_prepared_assembly_pulse({'manifest': old, 'product_id': 'model'},
                        off_request={}, on_request={}, native_electrode_voltages=[],
                        artifact_store=ArtifactStore(root / 'other'), **options)
                check.assert_not_called()
                writer.assert_not_called()
                submit.assert_not_called()

    def test_direct_publication_requires_actual_edge_and_mesh_evidence(self):
        from msplatform.adapters.comsol.assembly_particle_tracing import _require_direct_field_facts

        plan = dict(field_study='transient', maximum_mesh_elements=10, drive=dict(on_us=2., off_us=3.))
        stationary = dict(plan, field_study='stationary', drive={})
        proof = {'stationary_field': {'mesh_elements': 5, 'solution_tag': 'sol_assembly_field'}}
        _require_direct_field_facts(proof, stationary)
        for bad in ({}, dict(proof, transient_field={}),
                    {'stationary_field': dict(proof['stationary_field'], solution_tag='legacy')},
                    {'stationary_field': dict(proof['stationary_field'], mesh_elements=11)}):
            with self.assertRaisesRegex(ValueError, 'native stationary field evidence'):
                _require_direct_field_facts(bad, stationary)
        on, off = 2e-6, 3e-6
        proved = dict(mesh_elements=10, edge_ordinals=[[3, 4], [8, 9]],
                      edge_states=[[0, 1], [1, 0]], edge_times_s=[[on, on], [off, off]],
                      cpt_edge_times_s=[on, off])
        _require_direct_field_facts(dict(transient_field=proved), plan)
        with self.assertRaisesRegex(ValueError, 'lacks native transient field'):
            _require_direct_field_facts({}, plan)
        for note, changes in (('mesh exceeds', dict(mesh_elements=11)),
                              ('incomplete native pulse edge', dict(edge_states=[[0, 1], [1, 1]])),
                              ('incomplete native pulse edge', dict(edge_ordinals=[[3, 5], [8, 9]])),
                              ('pulse edge times differ', dict(cpt_edge_times_s=[on, off+1e-9]))):
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, note):
                _require_direct_field_facts(dict(transient_field=dict(proved, **changes)), plan)

    def test_authored_detector_frozen_from_validated_assembly(self):
        from msplatform.applications.native_tracing import _assembly
        from msplatform.applications.comsol_tracing import project_assembly_geometry
        from msplatform.assembly.detector_surface import resolve_detector_surface
        from msplatform.inputs.tracing_author import read_trace_author
        path = Path(__file__).resolve().parents[2] / 'src/msplatform/examples/oa_split_tof_native_small_v1.json'
        instrument = _assembly(read_trace_author(path).to_dict())
        snapshot = {'composition_plan': instrument.composition_plan,
                    'components_resolved': instrument.components_resolved,
                    'components_source': instrument.components_source}
        box = {'min': [-400, -400, -100], 'max': [400, 400, 920]}
        projection = project_assembly_geometry(snapshot, outer_box_mm=box)
        validation = {'position_mm': 1e-6, 'normal_abs': 1e-6}
        authored = resolve_detector_surface(instrument, projection['members'])
        face = _bind_detector_geometry(authored, projection, validation)
        self.assertEqual(face['surface_id'], 'detector_active_face')
        self.assertEqual(face['center_mm'], [69.01362184380704, 0, 0])
        self.assertEqual(face['normal'], [0, 0, 1])
        self.assertEqual(face['radius_mm'], 40)
        self.assertEqual(face['qualification'], 'authored_surface_native_boundary_unverified')
        changed = copy.deepcopy(projection)
        member = next(m for m in changed['members'] if m['instance_id'] == 'tof' and m['member_id'] == 'detector')
        member['transform']['translation_mm'][0] += 1
        with self.assertRaisesRegex(ValueError, 'transform'):
            resolve_detector_surface(instrument, changed['members'])
        with self.assertRaisesRegex(ValueError, 'geometry validation'):
            _bind_detector_geometry(authored, projection, {'position_mm': 1e-5, 'normal_abs': 1e-6})

    def test_basis_voltage_rows_reject_duplicate_or_nonfinite(self):
        row = {'instance_id': 'oa', 'electrode_group_id': 'plate', 'voltage_v': 10.0}
        self.assertEqual(_rows({'group_voltages': [row]}), {('oa', 'plate'): 10.0})
        for rows in ([row, row], [{**row, 'voltage_v': float('nan')}]):
            with self.assertRaises(ValueError):
                _rows({'group_voltages': rows})

    def test_owner_publishes_typed_observations_and_keeps_wires_private_until_stopped(self):
        from msplatform.adapters.comsol.assembly_particle_tracing import _execute_particle_trace
        from msplatform.io.manifest_records import file_record
        from msplatform.execution.context import ExecutionContext
        from msplatform.execution.run_session import RunSession
        from msplatform.storage.store import ArtifactStore
        import pyarrow.parquet as pq
        import re
        import sys

        species_state = {'particle_id': 9, 'species_id': 'ion', 'mass_kg': 1e-25, 'charge_state': 1,
                         'charge_c': CONSTANTS['elementary_charge_c']}
        birth = {**species_state, 'instrument_time_us': 10., 'particle_weight': 1.,
                 **{f'position_{axis}_mm': float(n) for n, axis in enumerate('xyz', 1)},
                 **{f'velocity_{axis}_m_s': float(n) for n, axis in enumerate('xyz', 1)}}
        common = {'source': {'rows': [birth], 'mass_kg': 1e-25, 'clock': {},
                             'species': fixture_ion_species([species_state])},
                  'observation_times_us': [10., 12.], 'native': {'members': []}}
        projection = {'projection': {'assembly_frame_id': 'world'}}
        direct = dict(common, schema_version=2, prepared=projection,
                      maximum_mesh_elements=10, field_study='transient', drive=dict(on_us=10.5, off_us=11.5))
        legacy = dict(common, schema_version=1, background=projection)
        for scenario in ('success', 'success-v2', 'success-stationary', 'invalid-stationary-facts', 'invalid-edge-facts', 'writer-fails', 'unknown-writer', 'wrong-run-receipt',
                         'invalid-facts', 'invalid-birth'):
            if scenario.endswith('stationary') or scenario == 'invalid-stationary-facts':
                plan = dict(direct, drive={}, field_study='stationary')
            else:
                plan = direct if scenario in {'success-v2', 'invalid-edge-facts'} else legacy
            with self.subTest(scenario=scenario), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                store = ArtifactStore(root/'store')
                root = root/'run'
                root.mkdir()
                for name in ('inputs', 'results', 'logs'):
                    (root/name).mkdir()
                context = ExecutionContext(workspace=root, python_executable=Path(sys.executable),
                    powershell_executable=root/'unused-pwsh',
                    tools={'comsol_launcher': root/'unused-launcher', 'matlab_root': root/'unused-matlab'},
                    host_state_path=root/'unused-state', policy_path=root/'unused-policy')
                session = RunSession(context=context, artifact_root=store.root, run_id='software-tracer',
                    project='fixture', mode='software', package={'run_dir': str(root), 'artifact_run_dir': str(root)},
                    capacity_session={'status': 'active'}, execution_request=root/'request.json', result_path=root/'result.json')
                session._store_managed = True
                session._native_work_store = store
                accounted = []
                session._store_account = accounted.append
                wire_paths = []
                (root/'run_config.json').write_text('{"inputs":{}}', encoding='utf-8')
                model = root/'field.mph'
                model.write_bytes(b'INERT')
                epoch = root/'epoch.json'
                epoch.write_text('{"epoch_us":10}', encoding='utf-8')
                background = SimpleNamespace(data_records={'model': file_record(model, 'solver_native_binary')},
                                             data_locations={'model': model})

                def stub(operation_id, **kwargs):
                    self.assertEqual(operation_id, 'trace_assembly_particles')
                    task=(root/'inputs/particle_task.m').read_text(encoding='utf-8')
                    args=re.search(r'trace_assembly_particles\((.*)\)',task)[1]
                    quoted = re.findall(r"'([^']*)'", args)
                    plan_input, results = Path(quoted[0]), Path(quoted[3])
                    self.assertEqual(plan_input,root/'inputs/particle_plan.json')
                    self.assertEqual(json.loads(plan_input.read_text(encoding='utf-8')), plan)
                    self.assertEqual(results,root/'results')
                    self.assertTrue(kwargs['run_in_native_work'])
                    scratch = Path(kwargs['environment']['MSPLATFORM_COMSOL_CPT_NATIVE_WORK'])
                    self.assertEqual(scratch, session.native_work_directory())
                    self.assertFalse(scratch.is_relative_to(root))
                    arguments = kwargs['arguments']
                    self.assertEqual(Path(arguments[arguments.index('-WorkingDirectory') + 1]), root)
                    runtime = Path(arguments[arguments.index('-RunDir') + 1])
                    self.assertEqual(runtime, scratch / 'trace_assembly_particles')
                    (runtime / 'eclipse.tmp').write_bytes(b'private vendor scratch')
                    (root / 'logs/particle.bootstrap.log.launcher.attempt1.stdout.log').write_text('diagnostic', encoding='utf-8')
                    launcher = Path(arguments[arguments.index('-File') + 1])
                    frozen_matlab = launcher.parent.parent / 'matlab'
                    guarded = {Path(record['path']): record for record in kwargs['immutable_input_records']}
                    from msplatform.adapters.comsol.resources import native_resource_path
                    for name in ('verify_assembly_electrostatic_bindings.m', 'read_comsol_mesh_size_controls.m'):
                        resource = frozen_matlab / name
                        if plan['schema_version'] == 2:
                            self.assertEqual(resource.read_bytes(), native_resource_path(name).read_bytes())
                            self.assertEqual(guarded[resource], file_record(resource, 'required_evidence'))
                        else:
                            self.assertFalse(resource.exists())
                    self.assertNotIn(str(scratch), task)
                    self.assertEqual(re.findall(r"fullfile\(cpt_private_work,'([^']+)'\)", args),
                                     ['cpt-birth.csv', 'cpt-wire.csv', 'cpt-release.txt'])
                    release, wire, native_release = [scratch / name for name in
                                                     ('cpt-birth.csv', 'cpt-wire.csv', 'cpt-release.txt')]
                    wire_paths.extend([release, wire, native_release])
                    source_rows = list(csv.reader(release.read_text(encoding='utf-8').splitlines()))
                    self.assertEqual(source_rows, [['1.0', '2.0', '3.0', '1.0', '2.0', '3.0']])
                    self.assertNotIn(release, [Path(record['path']) for record in kwargs['immutable_input_records']])
                    native_release.write_text('\t'.join(source_rows[0])+'\n',encoding='utf-8')
                    with wire.open('w', newline='', encoding='utf-8') as stream:
                        writer=csv.writer(stream)
                        writer.writerow((*COLUMNS, 'wall_contact_code'))
                        writer.writerow([9,1,10,1.1 if scenario=='invalid-birth' else 1,2,3,1,2,3,1,1,'nan',0])
                        writer.writerow([9,1,12,1.2,2,3,1,2,3,1,2,11,2])
                    facts = dict(comsol_version='6.4', study_completed=scenario!='invalid-facts', particle_count=1,
                        stored_times_us=[10.,12.], boundary_policy='metal_and_outer_freeze_ideal_pass',
                        detector_observation_native=False, metal_faces=[], outer_faces=17, ideal_sheet_faces=[],
                        detector_contact_code=0, wall_contact_members=[], outer_contact_code=2)
                    if scenario == 'success-v2':
                        on, off = 10.5e-6, 11.5e-6
                        facts['transient_field'] = dict(mesh_elements=5, edge_ordinals=[[1,2],[5,6]],
                            edge_times_s=[[on,on],[off,off]], edge_states=[[0,1],[1,0]], cpt_edge_times_s=[on,off])
                    if scenario == 'success-stationary':
                        facts['stationary_field'] = dict(mesh_elements=5, solution_tag='sol_assembly_field')
                    (root/'results/assembly_particle_facts.json').write_text(json.dumps(facts), encoding='utf-8')
                    (root/'logs/particle.bootstrap.log').write_text('STATUS=PASS',encoding='utf-8')
                    if scenario != 'unknown-writer':
                        (root/'logs/particle.launcher.json').write_text(json.dumps(dict(
                            schema_version=1, role='comsol_launcher_completion',
                            run_id='other-run' if scenario == 'wrong-run-receipt' else session.run_id,
                            operations=[dict(operation_id='assembly_cpt', observation=dict(exit_confirmed=True,
                                returncode=1 if scenario=='writer-fails' else 0,
                                process_id=17, process_started_at_utc_ticks=45))],
                            host_release=dict(inherited=False, token='owner',
                                result=dict(status='released', token='owner'), error=None))), encoding='utf-8')
                    if scenario in ('writer-fails', 'unknown-writer'):
                        raise RuntimeError('inert writer failed after observation export')

                with patch.object(session,'run_process',side_effect=stub):
                    def run():
                        return _execute_particle_trace(session, background=background, plan=plan,
                            epoch_record=file_record(epoch,'required_evidence'), epoch_us=10.,
                            position_atol_m=1e-12, velocity_atol_m_s=1e-9, limits={})
                    if scenario in {'success', 'success-v2', 'success-stationary'}:
                        result=run()
                        self.assertEqual(result['status'],'success')
                        products=result['manifest_extra_fields']['products']['trajectory']['data']
                        evidence=Path(products['observations']['path'])
                        self.assertEqual(evidence.name,'assembly_native_observations.parquet')
                        self.assertEqual(pq.read_table(evidence)['particle_id'].to_pylist(), [9, 9])
                        self.assertNotIn('release', products)
                        self.assertNotIn('integrity', products)
                        self.assertFalse((root/'results/particle_integrity.json').exists())
                        self.assertTrue(Path(products['particle_data_execution_json']['path']).is_file())
                        initial = pq.read_table(products['particle_data_initial_states_parquet']['path'])
                        self.assertEqual(initial['particle_id'].to_pylist(), [9])
                        self.assertEqual(initial['lineage_status'].to_pylist(), ['primary_birth'])
                        terminal = pq.read_table(products['particle_data_terminal_states_parquet']['path']).to_pylist()[0]
                        self.assertEqual((terminal['particle_id'], terminal['time_s'], terminal['physical_outcome']),
                                         (9, 1e-6, 'surface_hit'))
                        for name in ('component_id', 'electrode_id', 'surface_id', 'native_entity_id'):
                            self.assertIsNone(terminal[name])
                        self.assertEqual(set(p.name for p in (root/'results').glob('*.csv')), set())
                    else:
                        with self.assertRaises((RuntimeError,ValueError)) as failed:
                            run()
                        self.assertIn(root/'results/assembly_particle_facts.json', failed.exception.failure_output_paths)
                        self.assertFalse((root/'results/assembly_native_observations.parquet').exists())
                        if scenario == 'invalid-stationary-facts':
                            self.assertRegex(str(failed.exception), 'native stationary field evidence')
                        if scenario == 'invalid-edge-facts':
                            self.assertRegex(str(failed.exception), 'lacks native transient field evidence')
                        if scenario == 'unknown-writer':
                            self.assertIsInstance(failed.exception, RuntimeError)
                            self.assertTrue(any('Private COMSOL writer unconfirmed' in note
                                                for note in failed.exception.__notes__))
                        if scenario == 'wrong-run-receipt':
                            self.assertRegex(str(failed.exception), 'completion identity differs')
                    self.assertTrue(wire_paths and all(path.is_file() for path in wire_paths))
                    self.assertFalse(list(root.rglob('*.csv')))
                    self.assertFalse(list(root.rglob('eclipse.tmp')))
                    self.assertIn(str(root / 'logs/particle.bootstrap.log.launcher.attempt1.stdout.log'), session.file_roles)
                    self.assertFalse(any(str(path) in session.file_roles for path in wire_paths))
                    if scenario in ('unknown-writer', 'wrong-run-receipt'):
                        self.assertFalse(session.writers_stopped)
                        with self.assertRaisesRegex(ValueError, 'unconfirmed processes'):
                            session.discard_native_work()
                        self.assertTrue(all(path.is_file() for path in wire_paths))
                        self.assertEqual(accounted, [])
                    else:
                        self.assertTrue(session.writers_stopped)
                        session.discard_native_work()
                        self.assertFalse(any(path.exists() for path in wire_paths))
                        self.assertEqual(accounted, [wire_paths[0].parent])

    def test_native_detector_flag_hit_zero_and_missing(self):
        source = [{'particle_id': 9, 'species_id': 'ion', 'time_s': 0.0,
                   'position_m': [0.001, 0.002, 0.003], 'velocity_m_s': [1.0, 2.0, 3.0],
                   'mass_kg': 1e-25, 'charge_state': 1, 'charge_c': 1.602176634e-19,
                   'weight': 1.0, 'parent_particle_id': None, 'lineage_status': 'primary_birth'}]
        detector = {'surface_id': 'detector_active_face', 'instance_id': 'tof', 'member_id': 'detector', 'normal': [0, 0, 1]}
        kwargs = dict(initial_states=source, epoch_us=10, backend_version='COMSOL 6.4',
                      observation_times_us=[10, 12], position_atol_m=1e-12, velocity_atol_m_s=1e-9,
                      boundary_policy='metal_and_outer_freeze_ideal_pass', detector_contract=detector)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'native.csv'
            def write(flag, status=2, *, code=None):
                with path.open('w', newline='', encoding='utf8') as stream:
                    writer = csv.writer(stream)
                    writer.writerow((*COLUMNS, 'detector_flag', *(() if code is None else ('wall_contact_code',))))
                    writer.writerow([9, 1, 10, 1, 2, 3, 1, 2, 3, 1, status, 11, 0] + ([] if code is None else [0]))
                    writer.writerow([9, 1, 12, 1.2, 2, 3, 1, 2, 3, 1, status, 11, flag] + ([] if code is None else [code]))
            write(1)
            baseline = read_observations(path, **kwargs)
            evidence = path.with_suffix('.parquet')
            hit = read_observations(path, **kwargs, evidence_path=evidence, frame_id='world')
            import pyarrow.parquet as pq
            table = pq.read_table(evidence)
            metadata = json.loads(table.schema.metadata[b'msplatform'])
            self.assertEqual(metadata['detector_observation'], 'requested')
            self.assertEqual(metadata['clock_basis'], 'instrument')
            self.assertEqual(table['native_particle_index'].to_pylist(), [1, 1])
            self.assertEqual(table['detector_flag'].to_pylist(), [0., 1.])
            self.assertEqual(hit.data_integrity['detector_observation']['status'], 'complete')
            self.assertEqual(hit.terminal_states[0]['physical_outcome'], 'detected')
            self.assertEqual(hit.events[0]['time_s'], 1e-6)
            self.assertEqual(hit.events[0]['position_m'], [0.0012, 0.002, 0.003])
            current = dict(kwargs, detector_contact_code=2,
                           wall_contact_members=[{'code': 1, 'instance_id': 'tof', 'member_id': 'backplate', 'faces': [17]}])
            for flag, code in ((1, 1), (0, 2), ('nan', 2), (0, 'nan')):
                with self.subTest(flag=flag, code=code):
                    write(flag, code=code)
                    with self.assertRaisesRegex(ValueError, 'detector flag contradicts wall contact code'):
                        read_observations(path, **current)
            root_evidence = path.with_name('current-observations.parquet')
            write(1, code=2)
            observed = read_observations(path, **current, evidence_path=root_evidence, frame_id='world')
            self.assertEqual(observed.events, hit.events)
            self.assertEqual(pq.read_table(root_evidence)['wall_contact_code'].to_pylist(), [0., 2.])
            write(0, code=1)
            wall = read_observations(path, **current)
            self.assertEqual(wall.terminal_states[0]['electrode_id'], 'backplate')
            self.assertEqual(wall.events, [])
            write('nan', code='nan')
            unobserved = read_observations(path, **current)
            self.assertEqual(unobserved.data_integrity['detector_observation']['status'], 'incomplete')
            self.assertEqual(unobserved.events, [])
            from msplatform.execution.context import ExecutionContext
            from msplatform.execution.run_session import RunSession
            import sys
            root = Path(directory); (root / 'results').mkdir(); (root / 'logs').mkdir()
            context = ExecutionContext(workspace=root, python_executable=Path(sys.executable),
                powershell_executable=root / 'unused-pwsh', tools={}, host_state_path=root / 'unused-state',
                policy_path=root / 'unused-policy')
            session = RunSession(context=context, artifact_root=root, run_id='detector-fixture',
                project='fixture', mode='software', package={'run_dir': str(root), 'artifact_run_dir': str(root)},
                capacity_session={}, execution_request=root / 'request.json', result_path=root / 'result.json')
            with self.assertRaisesRegex(ValueError, 'undeclared file'):
                session.classify_file(session.result_dir / 'initial_states.parquet')
            declared = _declare_particle_outputs(session)
            for target in declared.values():
                self.assertEqual(session.classify_file(target), 'required_evidence')
            write_particle_data(session.result_dir, hit, metadata={'schema_version': 2,
                'initial_state_basis': 'native_birth_verified', 'frame_id': 'world',
                'clock': {'basis': 'experiment_relative', 'unit': 's'}, 'species': fixture_ion_species(source)})
            self.assertEqual(len(read_particle_data(session.result_dir)['events']), 1)
            reference = root / 'historical-projection'
            reference.mkdir()
            write_particle_data(reference, baseline, metadata={'schema_version': 2,
                'initial_state_basis': 'native_birth_verified', 'frame_id': 'world',
                'clock': {'basis': 'experiment_relative', 'unit': 's'}, 'species': fixture_ion_species(source)})
            for name in declared:
                self.assertEqual((reference/name).read_bytes(), (session.result_dir/name).read_bytes(), name)
            for target in declared.values():
                self.assertTrue(target.is_file())
                self.assertEqual(session.classify_file(target), 'required_evidence')
            write(0)
            miss = read_observations(path, **kwargs)
            self.assertEqual(miss.data_integrity['detector_observation']['status'], 'complete')
            self.assertEqual(miss.events, [])
            self.assertEqual(miss.terminal_states[0]['physical_outcome'], 'unknown')
            miss_dir = Path(directory) / 'miss'; miss_dir.mkdir()
            write_particle_data(miss_dir, miss, metadata={'schema_version': 2,
                'initial_state_basis': 'native_birth_verified', 'frame_id': 'world',
                'clock': {'basis': 'experiment_relative', 'unit': 's'}, 'species': fixture_ion_species(source)})
            self.assertEqual(summarize_particle_data(read_particle_data(miss_dir))['detection_efficiency']['numerator_count'], 0)
            write('nan')
            missing_evidence = root / 'missing-detector.parquet'
            missing = read_observations(path, **kwargs, evidence_path=missing_evidence, frame_id='world')
            import math
            flags = pq.read_table(missing_evidence)['detector_flag']
            self.assertEqual(flags.null_count, 0)
            self.assertTrue(math.isnan(flags[-1].as_py()))
            self.assertEqual(missing.data_integrity['detector_observation']['status'], 'incomplete')
            self.assertEqual(missing.data_integrity['detector_observation']['missing_particle_ids'], [9])
            for flag, alive in (('nan', False), (0, True)):
                write(flag, status=1)
                detail = read_observations(path, **kwargs).terminal_states[0]['detail']
                self.assertEqual('alive_at_time_limit' in detail, alive)
            write(1, status=1)
            with self.assertRaisesRegex(ValueError, 'contradicts'):
                read_observations(path, **kwargs)
            write(1)
            with self.assertRaisesRegex(ValueError, 'verified detector contract'):
                read_observations(path, **{**kwargs, 'detector_contract': None})

    def test_native_detector_stop_must_match_flag_transition(self):
        source = [{'particle_id': 9, 'species_id': 'ion', 'time_s': 0.,
                   'position_m': [.001, .002, .003], 'velocity_m_s': [1., 2., 3.]}]
        detector = {'surface_id': 'detector_active_face', 'instance_id': 'tof',
                    'member_id': 'detector', 'normal': [0, 0, 1]}
        times = [10., 11., 12., 13.]
        kwargs = dict(initial_states=source, epoch_us=10, backend_version='COMSOL 6.4',
                      observation_times_us=times, position_atol_m=1e-12, velocity_atol_m_s=1e-9,
                      boundary_policy='metal_and_outer_freeze_ideal_pass', detector_contract=detector)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'native.csv'
            for stop in (10.5, 11., 11.5, 12., 12.5):
                with self.subTest(stop=stop):
                    with path.open('w', newline='', encoding='utf-8') as stream:
                        writer = csv.writer(stream)
                        writer.writerow((*COLUMNS, 'detector_flag'))
                        for time in times:
                            writer.writerow([9, 1, time, 1, 2, 3, 1, 2, 3, 1, 2, stop, int(time >= 12)])
                    if 11 <= stop <= 12:
                        hit = read_observations(path, **kwargs)
                        self.assertEqual(hit.events[0]['time_s'], (stop - 10) * 1e-6)
                        self.assertEqual(hit.terminal_states[0]['electrode_id'], 'detector')
                    else:
                        with self.assertRaisesRegex(ValueError, 'transition contradicts terminal Freeze time'):
                            read_observations(path, **kwargs)

    def test_realistic_observations_preserve_missing_terminal_and_initial_binding(self):
        source = [{'particle_id': 9, 'species_id': 'ion', 'time_s': 0.0,
                   'position_m': [0.001, 0.002, 0.003], 'velocity_m_s': [1.0, 2.0, 3.0],
                   'mass_kg': 1e-25, 'charge_state': 1, 'charge_c': 1.602176634e-19,
                   'weight': 1.0, 'parent_particle_id': None, 'lineage_status': 'primary_birth'}]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'native.csv'
            def write(status, x=1.0):
                with path.open('w', newline='', encoding='utf-8') as stream:
                    writer = csv.writer(stream)
                    writer.writerow(COLUMNS)
                    writer.writerow([9, 1, 10, x, 2, 3, 1, 2, 3, 1, status, 'nan'])
                    writer.writerow([9, 1, 12, 1.2, 2, 3, 1, 2, 3, 1, status, 11])
            kwargs = dict(initial_states=source, epoch_us=10, backend_version='COMSOL 6.4',
                          observation_times_us=[10, 12], position_atol_m=1e-12, velocity_atol_m_s=1e-9,
                          boundary_policy='metal_and_outer_freeze_ideal_pass')
            write(1)
            evidence = path.with_suffix('.parquet')
            active = read_observations(path, **kwargs, evidence_path=evidence, frame_id='world')
            import math
            import pyarrow.parquet as pq
            table = pq.read_table(evidence)
            self.assertNotIn('detector_flag', table.column_names)
            self.assertEqual(json.loads(table.schema.metadata[b'msplatform'])['detector_observation'], 'not_requested')
            self.assertEqual(table['solver_stop_time_us'].null_count, 0)
            self.assertTrue(math.isnan(table['solver_stop_time_us'][0].as_py()))
            self.assertEqual(table['state_present'].to_pylist(), [True, True])
            self.assertEqual(active.data_integrity['status'], 'complete')
            self.assertEqual(active.data_integrity['detector_observation'], {
                'schema_version': 1, 'status': 'unavailable', 'cohort_particle_ids': [9],
                'missing_particle_ids': [], 'reason': 'detector_observation_unsupported'})
            self.assertEqual(active.terminal_states[0]['stop_reason'], 'time_limit')
            self.assertIn('alive_at_time_limit', active.terminal_states[0]['detail'])
            self.assertEqual(active.terminal_states[0]['time_s'], 2e-6)
            self.assertEqual(active.terminal_states[0]['attribution_status'], 'unavailable')
            self.assertAlmostEqual(active.trajectories['position_m'][1, 0], .0012)
            active_wire = path.read_text().splitlines()
            members = [{'code': 1, 'instance_id': 'oa', 'member_id': 'grid', 'faces': [17]}]
            for initial_status, prior, code, alive in [(1, 0, 0, True), (1, 0, 1, False), (1, 1, 0, False),
                                                       (1, 0, 'nan', False), (2, 0, 0, False)]:
                with self.subTest(initial_status=initial_status, prior=prior, code=code):
                    path.write_text('\n'.join([active_wire[0] + ',wall_contact_code',
                        active_wire[1].replace(',1,nan', f',{initial_status},nan') + f',{prior}',
                        active_wire[2] + f',{code}']), encoding='utf-8')
                    observed = read_observations(path, **kwargs, wall_contact_members=members)
                    terminal = observed.terminal_states[0]
                    self.assertEqual('alive_at_time_limit' in terminal['detail'], alive)
                    self.assertEqual((terminal['physical_outcome'], terminal['stop_reason']), ('unknown', 'time_limit'))
                    self.assertEqual((terminal['component_id'], terminal['electrode_id']), (None, None))
            deadline = 7.9
            late = math.nextafter(deadline, math.inf)
            self.assertNotEqual(late, deadline)
            self.assertEqual(late * 1e-6, deadline * 1e-6)
            for time in (deadline, late):
                with self.subTest(native_final_us=time):
                    with path.open('w', newline='', encoding='utf8') as stream:
                        writer = csv.writer(stream)
                        writer.writerow(COLUMNS)
                        writer.writerow([9, 1, 0, 1, 2, 3, 1, 2, 3, 1, 1, 'nan'])
                        writer.writerow([9, 1, time, 1.2, 2, 3, 1, 2, 3, 1, 1, 'nan'])
                    result = read_observations(path, **{**kwargs, 'epoch_us': 0, 'observation_times_us': [0, deadline]})
                    terminal = result.terminal_states[0]
                    self.assertEqual(terminal['time_s'], deadline * 1e-6)
                    self.assertEqual(terminal['stop_reason'], 'time_limit')
                    self.assertEqual('alive_at_time_limit' in terminal['detail'], time == deadline)
            write(2)
            frozen = read_observations(path, **kwargs)
            self.assertEqual(frozen.data_integrity['status'], 'complete')
            self.assertEqual(frozen.terminal_states[0]['time_s'], 1e-6)
            self.assertNotIn('alive_at_time_limit', frozen.terminal_states[0]['detail'])
            self.assertEqual(frozen.terminal_states[0]['velocity_m_s'], [1.0, 2.0, 3.0])
            self.assertEqual(frozen.terminal_states[0]['attribution_status'], 'unavailable')
            wire = path.read_text().splitlines()
            for prior, code, expected in [('0', '1', 'surface_hit'), ('1', '1', 'unknown'),
                                          ('0', '0', 'unknown'), ('0', 'nan', 'unknown'),
                                          ('0', '2', 'unknown')]:
                with self.subTest(prior=prior, code=code):
                    path.write_text('\n'.join([wire[0] + ',wall_contact_code',
                                               wire[1] + ',' + prior, wire[2] + ',' + code]), encoding='utf-8')
                    observed = read_observations(path, **kwargs, wall_contact_members=members,
                                                 detector_contact_code=2)
                    terminal = observed.terminal_states[0]
                    self.assertEqual(terminal['physical_outcome'], expected)
                    self.assertEqual((terminal['component_id'], terminal['electrode_id']),
                                     ('oa', 'grid') if expected == 'surface_hit' else (None, None))
                    self.assertEqual(observed.data_integrity['detector_observation']['status'], 'unavailable')
            for prior, code, stop, expected in [('0', '3', '11', 'surface_hit'), ('1', '3', '11', 'unknown'),
                                                 ('0', '0', '11', 'unknown'), ('0', '4', '11', 'unknown'),
                                                 ('0', '3', '9', None)]:
                with self.subTest(prior=prior, code=code, stop=stop):
                    path.write_text('\n'.join([wire[0] + ',wall_contact_code', wire[1] + ',' + prior,
                                               wire[2].rsplit(',', 1)[0] + ',' + stop + ',' + code]), encoding='utf-8')
                    result = read_observations(path, **kwargs, wall_contact_members=members, outer_contact_code=3)
                    if expected is None:
                        self.assertEqual(result.data_integrity['missing_terminal_particle_ids'], [9])
                        continue
                    terminal = result.terminal_states[0]
                    self.assertEqual((terminal['particle_id'], terminal['time_s'], terminal['physical_outcome']),
                                     (9, 1e-6, expected))
                    self.assertTrue(all(terminal[name] is None for name in
                                        ('component_id', 'electrode_id', 'surface_id', 'native_entity_id')))
            with self.assertRaisesRegex(ValueError, 'exterior contact authority'):
                read_observations(path, **kwargs, wall_contact_members=members, outer_contact_code=2,
                                  detector_contact_code=2)
            with self.assertRaisesRegex(ValueError, 'ambiguous'):
                read_observations(path, **kwargs, wall_contact_members=[*members,
                    {'code': 3, 'instance_id': 'oa', 'member_id': 'wall', 'faces': [17]}])
            write(2)
            with self.assertRaisesRegex(ValueError, 'boundary policy'):
                read_observations(path, **{**kwargs, 'boundary_policy': 'unverified'})
            path.write_text(path.read_text().replace(',2,11', ',2,13'), encoding='utf-8')
            self.assertEqual(read_observations(path, **kwargs).data_integrity['missing_terminal_particle_ids'], [9])
            write(4)
            path.write_text(path.read_text().replace(',1.2,2,3,1,2,3,1,4,11', ',nan,2,3,1,2,3,0,4,11'),
                            encoding='utf-8')
            absent_evidence = path.with_name('absent.parquet')
            disappeared = read_observations(path, **kwargs, evidence_path=absent_evidence, frame_id='world')
            absent = pq.read_table(absent_evidence)
            self.assertEqual(absent['state_present'].to_pylist(), [True, False])
            self.assertTrue(math.isnan(absent['x_mm'][1].as_py()))
            self.assertEqual(absent['solver_raw_status'].to_pylist(), [4, 4])
            self.assertEqual(disappeared.data_integrity['missing_terminal_particle_ids'], [9])
            write_particle_data(Path(directory), disappeared, metadata={'schema_version': 2,
                'initial_state_basis': 'native_birth_verified', 'frame_id': 'world',
                'clock': {'basis': 'experiment_relative', 'unit': 's'}, 'species': fixture_ion_species(source)})
            self.assertEqual(summarize_particle_data(read_particle_data(Path(directory)))['census']['counts']['missing_record'], 1)
            write(1, x=1.1)
            with self.assertRaisesRegex(ValueError, 'original birth'):
                read_observations(path, **kwargs)


if __name__ == '__main__':
    unittest.main()
