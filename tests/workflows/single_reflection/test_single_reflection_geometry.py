"""Current split/generic geometry and direct physical/GEM kernels.

The retired composite compiler's author/default/schema conveniences are not
current APIs. Recorded multi-RF/fine geometry still feeds executable field and
callback tests; this module exercises current compilers and physical kernels.
"""
from __future__ import annotations

import copy
import importlib.util
import math
import unittest
from pathlib import Path
from unittest.mock import patch

from msplatform import assembly, components, examples
from msplatform.backends import simion
from msplatform.adapters.simion.gem_domain import _numerical_box, render_frontend_domain
from msplatform.components.geometry_members import assembly_geometry_members
from msplatform.components.shape_query import query_members
from msplatform.contracts.rigid_transform import RigidTransform, FramedPosition
from tests.workflows.single_reflection.test_support.legacy_fields import load_field_case
from tests.workflows.single_reflection.test_support.legacy_transport import load_transport_case


def current_rf_chain(names=('q_z', 'q_a', 'q_m'), *, reverse=False):
    """Author three real RF providers and explicit source-checked grid witnesses."""
    request = examples.load_example('rf_split_oatof_native_small_v1').component_requests['multipole']
    parts, rows = {}, []
    for index, name in enumerate(names):
        source = copy.deepcopy(request)
        source['design']['geometry_mm']['inscribed_radius_r0'] = 4. + index * .5
        source['design']['drive'].update(dc_amplitude_V_per_group=float(index + 1),
            frequency_Hz=1000000. + index * 100000., phase_rad=.1 * (index + 1))
        parts[name] = components.resolve_component(source)
        rows.append(dict(instance_id=name, project_id='rf_multipole_ion_optics', transform=dict(
            schema_version=1, role='rigid_transform',
            from_frame_id=parts[name].assembly_interface['local_frame_id'], to_frame_id='world',
            rotation=[[1,0,0],[0,1,0],[0,0,1]], translation_mm=[0.,0.,80.6 * index])))
    recipe = dict(schema_version=1, role='assembly_recipe', integration_id='geometry_kernel_test',
        recipe_id='three_independent_rf', assembly_frame_id='world', position_tolerance_mm=1e-6,
        angular_tolerance_rad=1e-6, instances=list(reversed(rows)) if reverse else rows,
        connections=[dict(connection_id='join_' + str(i),
            upstream=dict(instance_id=names[i], port_id='mechanical_exit'),
            downstream=dict(instance_id=names[i+1], port_id='mechanical_entrance'), gap_mm=1.,
            coupling_mode='monolithic_joint_solve') for i in range(len(names)-1)])
    product = assembly.assemble(recipe, parts)
    snapshot = dict(composition_plan=product.composition_plan,
                    components_resolved=product.components_resolved, components_source=product.components_source)
    members = assembly_geometry_members(snapshot)
    representatives = {}
    for member in members:
        representatives.setdefault((member['instance_id'], member['electrode_group_id']), member)
    origin = [-15., -15., -5.]
    witnesses = []
    for (instance, group), member in representatives.items():
        shape = member['shape']
        point = [round(shape['center_xy_mm'][0]), round(shape['center_xy_mm'][1]),
                 round((shape['z_min_mm'] + shape['z_max_mm']) / 2 + member['transform']['translation_mm'][2])]
        if query_members(members, point, frame_id='world') != {'status': 'interior', 'group': (instance, group)}:
            raise AssertionError('author grid witness is not uniquely inside its physical electrode')
        witnesses.append(dict(instance_id=instance, electrode_group_id=group,
                              gu=[int(point[i] - origin[i]) for i in range(3)]))
    numerics = dict(representation='neutral_world_collision',
        domain=dict(frame_id='world', minimum_mm=origin, maximum_mm=[15.,15.,250.]),
        pitch_mm=1., boundary='native_zero_neumann', metal_witnesses=witnesses, void_witnesses=[[0,0,0]])
    return product, members, numerics


def current_split():
    case = examples.load_example('rf_split_oatof_native_small_v1')
    parts = {name: components.resolve_component(request) for name, request in case.component_requests.items()}
    return case, assembly.assemble(case.recipe, parts)


