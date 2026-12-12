"""Local numerical clipping keeps source CSG and exact physical sheet planes."""
import copy
import math
from pathlib import Path
import tempfile
import sys
import unittest
from unittest.mock import patch

from msplatform.adapters.simion.assembly_geometry import (
    render_assembly_background_gem, render_assembly_local_gem,
)
from msplatform.adapters.simion.native_plans import plan_assembly_local_geometry


def member(instance, name, shape, role='physical_solid'):
    return dict(instance_id=instance, member_id=name, electrode_group_id=name,
        representation_role=role, source_refs=['/' + name], shape=shape,
        transform=dict(schema_version=1, role='rigid_transform', from_frame_id='local',
            to_frame_id='world', rotation=[[1, 0, 0], [0, 1, 0], [0, 0, 1]],
            translation_mm=[0, 0, 0]))


class LocalGeometryFixture:
    def setUp(self):
        self.assembly = dict(composition_plan=dict(composition=dict(assembly_frame_id='world')))
        self.domain = dict(frame_id='world', minimum_mm=[-4., -4., -4.], maximum_mm=[4., 4., 4.])
        self.window = dict(frame_id='world', minimum_mm=[-3., -3., -3.], maximum_mm=[3., 3., 3.])
        self.members = [
            member('part', 'sheet', dict(kind='box', center_mm=[0, 0, 0], size_mm=[4, 4, 0]), 'ideal_surface'),
            member('other', 'crossing', dict(kind='box', center_mm=[3, 0, 1], size_mm=[4, 2, 1])),
            member('other', 'outside', dict(kind='box', center_mm=[30, 0, 0], size_mm=[2, 2, 2])),
        ]
        self.options = dict(domain=self.domain, pitch_mm=[1., 1., 1.], dimensions=[9, 9, 9],
            active_window=self.window,
            ideal_surface_rows=[dict(instance_id='part', member_id='sheet', row_index=4)],
            group_static_voltages=[dict(instance_id=m['instance_id'], electrode_group_id=m['electrode_group_id'],
                                      voltage_v=0) for m in self.members])

    def render(self, **changes):
        return render_assembly_local_gem(self.assembly, tuple(copy.deepcopy(self.members)), **(self.options | changes))


