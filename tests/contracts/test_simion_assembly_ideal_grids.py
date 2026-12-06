"""Field-only row projection of the real complete five-grid neutral Assembly."""
import copy
import itertools
import math
from pathlib import Path
import unittest

from msplatform import assembly, components
from msplatform.adapters.simion.assembly_geometry import render_assembly_background_gem
from msplatform.adapters.simion.assembly_geometry import _gem_shape, _pieces, _sheet_bounds
from msplatform.components.geometry_members import assembly_geometry_members
from msplatform.components.shape_query import shape_relation
from msplatform.contracts.rigid_transform import RigidTransform


class PrimitiveProjectionTests(unittest.TestCase):
    def test_annulus_keeps_bore_and_rejects_nonpositive_thickness(self):
        shape = dict(kind='annulus',center_xy_mm=[7,11],z_min_mm=2,z_max_mm=3,
                     inner_radius_mm=4,outer_radius_mm=6)
        before = copy.deepcopy(shape)
        converted = _gem_shape(shape)
        self.assertEqual(shape_relation(converted,[7,11,2.5]),'outside')
        self.assertEqual(shape_relation(converted,[12,11,2.5]),'interior')
        pose = RigidTransform('local','world',((1,0,0),(0,1,0),(0,0,1)),(0,0,0))
        pieces = _pieces(shape,pose,[])
        self.assertEqual(len(pieces),1)
        self.assertEqual(len(pieces[0][1]),1)
        self.assertEqual(shape,before)
        with self.assertRaises(ValueError):
            _gem_shape(dict(shape,z_max_mm=2))

    def test_sheet_axis_transform_and_unsupported_annulus_fail(self):
        pose = dict(schema_version=1,role='rigid_transform',from_frame_id='local',to_frame_id='world',
                    rotation=[[0,0,1],[1,0,0],[0,1,0]],translation_mm=[7,11,13])
        member = dict(shape=dict(kind='box',center_mm=[2,3,5],size_mm=[4,6,0]),transform=pose)
        axis,lo,hi,predicate = _sheet_bounds(member)
        self.assertEqual((axis,lo,hi,predicate),(0,[12,11,13],[12,15,19],{'kind':'rectangle'}))
        member['shape'] = dict(kind='annulus',center_xy_mm=[0,0],z_min_mm=1,z_max_mm=1,
                               inner_radius_mm=1,outer_radius_mm=2)
        with self.assertRaises(ValueError):
            _sheet_bounds(member)