class CurrentAssemblyGeometryTests(unittest.TestCase):
    def test_retired_composite_generator_is_absent(self):
        from msplatform.backends.simion import geometry
        self.assertFalse(hasattr(geometry, 'compile_frontend_geometry'))

    def test_three_rf_generic_geometry_and_distinct_physical_drives(self):
        from msplatform.components.rf_multipole.drive import scientific_multipole_drive
        from msplatform.backends.simion.model import compile_prepared_model, RF_PHYSICS
        product, members, numerics = current_rf_chain()
        original = copy.deepcopy((product, numerics))
        with patch('subprocess.Popen', side_effect=AssertionError('native')), \
             patch.object(Path, 'mkdir', side_effect=AssertionError('write')):
            compiled = simion.compile_geometry(product, numerics=numerics)
        self.assertEqual((product, numerics), original)
        self.assertEqual(compiled.frontend_geometry['role'], 'simion_neutral_world_collision_geometry')
        self.assertEqual((len(members), len(compiled.frontend_geometry['electrode_mapping'])), (96, 24))
        self.assertEqual(compiled.frontend_geometry['dimensions'], [31,31,256])
        self.assertEqual(compiled.frontend_gems['world'].count('pa_define('), 1)
        groups = {name: scientific_multipole_drive(source) for name, source in product.components_resolved.items()}
        drive = dict(groups=groups, clock=dict(clock_epoch_id='geometry_test', authority_sha256='0'*64,
                                             phase_reference_instrument_time_us=0.))
        model = compile_prepared_model(compiled, product.components_resolved, drive=drive, physics=RF_PHYSICS)
        self.assertEqual(len(model.document['native_drive_rows']), 24)
        for index, name in enumerate(('q_z', 'q_a', 'q_m')):
            self.assertEqual({row['frequency_hz'] for row in groups[name].values()}, {1000000. + index*100000.})
            self.assertEqual({abs(row['dc_v']) for row in groups[name].values()}, {float(index+1)})
        self.assertEqual({row['native_targets'][0]['domain'] for row in model.document['native_drive_rows']}, {'world'})

    def test_rename_and_declaration_order_keep_actual_shapes_and_poses(self):
        from msplatform.assembly.geometry_primitives import world_bounds
        first, members, numerics = current_rf_chain()
        second, other, renamed_numerics = current_rf_chain(('first','second','third'), reverse=True)
        left = simion.compile_geometry(first, numerics=numerics)
        right = simion.compile_geometry(second, numerics=renamed_numerics)
        def physical(rows):
            return sorted((repr(row['shape']), tuple(tuple(x) for x in world_bounds(row))) for row in rows)
        self.assertEqual(physical(members), physical(other))
        self.assertEqual(left.frontend_geometry['dimensions'], right.frontend_geometry['dimensions'])
        self.assertEqual(len(left.frontend_geometry['electrode_mapping']), len(right.frontend_geometry['electrode_mapping']))
        self.assertEqual({row['transform']['translation_mm'][2] for row in members}, {0.,80.6,161.2})

    def test_generic_source_identity_witness_and_numeric_refusals(self):
        product, _, numerics = current_rf_chain()
        for mode in ('witness', 'missing', 'pitch', 'boundary'):
            changed = copy.deepcopy(numerics)
            if mode == 'witness': changed['metal_witnesses'][0]['gu'] = [0,0,0]
            elif mode == 'missing': changed['metal_witnesses'].pop()
            elif mode == 'pitch': changed['pitch_mm'] = 0.
            else: changed['boundary'] = 'invented'
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                simion.compile_geometry(product, numerics=changed)
        stale = copy.deepcopy(product)
        stale._components['q_z']._resolved_design['drive']['phase_rad'] += .1
        with self.assertRaises(ValueError):
            simion.compile_geometry(stale, numerics=numerics)

    def test_current_generic_conductor_overlap_is_refused(self):
        product, _, numerics = current_rf_chain()
        recipe = product.composition_plan['recipe']
        recipe['connections'] = []
        recipe['instances'][1]['transform']['translation_mm'] = [0.,0.,0.]
        overlap = assembly.assemble(recipe, product.components)
        message = 'independent conductor solids overlap' if importlib.util.find_spec('cadquery') else 'optional cad-step'
        with self.assertRaisesRegex((ValueError, RuntimeError), message):
            simion.compile_geometry(overlap, numerics=numerics)

    def test_real_split_uses_complete_providers_and_one_cyclic_pose(self):
        case, product = current_split()
        compiled = simion.compile_geometry(product, numerics=case.geometry_numerics)
        self.assertEqual(set(compiled.components_resolved), {'multipole','oa','tof'})
        self.assertEqual(compiled.frontend_geometry['numerical_domains']['parent']['dimensions'],
                         dict(nx=118,ny=76,nz=3201))
        self.assertEqual(len(compiled.downstream_specs), 3)
        pose = next(row['transform'] for row in product.composition_plan['recipe']['instances']
                    if row['instance_id'] == 'multipole')
        transform = RigidTransform.from_contract(pose)
        point = transform.transform_position(FramedPosition(transform.from_frame_id, (2.,3.,5.))).coordinates_mm
        self.assertEqual(point, (pose['translation_mm'][0]+5., pose['translation_mm'][1]+2., pose['translation_mm'][2]+3.))
        self.assertNotIn(' within {', compiled.frontend_gems['parent'])

    def test_split_native_maps_and_current_fine_production_limit_are_explicit(self):
        case, product = current_split()
        original = simion.compile_geometry(product, numerics=case.geometry_numerics)
        for mode in ('missing', 'extra', 'boolean', 'collision', 'capacity', 'fine'):
            changed = case.geometry_numerics
            changed['electrode_group_native_ids'] = copy.deepcopy(original.frontend_geometry['electrode_bindings'])
            mapping = changed['electrode_group_native_ids']['multipole']
            first = next(iter(mapping))
            if mode == 'missing': mapping.pop(first)
            elif mode == 'extra': mapping['invented'] = 999
            elif mode == 'boolean': mapping[first] = True
            elif mode == 'capacity': mapping[first] = 1001
            elif mode == 'collision': mapping[first] = next(iter(changed['electrode_group_native_ids']['oa'].values()))
            else: changed['frontend_domains']['entrance_refinement'] = copy.deepcopy(changed['frontend_domains']['parent'])
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                simion.compile_geometry(product, numerics=changed)

    def test_split_physical_clipping_and_stale_mechanical_plan_are_refused(self):
        case, product = current_split()
        changed = case.geometry_numerics
        changed['frontend_domains']['parent']['pa_bounds_mm']['z_max'] -= .1
        with self.assertRaisesRegex(ValueError, 'omits OA material'):
            simion.compile_geometry(product, numerics=changed)
        plan = product.composition_plan
        plan['recipe']['connections'][0]['gap_mm'] += 1.
        with self.assertRaises(ValueError):
            assembly.Assembly(plan, product.components)