class LocalGeometryTests(LocalGeometryFixture, unittest.TestCase):
    def test_real_background_and_local_reject_forged_source_layout(self):
        from types import SimpleNamespace
        from msplatform import assembly, components
        from msplatform.components.registry import ProviderDescriptor, register_provider
        from msplatform.contracts.machine_contracts import ContractError
        from tests.contracts.test_support import registered_component as toy
        from msplatform.applications.assembly_fields import (
            compile_assembly_background_geometry, compile_assembly_local_geometry,
            validate_assembly_background_geometry, validate_assembly_local_geometry,
        )

        provider = 'toy_local_field_layout'

        def resolve(source, profile):
            resolved, interface = toy.resolve(source, profile)
            return resolved, dict(interface, component_id=provider)

        def validate(source, resolved, interface):
            if resolve(source, interface.get('geometry_profile_id')) != (resolved, interface):
                raise ContractError('local field fixture source or interface mismatch')

        def members(resolved, interface):
            width = resolved['width_mm']
            return [*toy.members(resolved, interface), dict(member_id='sheet', electrode_group_id='body',
                         shape=dict(kind='box', center_mm=[0, 0, 2], size_mm=[width, width, 0]),
                         source_refs=['/width_mm'], local_frame_id='toy_local', length_unit='mm',
                         representation_role='ideal_surface')]

        register_provider(ProviderDescriptor(provider, provider, resolve, validate, members, (__name__,)))
        component = components.resolve_component(dict(provider_id=provider, design=dict(width_mm=2)))
        transform = self.members[0]['transform'] | {'from_frame_id': 'toy_local'}
        design = assembly.assemble(dict(schema_version=5, role='assembly_composition',
            assembly_definition_id='local_field_layout', assembly_frame_id='world',
            position_tolerance_mm=1e-6, angular_tolerance_rad=1e-6, connections=[], containments=[],
            instances=[dict(instance_id='part', component_id=provider, transform=transform)]),
            {'part': component})
        snapshot = {name: getattr(design, name) for name in
                    ('composition_plan', 'components_resolved', 'components_source')}
        static = [dict(instance_id='part', electrode_group_id='body', voltage_v=0)]
        numerics = dict(domain=self.domain, pitch_mm=2, boundary='native_zero_neumann',
                        ideal_surface_rows=[dict(instance_id='part', member_id='sheet', row_index=3)])
        compiled = compile_assembly_background_geometry(design, numerics=numerics, group_static_voltages=static)
        validate_assembly_background_geometry(compiled)
        from msplatform.applications.simion_operations import build_geometry
        rendered_forgery = copy.deepcopy(compiled)
        rendered_forgery['rendered']['ideal_surface_projection'][0]['native_id'] = 999
        context = SimpleNamespace(tools={'simion': Path(sys.executable)}, execution_root=Path.cwd())
        with patch('msplatform.execution.stage_policy.read_stage_policy', return_value=({}, None)), \
                patch('msplatform.execution.owner.run_managed_stage') as launch:
            with self.assertRaisesRegex(ValueError, 'differs from canonical source projection'):
                build_geometry(rendered_forgery, context=context)
            launch.assert_not_called()
        forged = copy.deepcopy(compiled)
        forged['source_snapshot']['composition_plan']['composition']['instances'][0]['transform']['translation_mm'][0] += 1
        with self.assertRaises(ValueError):
            validate_assembly_background_geometry(forged)
        bad_provider = copy.deepcopy(snapshot)
        instance = next(iter(bad_provider['components_source']))
        bad_provider['components_source'][instance]['unexpected_geometry_authority'] = True
        with self.assertRaises(ValueError):
            compile_assembly_background_geometry(SimpleNamespace(**bad_provider),
                numerics=numerics, group_static_voltages=static)
        altered = copy.deepcopy(snapshot)
        altered['composition_plan']['composition']['instances'][0]['transform']['translation_mm'][2] += 1
        local = dict(domain=self.domain, pitch_mm=[1., 1., 1.], dimensions=[9, 9, 9],
                     active_window=self.window,
                     ideal_surface_rows=[dict(instance_id='part', member_id='sheet', row_index=6)])
        original = compile_assembly_local_geometry(design, numerics=local, group_static_voltages=static)
        validate_assembly_local_geometry(original)
        original['source_snapshot']['composition_plan']['composition']['instances'][0]['transform']['translation_mm'][0] += 1
        with self.assertRaisesRegex(ValueError, 'differs from canonical source projection'):
            validate_assembly_local_geometry(original)
        with self.assertRaisesRegex(ValueError, 'align exactly'):
            compile_assembly_local_geometry(SimpleNamespace(**altered), numerics=local,
                group_static_voltages=static)

    def test_cross_component_csg_retained_clipping_declared_and_source_unchanged(self):
        before = copy.deepcopy((self.assembly, self.members, self.options))
        result = self.render()
        self.assertEqual((self.assembly, self.members, self.options), before)
        self.assertEqual(result['physical_members'], tuple(self.members))
        self.assertEqual([m['member_id'] for m in result['members']], ['crossing'])
        self.assertIn('centered_box3D(3,0,1,4,2,1)', result['gem'])
        inventory = {m['member_id']: m for m in result['source_member_inventory']}
        self.assertTrue(inventory['crossing']['technical_clipping'])
        self.assertFalse(inventory['outside']['selected'])
        sheet = result['ideal_surface_projection'][0]
        self.assertEqual(sheet['projected_coordinate_mm'], sheet['world_coordinate_mm'])
        self.assertEqual(sheet['physical_member'], self.members[0])
        self.assertEqual(result['active_window'], self.window)

    def test_background_still_refuses_crossing_solids(self):
        with self.assertRaisesRegex(ValueError, 'strictly inside'):
            render_assembly_background_gem(self.assembly, tuple(self.members[:2]), domain=self.domain, pitch_mm=[1, 1, 1],
                boundary='native_zero_neumann', ideal_surface_rows=self.options['ideal_surface_rows'])

    def test_off_grid_sheet_is_refused_without_snapping(self):
        self.members[0]['shape']['center_mm'][2] = .125
        with self.assertRaisesRegex(ValueError, 'align exactly'):
            self.render()

    def test_explicit_binary64_grid_retains_nondecimal_pitch_and_origin(self):
        origin = -79.07918680341103
        pitch = .05000000000000001
        plane = origin + 1283 * pitch
        self.members[0]['shape']['center_mm'][2] = plane
        self.members[1]['shape']['center_mm'][2] = 10
        domain = dict(self.domain, minimum_mm=[-4, -4, origin],
                      maximum_mm=[4, 4, origin + 7600 * pitch])
        window = dict(self.window, minimum_mm=[-3, -3, -50], maximum_mm=[3, 3, 290])
        rows = [dict(instance_id='part', member_id='sheet', row_index=1283)]
        result = self.render(domain=domain, pitch_mm=[1, 1, pitch], dimensions=[9, 9, 7601],
                             active_window=window, ideal_surface_rows=rows)
        self.assertIn(format(pitch, '.17g'), result['gem'])
        self.assertIn(format(-origin, '.17g'), result['gem'])
        self.assertEqual(result['ideal_surface_projection'][0]['world_coordinate_mm'], plane)
        bad = dict(domain, maximum_mm=[4, 4, math.nextafter(domain['maximum_mm'][2], math.inf)])
        with self.assertRaisesRegex(ValueError, 'reconstruct'):
            self.render(domain=bad, pitch_mm=[1, 1, pitch], dimensions=[9, 9, 7601],
                        active_window=window, ideal_surface_rows=rows)

    def test_invalid_window_dimensions_or_missing_sheet_refused(self):
        for changes in (dict(dimensions=[9, 9, True]), dict(pitch_mm=[1, 1, 0]),
                        dict(active_window=self.domain), dict(ideal_surface_rows=[])):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.render(**changes)

    def test_intersecting_solid_keeps_its_subtractive_csg(self):
        base = self.members[1]['shape']
        self.members[1]['shape'] = dict(kind='difference', base=base,
            tools=[dict(kind='box', center_mm=[3, 0, 1], size_mm=[5, 1, .5])])
        result = self.render()
        self.assertIn('notin { centered_box3D(3,0,1,5,1,0.5) }', result['gem'])
        self.assertEqual(result['physical_members'][1], self.members[1])

    def test_flush_cavity_continues_outward_only_and_near_flush_is_not_opened(self):
        base = dict(kind='box', center_mm=[0, 0, 1], size_mm=[6, 6, 2])
        tool = dict(kind='box', center_mm=[0, 0, 1], size_mm=[4, 4, 2])
        self.members[1]['shape'] = dict(kind='difference', base=base, tools=[tool])
        original = copy.deepcopy(self.members)
        result = self.render()
        extension = result['serialization']['flush_cutter_extensions'][0]
        self.assertEqual(extension['extensions'], [dict(tool_index=0, local_axis=2,
            world_axis=2, original_interval_mm=[0., 2.], projected_interval_mm=[-1., 3.],
            local_pitch_mm=1.)])
        self.assertIn('notin { centered_box3D(0,0,1,4,4,4) }', result['gem'])
        self.assertEqual(self.members, original)
        self.assertEqual(result['physical_members'], tuple(original))
        self.members[1]['shape']['tools'][0]['size_mm'][2] = math.nextafter(2., 0.)
        # Exact equality is required; no epsilon may erase a near-flush end wall.
        self.assertNotIn('flush_cutter_extensions', self.render()['serialization'])

    def test_frozen_oa_shield_union_keeps_original_geometry_and_exact_exit_plane(self):
        from msplatform.adapters.simion.assembly_geometry import _open_flush_box_tools
        from msplatform.contracts.rigid_transform import RigidTransform
        center = [-14.013621843807044, 0., 123.070813196589]
        shell = dict(kind='difference',
            base=dict(kind='box', center_mm=center, size_mm=[148., 148., 310.00000000000006]),
            tools=[dict(kind='box', center_mm=center, size_mm=[140., 140., 310.00000000000006])])
        shape = dict(kind='union', parts=[shell,
            dict(kind='box', center_mm=[center[0], 0., -29.929186803411028], size_mm=[148., 148., 4.])])
        before = copy.deepcopy(shape)
        rows = []
        projected = _open_flush_box_tools(shape,
            RigidTransform.from_contract(self.members[1]['transform']),
            [1., 1., .05000000000000001], rows)
        self.assertEqual(shape, before)
        self.assertEqual(projected['parts'][1], shape['parts'][1])
        self.assertEqual(rows[0]['original_interval_mm'][1], 278.07081319658903)
        self.assertEqual(rows[0]['projected_interval_mm'][1], 278.12081319658904)
        self.assertEqual(projected['parts'][0]['base'], shell['base'])
        self.assertEqual(projected['parts'][0]['tools'][0]['size_mm'][:2], [140., 140.])

    def test_native_plan_has_exact_sheet_guard_no_solve_or_file_side_effect(self):
        rendered = self.render()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / 'not_created'
            plan = plan_assembly_local_geometry(dict(rendered=rendered), run_directory=root)
            self.assertFalse(root.exists())
            self.assertEqual([op['operation_id'] for op in plan.operations], ['geometry_local'])
            spec = next(value for path, value in plan.materializations.items() if path.endswith('_build.lua'))
            self.assertIn('exact_physical_sheet_rows=true', spec)
            self.assertIn('FIELD', rendered['scope'].upper())
            self.assertNotIn('refine', plan.operations[0]['arguments'])

    def test_native_surface_transport_is_private_and_publication_keeps_typed_order(self):
        for writer_stopped in (True, False):
            with self.subTest(writer_stopped=writer_stopped):
                self._private_geometry_capture(writer_stopped=writer_stopped)

    def _private_geometry_capture(self, *, writer_stopped):
        import json
        import math
        from types import SimpleNamespace
        from unittest.mock import Mock
        from msplatform.adapters.simion.geometry_execution import execute_assembly_local_geometry
        from msplatform.adapters.simion.lua_serialization import lua_value
        from msplatform.io.simion_surface_samples import read_surface_samples
        from msplatform.io.simion_projected_nodes import read_projected_nodes

        compiled = dict(rendered=self.render())
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            run, private = base / 'published', base / 'private'
            private.mkdir()
            logs = run / 'logs'
            logs.mkdir(parents=True)
            inputs = run / 'inputs'
            table = run / 'results/local_surface.parquet'
            wire = private / 'local_surface_capture.csv'
            mask = run / 'results/local_projected_nodes.parquet'
            mask_wire = private / 'local_projected_nodes_capture.csv'
            state = run / 'results/local_surface_state.json'
            dimensions = compiled['rendered']['dimensions']
            pitch = compiled['rendered']['pitch_mm']
            pitch = pitch if isinstance(pitch, list) else [pitch] * 3

            def native(operation, *, arguments, **options):
                self.assertEqual(operation, 'geometry_local')
                self.assertIs(options['run_in_native_work'], True)
                control = Path(arguments[-1]).read_text(encoding='utf8')
                self.assertIn('surface_witnesses=' + lua_value(str(wire)), control)
                self.assertNotIn(lua_value(str(table)), control)
                self.assertIn('projected_node_mask=' + lua_value(str(mask_wire)), control)
                self.assertNotIn(lua_value(str(mask)), control)
                self.assertFalse(table.exists())
                wire.write_bytes(b'1,2,3,nil,-0,0.125\n1,2,3,0.5,nil,nil\n')
                (run / 'simion/geometry/local_field.pa#').write_bytes(b'pa')
                mask_wire.write_bytes(b'x_gu,y_gu,z_gu,sheet_native_id,actual_native_id,is_extra_projected_node\n'
                                      b'2,3,4,1,1,true\n1,2,3,1,2,false\n')
                state.write_text(json.dumps(dict(schema_version=1, mode='empty', grid=dimensions,
                    pitch=pitch, scanned_nodes=math.prod(dimensions), offset_nodes=0)), encoding='utf8')
                (logs / 'operation_0001.stdout.log').write_bytes(
                    b'BUILD_GEOMETRY=PASS ROLE=local\nFIELD_CONSTRAINT_COLD_REOPEN=PASS\n')

            session = SimpleNamespace(run_dir=run, artifact_run_dir=run, input_dir=inputs, log_dir=logs,
                context=SimpleNamespace(tools={'simion': Path('/solver')}), canonical_path=Path,
                expected_operation_ids=('geometry_local',), declare_file=Mock(), add_input=Mock(),
                native_work_directory=lambda: private, run_process=native, writers_stopped=writer_stopped)
            if not writer_stopped:
                with self.assertRaisesRegex(ValueError, 'writer has not stopped'):
                    execute_assembly_local_geometry(session, compiled=compiled, limits={})
                self.assertTrue(wire.is_file())
                self.assertTrue(mask_wire.is_file())
                self.assertFalse(table.exists())
                self.assertFalse(mask.exists())
                return
            result = execute_assembly_local_geometry(session, compiled=compiled, limits={})
            self.assertEqual(list(read_projected_nodes(mask)), [
                dict(x_gu=2,y_gu=3,z_gu=4,sheet_native_id=1,actual_native_id=1,is_extra_projected_node=True),
                dict(x_gu=1,y_gu=2,z_gu=3,sheet_native_id=1,actual_native_id=2,is_extra_projected_node=False),
            ])
            rows = read_surface_samples(table)
            self.assertEqual(rows, [(1, 2, 3, None, -0.0, 0.125), (1, 2, 3, 0.5, None, None)])
            self.assertEqual(math.copysign(1, rows[0][4]), -1)
            self.assertTrue(wire.is_file())  # the owner, not the action, retires native work
            self.assertEqual(list(run.rglob('*.csv')), [])
            data = result['manifest_extra_fields']['products']['geometry']['data']
            self.assertIn('local_surface.parquet', data)
            self.assertIn('local_surface_state.json', data)
            self.assertNotIn('local_surface_capture.csv', data)
            self.assertEqual([path for path in result['required_output_paths'] if path.endswith('_surface.parquet')],
                             [str(table)])


if __name__ == '__main__':
    unittest.main()