class BackgroundIdealGridTests(unittest.TestCase):
    # Independent physical identities and nearest rows for the packaged OA–TOF
    # pair. Neither the GEM exporter nor its sheet parser supplies this oracle.
    SHEETS = (
        ('oa', 'grid1', -14.929186803411028, 43, 170),
        ('oa', 'intermediate2', 41.170813196588995, 71, 282),
        ('oa', 'exit', 278.07081319658903, 189, 756),
        ('tof', 'reflectron_entry_grid', 600.0, 350, 1400),
        ('tof', 'reflectron_midgrid', 720.0, 410, 1640),
    )

    @classmethod
    def setUpClass(cls):
        from msplatform.adapters.comsol.assembly_trace_inputs import compile_comsol_inputs
        from msplatform.inputs.tracing_author import read_trace_author
        from msplatform.particle_release import sample_release

        examples = Path(__file__).resolve().parents[2] / 'src/msplatform/examples'
        cls.physical_path = examples / 'oa_split_tof_native_small_v1.json'
        cls.physical_bytes = cls.physical_path.read_bytes()
        native = read_trace_author(cls.physical_path).to_dict()
        paired = read_trace_author(examples / 'oa_split_tof_comsol_small_v1.json').to_dict()
        for key in ('composition', 'component_requests', 'drive'):
            if native[key] != paired[key]:
                raise AssertionError(f'packaged OA–TOF physical authority differs: {key}')
        instrument = assembly.assemble(native['composition'], {
            key: components.resolve_component(value) for key, value in native['component_requests'].items()})
        cls.snapshot = dict(composition_plan=instrument.composition_plan,
                            components_resolved=instrument.components_resolved,
                            components_source=instrument.components_source)
        workpoints = compile_comsol_inputs(instrument, sample_release(paired['resolved_release']),
            composition=paired['composition'], drive=paired['drive'], physics=paired['physics'],
            numerics=paired['numerics'], release=paired['resolved_release'],
            recording=paired['recording'], species=paired['species'])
        box = workpoints['geometry']['outer_box_mm']
        if box != {'min': [-400, -400, -100], 'max': [400, 400, 920]}:
            raise AssertionError('packaged OA–TOF field box differs')
        cls.domain = dict(frame_id=native['composition']['assembly_frame_id'],
                          minimum_mm=box['min'], maximum_mm=box['max'])
        cls.rows = [dict(instance_id=instance, member_id=member, row_index=coarse)
                    for instance, member, _, coarse, _ in cls.SHEETS]
        cls.fine_rows = [dict(instance_id=instance, member_id=member, row_index=fine)
                         for instance, member, _, _, fine in cls.SHEETS]
        cls.static = workpoints['requests']['off']['group_voltages']

    def render(self, rows=None):
        return render_assembly_background_gem(self.snapshot, domain=self.domain, pitch_mm=2,
            boundary='native_zero_neumann', ideal_surface_rows=self.rows if rows is None else rows,
            group_static_voltages=self.static)

    def test_complete_source_is_preserved_and_disk_corners_are_not_filled(self):
        before = copy.deepcopy(self.snapshot)
        result = self.render()
        self.assertEqual(self.snapshot, before)
        self.assertEqual(self.physical_path.read_bytes(), self.physical_bytes)
        self.assertEqual(result['physical_members'], assembly_geometry_members(self.snapshot))
        self.assertEqual(len(result['physical_members']), 45)
        self.assertTrue(result['same_static_voltage_overlaps'])
        projected = result['ideal_surface_projection']
        self.assertEqual(len(projected), 5)
        self.assertEqual([r['axis'] for r in projected], [2] * 5)
        self.assertEqual([(r['instance_id'], r['member_id'], r['world_coordinate_mm'], r['row_index'])
                          for r in projected], [row[:4] for row in self.SHEETS])
        mapping = {(r['instance_id'], r['electrode_group_id']): r['native_id']
                   for r in result['electrode_mapping']}
        for row in projected:
            self.assertEqual(row['native_id'], mapping[(row['instance_id'], row['electrode_group_id'])])
            self.assertEqual(row['gu_start'][2], row['gu_end'][2])
            self.assertGreater(row['node_count'], 0)
            if row['inclusion']['kind'] == 'disk':
                rectangle_count = (row['gu_end'][0] - row['gu_start'][0] + 1) * (row['gu_end'][1] - row['gu_start'][1] + 1)
                self.assertLess(row['node_count'], rectangle_count)
        self.assertNotEqual(projected[0]['world_coordinate_mm'], projected[0]['projected_coordinate_mm'])
        projected[0]['physical_member']['shape']['center_mm'][2] = 999
        self.assertEqual(self.snapshot, before)

    def test_missing_duplicate_boolean_and_wrong_rows_fail(self):
        for rows in (self.rows[:-1], self.rows + [self.rows[0]],
                     [dict(self.rows[0], row_index=True), *self.rows[1:]],
                     [dict(self.rows[0], row_index=50), *self.rows[1:]],
                     [dict(self.rows[0], native_id=99), *self.rows[1:]]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                self.render(rows)

    def test_field_plan_authenticates_source_and_never_creates_workbench(self):
        from types import SimpleNamespace
        from msplatform.adapters.simion.generic_geometry import compile_assembly_background_geometry
        from msplatform.adapters.simion.native_plans import plan_assembly_background_geometry
        numerics = dict(domain=self.domain,pitch_mm=2,boundary='native_zero_neumann',
                        ideal_surface_rows=self.rows)
        compiled = compile_assembly_background_geometry(SimpleNamespace(**self.snapshot),
            numerics=numerics,group_static_voltages=self.static)
        plan = plan_assembly_background_geometry(compiled,run_directory=(Path.cwd() / 'field-plan-test'))
        self.assertEqual([row['operation_id'] for row in plan.operations],['geometry_background'])
        self.assertEqual(plan.input_copies,())
        self.assertFalse(any(path.endswith(('.iob','.fly2')) for path in plan.declared_outputs))
        spec = next(text for path,text in plan.materializations.items() if path.endswith('_build.lua'))
        self.assertIn('field_constraints',spec)
        self.assertIn('projected_node_mask',spec)
        self.assertIn('static_electrode_voltages',spec)
        forged = copy.deepcopy(compiled)
        forged['rendered']['ideal_surface_projection'][0]['native_id'] = 999
        with self.assertRaisesRegex(ValueError,'differs from canonical'):
            plan_assembly_background_geometry(forged,run_directory=(Path.cwd() / 'field-plan-test'))
        with self.assertRaisesRegex(ValueError,'unique, known and finite'):
            compile_assembly_background_geometry(SimpleNamespace(**self.snapshot),
                numerics=numerics,group_static_voltages=[*self.static,self.static[0]])

    def test_explicit_axis_pitch_keeps_all_solid_groups_and_exact_domain(self):
        from types import SimpleNamespace
        from msplatform.adapters.simion.generic_geometry import compile_assembly_background_geometry
        from msplatform.adapters.simion.native_plans import plan_assembly_background_geometry
        pitch = [4, 4, 0.5]
        rows = self.fine_rows
        numerics = dict(domain=self.domain, pitch_mm=pitch, boundary='native_zero_neumann',
                        ideal_surface_rows=rows)
        compiled = compile_assembly_background_geometry(SimpleNamespace(**self.snapshot),
            numerics=numerics, group_static_voltages=self.static)
        result = compiled['rendered']
        self.assertEqual(result['pitch_mm'], pitch)
        self.assertEqual(result['dimensions'], [201, 201, 2041])
        self.assertEqual([(r['instance_id'], r['member_id'], r['world_coordinate_mm'], r['row_index'])
                          for r in result['ideal_surface_projection']],
                         [(instance, member, z, fine) for instance, member, z, _, fine in self.SHEETS])
        self.assertEqual(result['physical_members'], assembly_geometry_members(self.snapshot))
        self.assertIn('electrostatic,,4,4,0.5,surface=fractional)', result['gem'])
        self.assertEqual(len(result['electrode_mapping']), len({
            (m['instance_id'], m['electrode_group_id']) for m in result['physical_members']}))
        origin = self.domain['minimum_mm']
        represented = set()
        for member in result['physical_members']:
            if member['representation_role'] != 'physical_solid':
                continue
            pose = RigidTransform.from_contract(member['transform'])
            pieces = _pieces(member['shape'], pose, [])
            lower = [min(piece[2][i] for piece in pieces) for i in range(3)]
            upper = [max(piece[3][i] for piece in pieces) for i in range(3)]
            ranges = [range(math.ceil((lower[i]-origin[i])/pitch[i]),
                            math.floor((upper[i]-origin[i])/pitch[i])+1) for i in range(3)]
            found = False
            for gu in itertools.product(*ranges):
                world = [origin[i]+gu[i]*pitch[i] for i in range(3)]
                local = [sum(pose.rotation[i][j]*(world[i]-pose.translation_mm[i])
                             for i in range(3)) for j in range(3)]
                if shape_relation(_gem_shape(member['shape']), local) == 'interior':
                    found = True
                    break
            self.assertTrue(found, member['member_id'])
            represented.add((member['instance_id'], member['electrode_group_id']))
        represented.update((row['instance_id'], row['electrode_group_id'])
                           for row in result['ideal_surface_projection'])
        self.assertEqual(represented, {(row['instance_id'], row['electrode_group_id'])
                                      for row in result['electrode_mapping']})
        plan = plan_assembly_background_geometry(compiled, run_directory=(Path.cwd() / 'field-plan-test'))
        spec = next(text for path, text in plan.materializations.items() if path.endswith('_build.lua'))
        self.assertIn('dx_mm=4', spec)
        self.assertIn('dy_mm=4', spec)
        self.assertIn('dz_mm=0.5', spec)
        self.assertIn('electrode_witness_ids', spec)
        self.assertFalse(any(path.endswith(('.iob', '.fly2')) for path in plan.declared_outputs))

    def test_axis_pitch_rejects_bad_axes_and_does_not_change_collision_grid_api(self):
        from msplatform.adapters.simion.assembly_geometry import render_assembly_gem
        rows = self.fine_rows
        for pitch in ([4, 4], [4, 4, 0], [4, True, 0.5], [4, 4, float('nan')], [4, 4, 0.7], [0.5, 4, 4]):
            with self.subTest(pitch=pitch), self.assertRaises(ValueError):
                render_assembly_background_gem(self.snapshot, domain=self.domain, pitch_mm=pitch,
                    boundary='native_zero_neumann', ideal_surface_rows=rows,
                    group_static_voltages=self.static)
        with self.assertRaisesRegex(ValueError, 'nearest numerical row'):
            render_assembly_background_gem(self.snapshot, domain=self.domain, pitch_mm=[4, 4, 0.5],
                boundary='native_zero_neumann', ideal_surface_rows=self.rows,
                group_static_voltages=self.static)
        with self.assertRaisesRegex(ValueError, 'positive and finite'):
            render_assembly_gem(self.snapshot, domain=self.domain, pitch_mm=[4, 4, 0.5],
                                boundary='native_zero_neumann')

    def test_overlap_requires_current_equal_static_drives(self):
        for static in ([], [dict(row,voltage_v=1) if row['instance_id']=='oa' else row
                            for row in self.static]):
            with self.subTest(static=static), self.assertRaisesRegex(ValueError,'conductor solids overlap'):
                render_assembly_background_gem(self.snapshot,domain=self.domain,pitch_mm=2,
                    boundary='native_zero_neumann',ideal_surface_rows=self.rows,group_static_voltages=static)


if __name__ == '__main__':
    unittest.main()
