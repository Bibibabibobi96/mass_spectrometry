"""Pure field calculations on recorded private geometry; no public compiler claim."""
from __future__ import annotations

import copy
import json
import math
from pathlib import Path
import tempfile
import unittest

from msplatform.backends.simion.fields import prepare_field_design, POLICY
from msplatform.backends.simion.rf_finite_geometry import physical_electrode_view
from msplatform.backends.simion.frontend import native_frontend_instances
from msplatform.contracts.rigid_transform import FramedPosition, RigidTransform, relative_transform
from tests.workflows.single_reflection.test_support.legacy_fields import load_field_case


class SingleReflectionFieldsTests(unittest.TestCase):
    def prepared(self, directory, project='octupole'):
        recorded = load_field_case(project)
        multipole = 'multipole'
        upstream, oatof = recorded['providers'][multipole], recorded['oatof']
        geometry = recorded['geometry']
        options = dict(numerical_domains=recorded['numerical_domains'])
        numerics = dict(boundary_policy='native_zero_neumann', rf_reference_voltage_v=10000.,
                        frontend_domains=options['numerical_domains'])
        design = prepare_field_design({multipole:upstream}, oatof, geometry,
            variant_id='three_zone_square',pulse_voltage_policy_id=POLICY,**numerics)
        return multipole, upstream, oatof, geometry, numerics, json.loads(json.dumps(design))

    def test_two_zone_geometry_is_not_claimed_as_a_supported_native_field_driver(self):
        with self.assertRaisesRegex(ValueError,'field/drive execution supports only three_zone_square'):
            prepare_field_design(None,{}, {},variant_id='two_zone_square',pulse_voltage_policy_id=POLICY,
                boundary_policy='native_zero_neumann',frontend_domains={})
    def test_box_intersection_distinguishes_absent_metal_and_unrepresented_metal(self):
        from msplatform.backends.simion.physical_samples import box_sample
        box = dict(x_min_mm=-2.,x_max_mm=2.,y_min_mm=-2.,y_max_mm=2.,z_min_mm=.2,z_max_mm=.3)
        kwargs = dict(rotation=[[1,0,0],[0,1,0],[0,0,1]], translation=[0.,0.,0.],
                      origin=dict(x=-3.,y=-3.,z=0.),pitch=dict(x=1.,y=1.,z=1.),dimensions=dict(nx=7,ny=7,nz=3))
        bounds = dict(x_min=-3.,x_max=3.,y_min=-3.,y_max=3.,z_min=1.,z_max=2.)
        self.assertIsNone(box_sample(box,None,**kwargs,local_bounds_mm=bounds))
        bounds.update(z_min=0.,z_max=1.)
        with self.assertRaisesRegex(ValueError,'strictly inside'):
            box_sample(box,None,**kwargs,local_bounds_mm=bounds)
    def test_narrow_box_intersection_samples_present_metal_and_skips_absent_axes(self):
        from msplatform.backends.simion.physical_samples import box_sample
        box = dict(x_min_mm=-4.,x_max_mm=4.,y_min_mm=-4.,y_max_mm=4.,z_min_mm=-1.,z_max_mm=1.)
        hole = dict(x_min_mm=-2.,x_max_mm=2.,y_min_mm=-2.,y_max_mm=2.,z_min_mm=-2.,z_max_mm=2.)
        bounds = dict(x_min=-4.,x_max=-2.5,y_min=-1.,y_max=1.,z_min=-1.,z_max=1.)
        kwargs = dict(rotation=[[1,0,0],[0,1,0],[0,0,1]],translation=[0.,0.,0.],
            origin=dict(x=-4.,y=-4.,z=-2.),pitch=dict(x=.5,y=.5,z=.5),dimensions=dict(nx=17,ny=17,nz=9))
        gu = box_sample(box,hole,**kwargs,local_bounds_mm=bounds)
        self.assertLess(-4.+gu[0]*.5,-2.)
        self.assertIsNone(box_sample(box,hole,**kwargs,local_bounds_mm=dict(bounds,x_min=5.,x_max=6.)))
        self.assertIsNone(box_sample(box,hole,**kwargs,local_bounds_mm=dict(bounds,y_min=5.,y_max=6.)))
        self.assertIsNone(box_sample(box,hole,**kwargs,local_bounds_mm=dict(bounds,x_min=-1.,x_max=1.)))
        # There is real metal here, but neither neighboring grid node belongs
        # to this numerical intersection. A guard node must not substitute.
        with self.assertRaisesRegex(ValueError,'local numerical bounds'):
            box_sample(box,None,**kwargs,local_bounds_mm=dict(bounds,x_min=.2,x_max=.3))

    def test_plan5_actual_fields_preserve_native_tables_samples_and_relabel_physics(self):
        controls = dict(variant_id='three_zone_square', pulse_voltage_policy_id=POLICY,
            boundary_policy='native_zero_neumann', frontend_domains={'parent':{'refine_convergence_v':
                dict(carrier_off=.1,rf_reference=.2,pulse_delta=.3)}}, rf_reference_voltage_v=10000.)
        for label in ('asymmetric_unsegmented', 'asymmetric_octupole', 'asymmetric_shell'):
            with self.subTest(case=label):
                recorded, changed = load_field_case(label), load_field_case(label + '_relabelled')
                source = recorded['providers']['multipole']
                original_source = copy.deepcopy(source)
                geometry, remapped_geometry = recorded['geometry'], changed['geometry']
                design = prepare_field_design(recorded['providers'], recorded['oatof'], geometry, **controls)
                remapped = prepare_field_design(changed['providers'], changed['oatof'], remapped_geometry, **controls)
                relabel = {native: remapped_geometry['electrode_bindings'][instance][group]
                    for instance, mapping in geometry['electrode_bindings'].items() for group, native in mapping.items()}
                for before, after in zip(design['working_points'], remapped['working_points'], strict=True):
                    self.assertEqual(after['electrode_voltages_v'],
                        {str(relabel[int(native)]):value for native,value in before['electrode_voltages_v'].items()})
                self.assertEqual([(row['gu'],relabel[row['electrode_id']]) for row in design['domains'][0]['physical_samples']],
                                 [(row['gu'],row['electrode_id']) for row in remapped['domains'][0]['physical_samples']])
                self.assertEqual(source, original_source)
    def test_plan5_two_actual_instances_and_local_scope_keep_complete_group_samples(self):
        for local in (False, True):
            with self.subTest(local=local):
                recorded = load_field_case('two_mixed_local' if local else 'two_mixed')
                selected, oatof, geometry = recorded['providers'], recorded['oatof'], recorded['geometry']
                before = copy.deepcopy(geometry)
                controls = dict(variant_id='three_zone_square',pulse_voltage_policy_id=POLICY,
                    boundary_policy='native_zero_neumann',frontend_domains={'parent':{'refine_convergence_v':
                        dict(carrier_off=.1,pulse_delta=.3, **({} if local else dict(rf_reference=.2)))}})
                if not local: controls['rf_reference_voltage_v'] = 10000.
                design = prepare_field_design(selected, oatof, geometry, **controls)
                expected = 25 + sum(len(s['segmentation']['segmented_rod_array']['electrodes'])+
                                   len(s['geometry_mm']['enclosure_layout']['bodies']) for s in selected.values())
                self.assertEqual(len(design['domains'][0]['physical_samples']), expected)
                self.assertEqual([row['kind'] for row in design['working_points']],
                                 ['carrier_off',*(['rf_reference']*len(selected)),'pulse_delta'])
                self.assertEqual(geometry, before)
                wrong = copy.deepcopy(geometry)
                wrong['frontend_field_domain']['members'][0]['member_refs'].pop()
                with self.assertRaises(ValueError): prepare_field_design(selected, oatof, wrong, **controls)
    def test_local_oatof_uses_only_real_oa_metal_and_provider_voltages_without_rf_model(self):
        results = []
        for local in (False, True):
            with self.subTest(local=local):
                recorded = load_field_case('local_oa' if local else 'local_full')
                providers, oatof, geometry = recorded['providers'], recorded['oatof'], recorded['geometry']
                options = dict(numerical_domains=recorded['numerical_domains'])
                options['numerical_domains']['parent']['refine_convergence_v'] = dict(carrier_off=.1,pulse_delta=.3,
                    **({} if local else dict(rf_reference=.2)))
                numerics = dict(boundary_policy='native_zero_neumann',frontend_domains=options['numerical_domains'])
                if not local: numerics['rf_reference_voltage_v'] = 10000.
                design = prepare_field_design(providers, oatof, geometry,
                    variant_id='three_zone_square',pulse_voltage_policy_id=POLICY,**numerics)
                design = json.loads(json.dumps(design))
                self.assertNotIn('accelerator_electrodes', geometry)
                self.assertNotIn('multipole_electrode_ids', geometry)
                self.assertEqual(set(geometry['electrode_bindings']),
                                 set(geometry['composition_plan']['scope']['instance_ids']))
                if local:
                    self.assertEqual(design['scope'], 'accelerator_domain_only')
                    self.assertNotIn('rf_reference_voltage_v', design)
                    self.assertNotIn('pa_plus_solution_model', geometry)
                    self.assertNotIn('multipole_electrode_ids', geometry)
                    self.assertEqual([p['kind'] for p in design['working_points']], ['carrier_off','pulse_delta'])
                    self.assertEqual(len(design['domains'][0]['physical_samples']),25)
                    native_ids = set(geometry['electrode_bindings'][native_frontend_instances(geometry['composition_plan'])[1]].values())
                    self.assertEqual({s['electrode_id'] for s in design['domains'][0]['physical_samples']}, native_ids)
                    self.assertFalse(any(s['kind']=='rod' for s in design['domains'][0]['physical_samples']))
                    off, pulse = [p['electrode_voltages_v'] for p in design['working_points']]
                    self.assertEqual(set(off),{str(i) for i in native_ids})
                    self.assertTrue(all(v==0. for v in off.values()))
                    self.assertEqual(pulse,design['accelerator_voltage_states']['operating_voltages_v'])
                    # OA-only scope has no multipole provider or RF response authority.
                    repeated = prepare_field_design({},oatof,geometry,
                        variant_id='three_zone_square',pulse_voltage_policy_id=POLICY,**numerics)
                    self.assertEqual(repeated['working_points'],design['working_points'])
                results.append(design)
        full, local = results
        local_ids = {row['electrode_id'] for row in local['domains'][0]['physical_samples']}
        self.assertEqual(local['domains'][0]['physical_samples'],[
            row for row in full['domains'][0]['physical_samples'] if row['electrode_id'] in local_ids])
        self.assertEqual(local['accelerator_voltage_states']['operating_voltages_v'],
                         {k:v for k,v in full['accelerator_voltage_states']['operating_voltages_v'].items() if int(k) in local_ids})
    def test_entrance_samples_actual_ring_intersection_not_parent_representative(self):
        recorded = load_field_case('entrance_full')
        projection = recorded['geometry']['accelerator_projection']
        ring_z = projection['ring_z_mm'][1]
        lower = ring_z-projection['ring_thickness_mm']/2
        fine = recorded['numerical_domains']['entrance_refinement']
        pitch, origin = fine['cell_mm_xyz']['z'], fine['pa_bounds_mm']['z_min']
        expected_upper = origin+(math.floor((lower-origin)/pitch)+4)*pitch
        recorded = load_field_case('entrance_ring_slice')
        source, oatof, geometry = recorded['providers']['multipole'], recorded['oatof'], recorded['geometry']
        options = dict(numerical_domains=recorded['numerical_domains'])
        self.assertEqual(options['numerical_domains']['entrance_refinement']['pa_bounds_mm']['z_max'], expected_upper)
        self.assertLess(expected_upper, ring_z)
        for domain in options['numerical_domains'].values():
            domain['refine_convergence_v'] = dict(carrier_off=.1,rf_reference=.2,pulse_delta=.3)
        design = prepare_field_design({'multipole':source}, oatof, geometry,
            variant_id='three_zone_square',pulse_voltage_policy_id=POLICY,
            boundary_policy='native_zero_neumann',frontend_domains=options['numerical_domains'],
            rf_reference_voltage_v=10000.)
        parent, local = design['domains']
        for label in ('accelerator_ring_2','accelerator_shield'):
            original = next(s for s in parent['physical_samples'] if s['label']==label)
            sample = next(s for s in local['physical_samples'] if s['label']==label)
            original_z = parent['instance_origin_mm']['z']+original['gu'][2]*parent['cell_mm_xyz']['z']
            sample_z = local['instance_origin_mm']['z']+sample['gu'][2]*local['cell_mm_xyz']['z']
            self.assertGreater(original_z, local['bounds_mm']['z_max'])
            self.assertLessEqual(sample_z, local['bounds_mm']['z_max'])
            if label == 'accelerator_ring_2':
                self.assertGreater(sample_z, lower)
                self.assertLess(sample_z, ring_z+projection['ring_thickness_mm']/2)
        self.assertNotIn('accelerator_ring_3', {s['label'] for s in local['physical_samples']})
        self.assertEqual(len([s for s in local['physical_samples'] if s['kind']=='rod']), 32)
    def test_four_six_eight_provider_preparation_and_invalid_pieces(self):
        for project, rod_count in [('quadrupole', 4), ('hexapole', 6), ('octupole', 8)]:
            source = load_field_case(project)['providers']['multipole']
            with self.subTest(project=project):
                _, _, oatof, geometry, numerics, design = self.prepared(None, project=project)
                self.assertEqual(len(design['domains'][0]['physical_samples']), 4 * rod_count + 25)
                rod_samples = [row for row in design['domains'][0]['physical_samples'] if row['kind'] == 'rod']
                self.assertEqual(len(rod_samples), 4 * rod_count)
                self.assertEqual(len(design['working_points'][0]['electrode_voltages_v']), 8 + 25)
            for change in ('missing', 'duplicate', 'wrong_group'):
                invalid = copy.deepcopy(source)
                pieces = invalid['segmentation']['segmented_rod_array']['electrodes']
                if change == 'missing': pieces.pop()
                elif change == 'duplicate': pieces[-1] = copy.deepcopy(pieces[0])
                else: pieces[0]['electrode_group'] = 2
                with self.subTest(project=project, change=change), self.assertRaises((ValueError, KeyError)):
                    prepare_field_design({'multipole': invalid}, oatof, geometry,
                        variant_id='three_zone_square', pulse_voltage_policy_id=POLICY, **numerics)
    def test_two_and_three_provider_dc_and_rf_tables_are_independent(self):
        for count in (2, 3):
            recorded = load_field_case('mixed_shell_' + str(count))
            names = [f'mp_{index}' for index in range(count)]
            providers, oatof, geometry = recorded['providers'], recorded['oatof'], recorded['geometry']
            sources = [providers[name] for name in names]
            design = prepare_field_design(providers, oatof, geometry,
                variant_id='three_zone_square', pulse_voltage_policy_id=POLICY,
                boundary_policy='native_zero_neumann', frontend_domains={
                    'parent': {'refine_convergence_v': {'carrier_off': .1, 'rf_reference': .1, 'pulse_delta': .1}}},
                rf_reference_voltage_v=10000.)
            self.assertEqual([point['kind'] for point in design['working_points']],
                             ['carrier_off', *(['rf_reference'] * count), 'pulse_delta'])
            self.assertEqual([point['working_point_id'] for point in design['working_points'][1:-1]],
                             [f'rf_reference_{index:02d}' for index in range(1, count + 1)])
            carrier = design['working_points'][0]['electrode_voltages_v']
            domain = design['domains'][0]
            poses = {row['instance_id']: RigidTransform.from_contract(row['transform'])
                     for row in geometry['composition_plan']['recipe']['instances']}
            downstream = native_frontend_instances(geometry['composition_plan'])[1]
            for name, source in zip(names, sources[:count], strict=True):
                inverse = relative_transform(poses[name], poses[downstream]).inverse()
                mapping = geometry['electrode_bindings'][name]
                static = [row for row in physical_electrode_view(source) if row['voltage_source']['kind'] == 'static']
                if not static:
                    self.assertEqual(source['geometry_mm']['enclosure_layout']['bodies'], [])
                for native in static:
                    eid = mapping[native['scientific_id']]
                    for body in source['geometry_mm']['enclosure_layout']['bodies']:
                        sample = next(row for row in domain['physical_samples']
                                      if row['label'] == f'{body["role"]}_e{eid}')
                        xyz = tuple(domain['instance_origin_mm'][axis] + gu * domain['cell_mm_xyz'][axis]
                                    for axis, gu in zip('xyz', sample['gu'], strict=True))
                        local = inverse.transform_position(FramedPosition(inverse.from_frame_id, xyz)).coordinates_mm
                        self.assertGreaterEqual(math.hypot(*local[:2]), body['inner_radius_mm'])
                        self.assertLessEqual(math.hypot(*local[:2]), body['outer_radius_mm'])
                        self.assertGreaterEqual(local[2], body['z_min_mm'])
                        self.assertLessEqual(local[2], body['z_max_mm'])
            for ordinal, point in enumerate(design['working_points'][1:-1]):
                active = {key for key, value in point['electrode_voltages_v'].items() if value}
                provider_ids = {str(value) for value in geometry['electrode_bindings'][names[ordinal]].values()}
                self.assertTrue(active <= provider_ids)
                self.assertTrue(active)
                self.assertTrue(all(carrier[key] == point['electrode_voltages_v'][key] == 0. or key in active
                                    for key in carrier if key not in provider_ids))
    def test_narrow_fine_fields_sample_actual_entry_wall_and_all_multipole_groups(self):
        for count in (2,3):
            with self.subTest(count=count):
                recorded = load_field_case('narrow_fine_' + str(count))
                names = [f'mp_{i}' for i in range(count)]
                providers, oatof, geometry = recorded['providers'], recorded['oatof'], recorded['geometry']
                convergence = dict(carrier_off=.1,rf_reference=.1,pulse_delta=.1)
                design = prepare_field_design(providers,oatof,geometry,variant_id='three_zone_square',
                    pulse_voltage_policy_id=POLICY,boundary_policy='native_zero_neumann',
                    frontend_domains={name:dict(refine_convergence_v=convergence) for name in geometry['numerical_domains']},
                    rf_reference_voltage_v=10000.)
                parent, local = design['domains']
                shield = next(s for s in local['physical_samples'] if s['label']=='accelerator_shield')
                world_x = local['instance_origin_mm']['x']+shield['gu'][0]*local['cell_mm_xyz']['x']
                self.assertLess(world_x,geometry['accelerator_projection']['axis_x_mm'])
                mp_ids = {eid for name in names for eid in geometry['electrode_bindings'][name].values()}
                self.assertTrue(mp_ids <= {s['electrode_id'] for s in local['physical_samples']})
                self.assertGreater(len(parent['physical_samples']),len(local['physical_samples']))
    def test_three_quadrupoles_have_three_disjoint_rf_responses_and_real_dc(self):
        recorded = load_field_case('three_quadrupoles')
        providers, oatof, geometry = recorded['providers'], recorded['oatof'], recorded['geometry']
        names = ['q1', 'q2', 'q3']
        design = prepare_field_design(providers, oatof, geometry,
            variant_id='three_zone_square', pulse_voltage_policy_id=POLICY, boundary_policy='native_zero_neumann',
            frontend_domains={'parent': {'refine_convergence_v': {'carrier_off': .1, 'rf_reference': .1, 'pulse_delta': .1}}}, rf_reference_voltage_v=10000.)
        carrier, *responses, pulse = design['working_points']
        self.assertEqual([point['working_point_id'] for point in responses], ['rf_reference_01','rf_reference_02','rf_reference_03'])
        for index, point in enumerate(responses):
            provider = {str(value) for value in geometry['electrode_bindings'][names[index]].values()}
            active = {key for key, value in point['electrode_voltages_v'].items() if value}
            self.assertTrue(active <= provider)
            dc = float(index + 1)
            self.assertTrue({dc, -dc} <= {carrier['electrode_voltages_v'][key] for key in provider})
        self.assertTrue(all(value == 0. for key, value in pulse['electrode_voltages_v'].items() if int(key) < 100))
    def test_actual_32_pieces_and_only_declared_electrical_groups_and_provider_voltages(self):
        with tempfile.TemporaryDirectory() as directory:
            multipole, upstream, _, geometry, numerics, design = self.prepared(Path(directory))
            self.assertEqual(design['schema_version'], 3)
            self.assertEqual(design['domains'][0]['boundary_policy'], 'native_zero_neumann')
            self.assertEqual(design['rf_reference_voltage_v'], numerics['rf_reference_voltage_v'])
            for obsolete in ('samples', 'mode_states_v', 'pa_plus_solution_model', 'refine_policy'):
                self.assertNotIn(obsolete, design)
            physical = design['domains'][0]['physical_samples']
            self.assertTrue(all('anchor_modes' not in row for row in physical))
            self.assertEqual({row['label'] for row in physical if row['kind'] == 'ideal_sheet'},
                             {'grid1_metal', 'intermediate2_metal', 'grid2_metal'})
            self.assertEqual([row['label'] for row in physical if row['kind'] == 'endpoint'], ['repeller_metal'])
            rods = [row for row in physical if row['kind'] == 'rod']
            self.assertEqual(len(rods), 32)
            self.assertEqual({(r['segment_id'], r['parent_rod_id']) for r in rods},
                             {(s, r) for s in range(1, 5) for r in range(1, 9)})
            expected_ids = {value for mapping in geometry['electrode_bindings'].values() for entry in mapping.values() for value in (entry if isinstance(entry, list) else [entry])}
            self.assertEqual({r['electrode_id'] for r in physical}, expected_ids)
            self.assertEqual(len(physical), 32 + 25)
            self.assertEqual([p['kind'] for p in design['working_points']],
                             ['carrier_off', 'rf_reference', 'pulse_delta'])
            for point in design['working_points']:
                values = point['electrode_voltages_v']
                self.assertEqual(set(values), {str(i) for i in expected_ids})
                self.assertEqual(values[str(geometry['electrode_bindings'][native_frontend_instances(geometry['composition_plan'])[1]]['common_ground'])], 0.)
                self.assertNotIn('refine_convergence_v', point)
                self.assertEqual(design['domains'][0]['refine_convergence_v'], numerics['frontend_domains']['parent']['refine_convergence_v'])
            off, rf, pulse = [p['electrode_voltages_v'] for p in design['working_points']]
            multipole_ids = {str(value) for value in geometry['electrode_bindings'][multipole].values()}
            native_rf_ids = list(geometry['electrode_bindings'][multipole].values())
            self.assertEqual([rf[str(i)] for i in native_rf_ids], [10000., -10000.] * 4)
            self.assertTrue(all(value == 0. for key, value in rf.items() if key not in multipole_ids))
            pieces = upstream['segmentation']['segmented_rod_array']['electrodes']
            for piece in pieces:
                group = f"segment_{piece['segment_id']:04d}_rf_group_{piece['electrode_group']}"
                native_id = geometry['electrode_bindings'][multipole][group]
                sign = 1 if piece['electrode_group'] == 1 else -1
                self.assertEqual(off[str(native_id)], piece['common_mode_V']
                                 + sign * upstream['drive']['dc_amplitude_V_per_group'])
            self.assertTrue(all(value == 0. for key, value in off.items() if key not in multipole_ids))
            self.assertTrue(all(pulse[str(i)] == 0 for i in geometry['electrode_bindings'][multipole].values()))
            for eid, value in design['accelerator_voltage_states']['operating_voltages_v'].items():
                self.assertAlmostEqual(pulse[eid], value, places=9)
    def test_reference_scale_changes_only_rf_field_not_provider_or_actual_dc(self):
        with tempfile.TemporaryDirectory() as directory:
            multipole, upstream, oatof, geometry, numerics, _ = self.prepared(Path(directory))
            for row in upstream['segmentation']['segmented_rod_array']['electrodes']:
                row['common_mode_V'] = 3.
            upstream['drive']['dc_amplitude_V_per_group'] = 2.
            original = copy.deepcopy(upstream)
            results = [prepare_field_design({multipole: upstream}, oatof, geometry, variant_id='three_zone_square',
                       pulse_voltage_policy_id=POLICY, **{**numerics, 'rf_reference_voltage_v': reference})
                       for reference in (10000., 250.)]
            self.assertEqual(upstream, original)
            self.assertEqual(results[0]['domains'][0]['physical_samples'], results[1]['domains'][0]['physical_samples'])
            for index in (0, 2):
                self.assertEqual(results[0]['working_points'][index], results[1]['working_points'][index])
            native_rf_ids = list(geometry['electrode_bindings'][multipole].values())
            self.assertEqual([results[0]['working_points'][0]['electrode_voltages_v'][str(i)]
                              for i in native_rf_ids], [5., 1.] * 4)
            for eid, value in results[0]['working_points'][1]['electrode_voltages_v'].items():
                self.assertEqual(value / 40, results[1]['working_points'][1]['electrode_voltages_v'][eid])
    def test_missing_duplicate_wrong_group_and_non_node_sheet_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            multipole, upstream, oatof, geometry, numerics, _ = self.prepared(Path(directory))
            for change in ('missing', 'duplicate', 'wrong_group', 'sheet'):
                u, g = copy.deepcopy(upstream), copy.deepcopy(geometry)
                rods = u['segmentation']['segmented_rod_array']['electrodes']
                if change == 'missing': rods.pop()
                elif change == 'duplicate': rods[-1] = copy.deepcopy(rods[0])
                elif change == 'wrong_group': rods[0]['electrode_group'] = 2
                else: g['numerical_domains']['parent']['instance_origin_mm']['z'] += .025
                with self.subTest(change=change), self.assertRaises((ValueError, KeyError)):
                    prepare_field_design({multipole: u}, oatof, g, variant_id='three_zone_square',
                                         pulse_voltage_policy_id=POLICY, **numerics)
    def test_instance_binding_missing_wrong_instance_collision_and_wrong_group_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            multipole, upstream, oatof, geometry, numerics, _ = self.prepared(Path(directory))
            edge = geometry['composition_plan']['recipe']['connections'][0]
            first, second = edge['upstream']['instance_id'], edge['downstream']['instance_id']
            original = copy.deepcopy(geometry)
            for change in ('missing_instance', 'unknown_instance', 'swapped_instances', 'duplicate_native',
                           'missing_native', 'missing_role', 'collision', 'wrong_group'):
                g = copy.deepcopy(geometry)
                bindings = g['electrode_bindings']
                if change == 'missing_instance': del bindings[first]
                elif change == 'unknown_instance': bindings['unselected'] = bindings.pop(first)
                elif change == 'swapped_instances': bindings[first], bindings[second] = bindings[second], bindings[first]
                elif change == 'duplicate_native':
                    first_group, second_group = list(bindings[first])[:2]
                    bindings[first][second_group] = bindings[first][first_group]
                elif change == 'missing_native': bindings[first].pop(next(iter(bindings[first])))
                elif change == 'missing_role': del bindings[second]['accelerator_repeller']
                elif change == 'collision': bindings[second]['common_ground'] = bindings[second]['accelerator_repeller']
                else:
                    first_group, second_group = list(bindings[first])[:2]
                    bindings[first][first_group], bindings[first][second_group] = bindings[first][second_group], bindings[first][first_group]
                with self.subTest(change=change), self.assertRaises(ValueError):
                    prepare_field_design({multipole:upstream}, oatof, g, variant_id='three_zone_square',
                                         pulse_voltage_policy_id=POLICY, **numerics)
            self.assertEqual(geometry, original)
    def test_invalid_numeric_values_rejected_by_pure_field_boundary(self):
        with tempfile.TemporaryDirectory() as directory:
            multipole, upstream, oatof, geometry, numerics, _ = self.prepared(Path(directory))
            for target in ('rf_reference_voltage_v', 'carrier_off', 'rf_reference', 'pulse_delta'):
                for value in (0, -1, True, float('inf'), float('nan'), '0.1'):
                    bad = copy.deepcopy(numerics)
                    if target == 'rf_reference_voltage_v': bad[target] = value
                    else: bad['frontend_domains']['parent']['refine_convergence_v'][target] = value
                    with self.subTest(target=target, value=value), self.assertRaisesRegex(ValueError, 'finite and positive'):
                        prepare_field_design({multipole: upstream}, oatof, geometry, variant_id='three_zone_square',
                                             pulse_voltage_policy_id=POLICY, **bad)
    def test_only_whole_author_held_off_omits_pulse_and_preserves_two_three_rf_members(self):
        for count in (2, 3):
            recorded = load_field_case('held_multi_' + str(count))
            providers, oatof, geometry = recorded['providers'], recorded['oatof'], recorded['geometry']
            options = dict(variant_id='three_zone_square', pulse_voltage_policy_id=POLICY,
                boundary_policy='native_zero_neumann', frontend_domains={'parent': {'refine_convergence_v':
                    {'carrier_off': .1, 'rf_reference': .2, 'pulse_delta': .3}}}, rf_reference_voltage_v=10000.)
            complete = prepare_field_design(providers, oatof, geometry, **options)
            for author in (None, {'pulse': {'mode': 'timed'}}, {'pulse': {'mode': 'discover'}}, {'pulse': {'mode': 'held_off'}}):
                with self.subTest(count=count, author=author):
                    actual = prepare_field_design(providers, oatof, geometry, flight=author, **options)
                    held = author is not None and author['pulse']['mode']=='held_off'
                    self.assertEqual(actual['working_points'], complete['working_points'][:-1] if held else complete['working_points'])
                    self.assertEqual(actual['domains'][0]['physical_samples'], complete['domains'][0]['physical_samples'])
                    self.assertEqual(actual['accelerator_voltage_states'], complete['accelerator_voltage_states'])
                    self.assertEqual([p['working_point_id'] for p in actual['working_points'] if p['kind']=='rf_reference'],
                                     [f'rf_reference_{i:02d}' for i in range(1,count+1)])

if __name__ == "__main__":
    unittest.main()