class DirectGeometryKernelTests(unittest.TestCase):
    def test_provider_endcaps_and_real_hole_overrun_are_rendered(self):
        from msplatform.adapters.simion.rf_geometry import render_physical_gem
        recorded = load_field_case('asymmetric_unsegmented')
        source = recorded['providers']['multipole']
        body = render_physical_gem(source, dict(x=.25,y=.1,z=.3),
            electrode_group_native_ids=recorded['geometry']['electrode_bindings']['multipole'])
        self.assertIn('cylinder(0,0,89,20,,0.5)', body)
        self.assertIn('cylinder(0,0,89.3,3.25,,1.1)', body)
        self.assertNotIn('numerical absorber', body)

    def test_downstream_projection_retains_nonzero_axis_and_active_detector_face(self):
        from msplatform.backends.simion.downstream import compile_downstream_specs
        case = examples.load_example('rf_split_oatof_native_small_v1')
        request = case.component_requests['tof']
        request['design']['coordinate_convention'].update(reflectron_axis=[7.,-9.], detector_x=81.)
        request['design']['geometry_mm']['detector_z'] = 12.5
        source = components.resolve_component(request).resolved_design
        numerics = case.geometry_numerics
        marker = numerics['detector_marker']
        marker['active_plane_z_mm'] = 12.5
        source.update(simion_geometry_build=numerics['geometry_build'], simion_detector_marker=marker)
        specs = {row['role']: row for row in compile_downstream_specs(source, split=True)}
        tube, mirror, detector = (specs[name]['native_instance'] for name in ('flight_tube','reflectron','detector'))
        self.assertEqual((tube['x_mm'],tube['y_mm'],tube['az_deg']), (7.,-9.,-90.))
        self.assertEqual((mirror['x_mm'],mirror['y_mm'],mirror['az_deg']), (7.,-9.,-90.))
        self.assertEqual(mirror['z_mm'], source['geometry_mm']['L_flight'])
        self.assertEqual((detector['x_mm'],detector['y_mm']), (40.,-41.))
        self.assertEqual((detector['nx'],detector['ny'],detector['nz']), (165,165,126))
        self.assertEqual((detector['physical_back_cells'],detector['physical_front_cells']), (105,20))
        face = detector['z_mm'] + detector['physical_back_cells'] * marker['cell_z_mm']
        # One binary64 rounding unit covers the grid-to-world arithmetic here.
        self.assertLessEqual(abs(face - 12.5), math.ulp(12.5))
        self.assertEqual(specs['detector']['physical_detector']['height_mm'], 1.)

    def test_multi_rf_body_is_rendered_once_and_reused_in_fine_domains(self):
        from msplatform.backends.simion.geometry import render_frontend_body
        from msplatform.backends.simion.frontend import frontend_electrode_maps
        product, _, _ = current_rf_chain()
        sources = product.components_resolved
        multipoles = []
        for i, source in enumerate(sources.values()):
            from msplatform.components.rf_multipole.electrode_topology import build_electrode_topology
            mapping = {row['electrode_group_id']: 100+i*100+j for j,row in enumerate(build_electrode_topology(source))}
            multipoles.append((source, (-500.+i*100.,0.,0.), mapping))
        recorded = load_transport_case('iob_octupole')['geometry']
        _, oa = frontend_electrode_maps(recorded)
        module = 'msplatform.backends.simion.geometry'
        from msplatform.adapters.simion.rf_geometry import render_physical_gem
        with patch(module+'.render_physical_gem', wraps=render_physical_gem) as renderer:
            body = render_frontend_body(multipoles, accelerator_projection=recorded['accelerator_projection'],
                cell_mm_xyz=dict(x=.3,y=.25,z=.1), accelerator_electrodes=oa,
                render_intermediate2_sheet=True, scientific_groups=True)
        self.assertEqual(renderer.call_count, 3)
        self.assertEqual(body.count(',1,90,90,0) {'), 3)
        with patch(module+'.render_physical_gem', side_effect=AssertionError('rerender')), \
             patch(module+'.render_accelerator_local_geometry', side_effect=AssertionError('rerender')):
            parent = render_frontend_domain(body, dimensions=dict(nx=101,ny=81,nz=61),
                cell_mm_xyz=dict(x=.3,y=.25,z=.1), pa_origin_mm=dict(x=-600.,y=-80.,z=-40.))
            fine = render_frontend_domain(body, dimensions=dict(nx=101,ny=81,nz=61),
                cell_mm_xyz=dict(x=.15,y=.125,z=.05), pa_origin_mm=dict(x=-130.,y=-5.,z=-345.))
        self.assertEqual(parent.splitlines()[3:], fine.splitlines()[3:])
        self.assertIn('locate(130,5,345) {', fine)

    def test_zero_thickness_and_hole_operators_survive_domain_wrapping(self):
        body = '\n'.join(['e(1) { fill { within { cylinder(0,0,1,2,,1) }',
            ' notin { cylinder(0,0,1,1,,1) }', ' notin_inside { cylinder(0,0,1,.5,,1) }',
            ' notin_inside_or_on { cylinder(0,0,1,.25,,1) } } }',
            'e(2) { fill { within_inside { box3d(0,0,0,1,1,1) } } }',
            'e(3) { fill { within_inside_or_on { box3d(0,0,0,1,1,1) } } }'])
        domain = dict(dimensions=dict(nx=7,ny=7,nz=7), cell_mm_xyz=dict(x=.5,y=1.,z=.05),
                      pa_origin_mm=dict(x=0.,y=0.,z=0.))
        gem = render_frontend_domain(body, **domain)
        self.assertNotIn(' within {', gem)
        for line in body.splitlines()[1:]: self.assertIn(line, gem)
        self.assertEqual(render_frontend_domain('\n'.join(gem.splitlines()[3:-1]), **domain), gem)

    def test_numerical_box_keeps_independent_anisotropic_grid_counts(self):
        bounds = dict(x_min=-5.,x_max=5.,y_min=-4.,y_max=4.,z_min=-3.,z_max=3.)
        cells = dict(x=.5,y=.25,z=.1)
        _, dimensions = _numerical_box(bounds, cells)
        self.assertEqual(dimensions, dict(nx=21,ny=33,nz=61))
        for value in (5.01, float('inf'), float('nan'), -5.):
            with self.subTest(value=value), self.assertRaises(ValueError):
                _numerical_box(dict(bounds,x_max=value), cells)

    def test_fine_window_checks_actual_wall_slab_and_guard_coverage(self):
        from msplatform.backends.simion.geometry import _require_domain_contains
        accelerator = dict(shield_outer_width_mm=20.,axis_x_mm=0.,axis_y_mm=0.,
            shield_back_z_mm=-10.,grid2_z_mm=20.,shield_wall_mm=2.)
        opening = dict(center_mm=[-10.,3.,4.],width_mm=4.,height_mm=6.)
        box = dict(x_min=-10.,x_max=-8.,y_min=1.,y_max=5.,z_min=1.,z_max=7.)
        _require_domain_contains(box, [], accelerator, entrance_opening=opening)
        with self.assertRaisesRegex(ValueError, 'clip a provider physical envelope'):
            _require_domain_contains(box, [], accelerator)
        for key, shift in (('x_min',.1),('x_max',-.1),('y_min',.1),('y_max',-.1),('z_min',.1),('z_max',-.1)):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, 'clip a provider physical envelope'):
                _require_domain_contains(dict(box, **{key:box[key]+shift}), [], accelerator, entrance_opening=opening)
        fine = load_transport_case('program_octupole_fine')['geometry']['numerical_domains']['entrance_refinement']
        self.assertTrue(all(fine['bounds_mm'][a+'_min'] < fine['active_bounds_mm'][a+'_min'] <
                            fine['active_bounds_mm'][a+'_max'] < fine['bounds_mm'][a+'_max'] for a in 'xyz'))
        self.assertTrue(math.isfinite(fine['cell_mm_xyz']['z']))


if __name__ == '__main__':
    unittest.main()
