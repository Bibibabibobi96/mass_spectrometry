"""Local numerical clipping keeps source CSG and exact physical sheet planes."""
import copy
import math
from pathlib import Path
import tempfile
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


class LocalGeometryTests(unittest.TestCase):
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
        with patch('msplatform.adapters.simion.assembly_geometry.assembly_geometry_members',
                   return_value=copy.deepcopy(self.members)):
            return render_assembly_local_gem(self.assembly, **(self.options | changes))

    def test_real_background_and_local_reject_forged_source_layout(self):
        from types import SimpleNamespace
        from tests.contracts.test_simion_assembly_ideal_grids import BackgroundIdealGridTests
        from msplatform.adapters.simion.generic_geometry import (
            compile_assembly_background_geometry, compile_assembly_local_geometry,
            validate_assembly_background_geometry,
        )
        BackgroundIdealGridTests.setUpClass()
        fixture = BackgroundIdealGridTests
        numerics = dict(domain=fixture.domain, pitch_mm=2, boundary='native_zero_neumann',
                        ideal_surface_rows=fixture.rows)
        compiled = compile_assembly_background_geometry(SimpleNamespace(**fixture.snapshot),
            numerics=numerics, group_static_voltages=fixture.static)
        validate_assembly_background_geometry(compiled)
        forged = copy.deepcopy(compiled)
        forged['source_snapshot']['composition_plan']['composition']['instances'][0]['transform']['translation_mm'][0] += 1
        with self.assertRaises(ValueError):
            validate_assembly_background_geometry(forged)
        bad_provider = copy.deepcopy(fixture.snapshot)
        instance = next(iter(bad_provider['components_source']))
        bad_provider['components_source'][instance]['unexpected_geometry_authority'] = True
        with self.assertRaises(ValueError):
            compile_assembly_background_geometry(SimpleNamespace(**bad_provider),
                numerics=numerics, group_static_voltages=fixture.static)
        altered = copy.deepcopy(fixture.snapshot)
        altered['composition_plan']['composition']['instances'][0]['transform']['translation_mm'][0] += 1
        local = dict(domain=self.domain, pitch_mm=[1., 1., 1.], dimensions=[9, 9, 9],
                     active_window=self.window, ideal_surface_rows=[])
        with self.assertRaises(ValueError):
            compile_assembly_local_geometry(SimpleNamespace(**altered), numerics=local,
                group_static_voltages=fixture.static)

    def test_cross_component_csg_retained_clipping_declared_and_source_unchanged(self):
        before = copy.deepcopy((self.assembly, self.members, self.options))
        result = self.render()
        self.assertEqual((self.assembly, self.members, self.options), before)
        self.assertEqual(result['physical_members'], self.members)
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
        with patch('msplatform.adapters.simion.assembly_geometry.assembly_geometry_members',
                   return_value=self.members[:2]), self.assertRaisesRegex(ValueError, 'strictly inside'):
            render_assembly_background_gem(self.assembly, domain=self.domain, pitch_mm=[1, 1, 1],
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

    def test_only_proven_true_ground_overlap_is_admitted_for_local_solids(self):
        self.members.append(member('second', 'crossing2', copy.deepcopy(self.members[1]['shape'])))
        voltages = self.options['group_static_voltages'] + [
            dict(instance_id='second', electrode_group_id='crossing2', voltage_v=0)]
        result = self.render(group_static_voltages=voltages)
        self.assertEqual(result['same_static_voltage_overlaps'][0]['voltage_v'], 0)
        for row in voltages:
            row['voltage_v'] = 1
        with self.assertRaisesRegex(ValueError, 'overlap'):
            self.render(group_static_voltages=voltages)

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
        self.assertEqual(result['physical_members'], original)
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
            with patch('msplatform.adapters.simion.generic_geometry.validate_assembly_local_geometry'):
                plan = plan_assembly_local_geometry(dict(rendered=rendered), run_directory=root)
            self.assertFalse(root.exists())
            self.assertEqual([op['operation_id'] for op in plan.operations], ['geometry_local'])
            spec = next(value for path, value in plan.materializations.items() if path.endswith('_build.lua'))
            self.assertIn('exact_physical_sheet_rows=true', spec)
            self.assertIn('FIELD', rendered['scope'].upper())
            self.assertNotIn('refine', plan.operations[0]['arguments'])


if __name__ == '__main__':
    unittest.main()
