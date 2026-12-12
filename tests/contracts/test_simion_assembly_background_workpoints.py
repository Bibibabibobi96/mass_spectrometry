"""Bounded full-domain OFF/ON planning; inert transport is never native evidence."""
import copy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from msplatform.adapters.simion import field_worker
from msplatform.adapters.simion.resources import native_resource_path
from msplatform.io.manifest_records import file_record


class WorkpointsFixture(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.raw = self.root/'raw.pa#'
        self.raw.write_bytes(b'INERT_RAW_NOT_PA')
        mask = self.root/'mask.csv'
        mask.write_text('x,y,z,physical_before\n1,2,3,true\n', encoding='utf8')
        self.arguments = dict(raw_geometry_record=file_record(self.raw, 'solver_native_binary'),
            projection_mask_record=file_record(mask, 'required_evidence'),
            source_identity=dict(geometry_sha256='A'*64, physics_sha256='B'*64,
                                 source_cohort_sha256='C'*64),
            origin_mm=[-10, 0, 5], workpoint_voltages_v={'off': {1: 0, 2: -1234.125},
                                                      'on': {1: 17.25, 2: -1234.125}},
            output_directory=self.root/'run'/'results',
            operating_builder=native_resource_path('build_dirichlet_patch_operating_pa.lua'))

    def plan(self, **changes):
        return field_worker.plan_assembly_background_workpoints(**(self.arguments | changes))

    def session(self):
        run = self.root/'run'
        logs = run/'logs'
        logs.mkdir(parents=True, exist_ok=True)
        declared = []
        def declare(path, role):
            declared.append((str(path), role))
            return Path(path)
        return SimpleNamespace(expected_operation_ids=('solve_background_off', 'solve_background_on'),
            input_dir=run/'inputs', artifact_run_dir=run, log_dir=logs,
            canonical_path=lambda path: Path(path).resolve(), declare_file=declare,
            add_input=lambda name, record: None, declared=declared)

    def run_inert(self, plan, *, complete=True):
        session = self.session()
        session.expected_operation_ids = tuple(row['operation_id'] for row in plan['operations'])
        def inert(_session, **kwargs):
            ordinal = session.expected_operation_ids.index(kwargs['operation_id'])+1
            Path(kwargs['arguments'][1]).write_bytes(b'INERT_OUTPUT_NOT_PA')
            if 'native_surface' in plan['identity']['sources']:
                Path(kwargs['arguments'][1]).with_suffix('.pa-surf').write_bytes(b'INERT_SOLVED_SURFACE')
            (session.log_dir/f'operation_{ordinal:04d}.stdout.log').write_text(
                'DIRICHLET_PATCH_OPERATING_PA=PASS' if complete else 'FAILED', encoding='utf8')
        with patch('msplatform.execution.owner.current_managed_native_store', return_value=object()), \
                patch.object(field_worker, 'run_rf_field_lua', side_effect=inert) as transport:
            result = field_worker.run_assembly_background_workpoints(session, plan=plan,
                limits={'fixture': True}, allow_asynchronous_io=False)
        return result, transport.call_args_list, session


class BackgroundWorkpointsTests(WorkpointsFixture):
    def test_named_unit_drives_preserve_exact_same_condition_parent(self):
        from msplatform.applications.simion_operations import _assembly_workpoint_voltages

        groups = {'oa': {'pusher': {'kind': 'pulse'}, 'puller': {'kind': 'pulse'}},
                  'tof': {'drift': {'kind': 'static', 'voltage_v': -1234.125}}}
        response_groups = {'response-001': ('oa', 'puller'), 'response-002': ('oa', 'pusher')}
        mapping = [{'instance_id': component, 'electrode_group_id': group, 'native_id': index}
                   for index, (component, group) in enumerate(
                       (('oa', 'pusher'), ('oa', 'puller'), ('tof', 'drift')), 1)]
        volts = _assembly_workpoint_voltages(groups, mapping, response_groups)
        parent_plan = self.plan(workpoint_voltages_v=volts)
        parent, _, _ = self.run_inert(parent_plan)
        records = {row['workpoint']: {'record': row['record']} for row in parent['field_only_workpoints']}
        local_volts = _assembly_workpoint_voltages(groups, [
            dict(mapping[2], native_id=1)], response_groups)
        options = dict(workpoint_voltages_v=local_volts, parent_workpoints=records,
                       parent_origin_mm=self.arguments['origin_mm'],
                       parent_source_identity=self.arguments['source_identity'])
        local = self.plan(**options)
        self.assertEqual(parent['identity']['native_voltages_v'],
                         {'bias': [0.0, 0.0, -1234.125], 'response-001': [0.0, 1.0, 0.0],
                          'response-002': [1.0, 0.0, 0.0]})
        self.assertEqual(local['identity']['native_voltages_v'],
                         {'bias': [-1234.125], 'response-001': [0.0], 'response-002': [0.0]})
        self.assertEqual([row['arguments'][2] for row in local['operations']],
                         [records[name]['record']['path'] for name in local_volts])
        with self.assertRaisesRegex(ValueError, 'same named parent'):
            self.plan(**(options | {'parent_workpoints': {'bias': records['bias']}}))

    def test_exact_native_vectors_same_raw_and_no_workbench_or_collision_installation(self):
        plan = self.plan(convergence_v=1e-6)
        self.assertFalse((self.root/'run').exists())
        operations = plan['operations']
        self.assertEqual([row['operation_id'] for row in operations],
                         ['solve_background_off', 'solve_background_on'])
        self.assertEqual(operations[0]['arguments'], [str(self.raw),
            str(self.root/'run/results/background_field_only_off.pa0'), 'zero_neumann',
            '-10,0,5', '-10,0,5', '0,-1234.125', '9.9999999999999995e-07'])
        self.assertEqual(operations[1]['arguments'][0], str(self.raw))
        self.assertEqual(operations[1]['arguments'][5], '17.25,-1234.125')
        self.assertEqual(plan['identity']['collision_installation'], 'forbidden')
        self.assertEqual(plan['identity']['cold_solved_pa_verification'], 'not_performed')

    def test_invalid_vectors_origin_and_convergence_rejected_without_files(self):
        invalid = [dict(workpoint_voltages_v={'off': {1: 0}}),
            dict(workpoint_voltages_v={'off': {2: 1}, 'on': {2: 1}}),
            dict(workpoint_voltages_v={'off': {1: 0}, 'on': {1: 0, 2: 0}}),
            dict(workpoint_voltages_v={'off': {1: float('nan')}, 'on': {1: 0}}),
            dict(origin_mm=[0, float('inf'), 0]), dict(convergence_v=0),
            dict(source_identity={})]
        for changes in invalid:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.plan(**changes)
        self.assertFalse((self.root/'run').exists())

    def test_inert_transport_records_sources_vectors_and_noninstallable_role(self):
        plan = self.plan()
        before = self.raw.read_bytes()
        result, calls, _session = self.run_inert(plan)
        self.assertEqual(len(calls), 2)
        for call in calls:
            self.assertEqual(call.kwargs['stage'], 'pa_refine')
            self.assertFalse(call.kwargs['allow_asynchronous_io'])
            self.assertIn(self.arguments['raw_geometry_record'], call.kwargs['immutable_input_records'])
            self.assertIn(self.arguments['projection_mask_record'], call.kwargs['immutable_input_records'])
        self.assertEqual(self.raw.read_bytes(), before)
        self.assertEqual(result['identity'], plan['identity'])
        self.assertEqual(result['identity']['role'], 'simion_assembly_background_field_only')
        self.assertEqual([row['workpoint'] for row in result['field_only_workpoints']], ['off', 'on'])
        self.assertEqual(json.loads(Path(plan['report_path']).read_text()), result)

    def test_missing_managed_scope_or_wrong_admission_does_not_dispatch(self):
        session = self.session()
        with patch('msplatform.execution.owner.current_managed_native_store', return_value=None), \
                patch.object(field_worker, 'run_rf_field_lua') as transport:
            with self.assertRaisesRegex(ValueError, 'managed native Store'):
                field_worker.run_assembly_background_workpoints(session, plan=self.plan(),
                    limits={}, allow_asynchronous_io=None)
            transport.assert_not_called()
        session.expected_operation_ids = ('other',)
        with patch('msplatform.execution.owner.current_managed_native_store', return_value=object()), \
                patch.object(field_worker, 'run_rf_field_lua') as transport:
            with self.assertRaisesRegex(ValueError, 'admitted operations'):
                field_worker.run_assembly_background_workpoints(session, plan=self.plan(),
                    limits={}, allow_asynchronous_io=None)
            transport.assert_not_called()

    def test_explicit_surface_identity_propagates_without_mutating_sources(self):
        surface = self.raw.with_suffix('.pa-surf')
        surface.write_bytes(b'INERT_RAW_SURFACE')
        source_record = file_record(surface, 'solver_native_binary')
        plan = self.plan(native_surface_record=source_record)
        result, calls, _session = self.run_inert(plan)
        self.assertEqual(surface.read_bytes(), b'INERT_RAW_SURFACE')
        for call in calls:
            self.assertIn(source_record, call.kwargs['immutable_input_records'])
        self.assertTrue(all(row['native_surface_record']['bytes'] > 0
                            for row in result['field_only_workpoints']))

    def test_tampered_native_arguments_rejected_before_dispatch(self):
        plan = copy.deepcopy(self.plan())
        plan['operations'][0]['arguments'][2] = 'zero_dirichlet'
        with self.assertRaisesRegex(ValueError, 'differs from frozen identity'):
            self.run_inert(plan)

    def test_existing_destination_or_tampered_source_rejected_before_dispatch(self):
        plan = self.plan()
        output = Path(plan['operations'][0]['output'])
        output.parent.mkdir(parents=True)
        output.write_bytes(b'KEEP')
        with self.assertRaises(FileExistsError):
            self.run_inert(plan)
        self.assertEqual(output.read_bytes(), b'KEEP')
        self.raw.write_bytes(b'CHANGED')
        with self.assertRaisesRegex(AssertionError, 'byte count changed'):
            self.run_inert(plan)

    def test_unbound_surface_and_missing_completion_never_publish_success(self):
        plan = self.plan()
        self.raw.with_suffix('.pa-surf').write_bytes(b'INERT_SURFACE')
        with self.assertRaisesRegex(ValueError, 'surface closure differs'):
            self.run_inert(plan)
        self.raw.with_suffix('.pa-surf').unlink()
        with self.assertRaisesRegex(ValueError, 'completion marker missing'):
            self.run_inert(plan, complete=False)
        self.assertFalse(Path(plan['report_path']).exists())
        self.assertEqual(json.loads((self.root/'run/inputs/background_workpoints.json').read_text()), plan)


class LocalOperatingWorkpointsTests(WorkpointsFixture):
    def local_arguments(self):
        parents = {}
        for name in ('off', 'on'):
            path = self.root/('parent_' + name + '.pa0')
            path.write_bytes(('INERT_PARENT_' + name).encode())
            surface = path.with_suffix('.pa-surf')
            surface.write_bytes(('INERT_PARENT_SURFACE_' + name).encode())
            parents[name] = dict(record=file_record(path, 'solver_native_binary'),
                native_surface_record=file_record(surface, 'solver_native_binary'))
        return dict(parent_workpoints=parents, parent_origin_mm=[-20, -10, -5],
                    parent_source_identity=self.arguments['source_identity'])

    def test_local_uses_directed_parents_and_same_runner_without_background_boundary(self):
        changes = self.local_arguments()
        plan = self.plan(**changes)
        self.assertEqual(plan['identity']['role'], 'simion_assembly_local_operating')
        self.assertEqual(plan['identity']['boundary_policy'], 'same_condition_parent_dirichlet')
        for name, operation in zip(('off', 'on'), plan['operations']):
            self.assertEqual(operation['arguments'][2], changes['parent_workpoints'][name]['record']['path'])
            self.assertEqual(operation['arguments'][3:5], ['-20,-10,-5', '-10,0,5'])
            self.assertEqual(operation['operation_id'], 'solve_local_' + name)
        before = {row['path']: Path(row['path']).read_bytes()
                  for parent in changes['parent_workpoints'].values() for row in parent.values()}
        result, calls, _ = self.run_inert(plan)
        self.assertNotIn('field_only_workpoints', result)
        self.assertEqual([row['workpoint'] for row in result['local_operating_workpoints']], ['off', 'on'])
        for call in calls:
            for parent in changes['parent_workpoints'].values():
                for record in parent.values():
                    self.assertIn(record, call.kwargs['immutable_input_records'])
        self.assertTrue(all(Path(path).read_bytes() == value for path, value in before.items()))

    def test_local_rejects_incomplete_conflicting_identity_and_duplicate_parent(self):
        changes = self.local_arguments()
        invalid = [dict(parent_source_identity={'physics_sha256': 'X'*64}),
                   dict(parent_origin_mm=None), dict(parent_origin_mm=[0, float('nan'), 0]),
                   dict(parent_workpoints={'off': changes['parent_workpoints']['off']}),
                   dict(parent_workpoints={name: changes['parent_workpoints']['off'] for name in ('off', 'on')})]
        for change in invalid:
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.plan(**(changes | change))
        self.assertFalse((self.root/'run').exists())

    def test_local_rejects_changed_parent_bytes_or_unbound_surface_before_dispatch(self):
        changes = self.local_arguments()
        plan = self.plan(**changes)
        source = Path(changes['parent_workpoints']['off']['record']['path'])
        source.write_bytes(b'CHANGED')
        with patch.object(field_worker, 'run_rf_field_lua') as transport:
            with self.assertRaisesRegex(AssertionError, 'byte count changed'):
                self.run_inert(plan)
            transport.assert_not_called()
        changes = self.local_arguments()
        plan = self.plan(**changes)
        source.write_bytes(b'X' * source.stat().st_size)
        with self.assertRaisesRegex(AssertionError, 'SHA-256 changed'):
            self.run_inert(plan)
        changes = self.local_arguments()
        del changes['parent_workpoints']['on']['native_surface_record']
        with self.assertRaisesRegex(ValueError, 'Parent fractional surface closure differs'):
            self.run_inert(self.plan(**changes))


if __name__ == '__main__':
    unittest.main()
