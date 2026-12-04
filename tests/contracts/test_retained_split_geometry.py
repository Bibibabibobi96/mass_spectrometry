"""Current independent OA/TOF geometry with real multi-RF and fixed fine inputs."""
from __future__ import annotations
from msplatform.assembly.models.oa_tof.split_geometry import admit_split_geometry_facts

import copy
import math
from pathlib import Path
import tempfile
import unittest

from msplatform import examples, components
from msplatform.assembly.resolve_assembly import compile_assembly_layout
from msplatform.adapters.simion.geometry_compiler import compile_geometry
from msplatform.adapters.simion.frontend import frontend_electrode_maps
from tests.contracts.test_simion_geometry_compiler import compiler_inputs


def retained_inputs(root: Path, *, count=2, fine=False, reverse=False, gap_mm=1., identical=False):
    """Resolve real RF providers and mate their mechanical ports in a current Assembly v5 chain."""
    assembly, numerics, _ = compiler_inputs(root)
    plan = assembly['composition_plan']
    composition = copy.deepcopy(plan['composition'])
    terminal = next(row for row in composition['instances'] if row['instance_id']=='multipole')
    oa_pose = next(row['transform'] for row in composition['instances'] if row['instance_id']=='oa')
    rotation = oa_pose['rotation']
    # The canonical test currently uses the validated common identity OA pose.
    if rotation != [[1.,0.,0.],[0.,1.,0.],[0.,0.,1.]]:
        raise ValueError('retained geometry fixture requires its actual canonical OA frame')
    original_edge = copy.deepcopy(composition['connections'][0])
    composition['connections'] = []
    composition['instances'] = [row for row in composition['instances'] if row['instance_id']!='multipole']
    resolved = {name: copy.deepcopy(value) for name,value in assembly['components_resolved'].items() if name!='multipole'}
    interfaces = {name: copy.deepcopy(value) for name,value in plan['components'].items() if name!='multipole'}
    request = examples.load_example_document('rf_split_oatof_native_small_v1')['component_requests']['multipole']
    shift = 0.
    for index in reversed(range(count)):
        name = 'rf_'+str(index+1)
        author = copy.deepcopy(request)
        # Distinct real dimensions and electrical declarations, resolved once.
        variation = 0 if identical else index
        length = 79.6 + variation*4.
        design = author['design']
        design['geometry_mm']['rod_z_max'] = length
        design['geometry_mm']['numerical_domain']['z_max_mm'] = length+2.5
        design['geometry_mm']['observations']['handoff_plane_z_mm'] = length+1.
        design['geometry_mm']['observations']['census_plane_z_mm'] = length+1.5
        design['drive'].update(frequency_Hz=1100000.+variation*100000., phase_rad=variation*.3,
                              common_mode_offset_V=variation*2.)
        design['segmentation'].update(entrance_common_mode_V=variation*2., exit_common_mode_V=variation*2., output_reference_V=variation*2.)
        part = components.resolve_component(author)
        resolved[name], interfaces[name] = part.resolved_design, part.assembly_interface
        pose = copy.deepcopy(terminal['transform'])
        # Match the actual terminal exit face; earlier guides mate to next entrance.
        pose['translation_mm'][0] -= shift + length-79.6
        composition['instances'].insert(0,dict(instance_id=name,component_id=interfaces[name]['component_id'],transform=pose))
        edge = copy.deepcopy(original_edge)
        edge['connection_id'] = 'connection_'+name
        edge['upstream'] = dict(instance_id=name,port_id='mechanical_exit')
        if index<count-1:
            edge['downstream'] = dict(instance_id='rf_'+str(index+2),port_id='mechanical_entrance')
            edge['gap_mm'] = gap_mm
        composition['connections'].insert(0,edge)
        shift += length+gap_mm
    if reverse:
        composition['instances'].reverse()
    plan = compile_assembly_layout(composition,interfaces)
    parent = numerics['frontend_domains']['parent']
    pitch = parent['cell_mm_xyz']
    parent['pa_bounds_mm']['x_min'] -= math.ceil(shift/pitch['x'])*pitch['x']
    if fine:
        g=resolved['oa']['geometry'];cells={a:pitch[a]/2 for a in 'xyz'}
        box=copy.deepcopy(parent['pa_bounds_mm'])
        def aligned(value,axis,up):
            origin=box[axis+'_min'];v=(value-origin)/cells[axis]
            return origin+(math.ceil(v) if up else math.floor(v))*cells[axis]
        box['x_max']=aligned(g['negative_x_face_mm']+g['shield_wall_mm']+4.,'x',True)
        box['z_max']=aligned(g['port_center_z_mm']+10.,'z',True)
        box['z_min']=aligned(g['port_center_z_mm']-10.,'z',False)
        numerics['frontend_domains']['entrance_refinement']=dict(cell_mm_xyz=cells,pa_bounds_mm=box,guard_cells=1)
    return dict(composition_plan=plan,components_resolved=resolved),numerics


class RetainedSplitGeometryTests(unittest.TestCase):
    def test_two_and_three_actual_rf_instances_have_disjoint_native_groups(self):
        for count in (2,3):
            with self.subTest(count=count),tempfile.TemporaryDirectory() as directory:
                assembly,numerics=retained_inputs(Path(directory),count=count,identical=count==3)
                original=copy.deepcopy((assembly,numerics))
                compiled=compile_geometry(admit_split_geometry_facts(assembly),numerics=numerics)
                rf,_=frontend_electrode_maps(compiled.frontend_geometry)
                self.assertEqual(len(rf),count)
                labels=[value for values in compiled.frontend_geometry['electrode_bindings'].values() for value in values.values()]
                self.assertEqual(len(labels),len(set(labels)))
                self.assertEqual((assembly,numerics),original)
                for name in rf:
                    self.assertTrue(any(row['label'].startswith(name+':') for row in compiled.frontend_geometry['raw_physical_samples']['parent']))

    def test_fixed_fine_reselects_actual_intersections_and_preserves_body(self):
        with tempfile.TemporaryDirectory() as directory:
            assembly,numerics=retained_inputs(Path(directory),fine=True)
            result=compile_geometry(admit_split_geometry_facts(assembly),numerics=numerics)
            geometry=result.frontend_geometry
            self.assertEqual(list(geometry['numerical_domains']),['parent','entrance_refinement'])
            self.assertEqual(set(geometry['raw_physical_samples']),set(geometry['numerical_domains']))
            fine=geometry['numerical_domains']['entrance_refinement']
            self.assertEqual(fine['guard_cells'],1)
            for row in geometry['raw_physical_samples']['entrance_refinement']:
                self.assertTrue(all(1<=n<fine['dimensions']['n'+a]-1 for a,n in zip('xyz',row['gu'])))
            # Both GEMs retain the exact same physical body; only the declared wrapper changes.
            parent_body=result.frontend_gems['parent'].split('\n',3)[3]
            fine_body=result.frontend_gems['entrance_refinement'].split('\n',3)[3]
            self.assertEqual(parent_body,fine_body)
            self.assertLess(len(geometry['raw_physical_samples']['entrance_refinement']),len(geometry['raw_physical_samples']['parent']))

    def test_reordering_instances_keeps_physical_gem_and_native_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            left,numerics=retained_inputs(Path(directory)/'a',count=2)
            right=copy.deepcopy(left);composition=right['composition_plan']['composition'];composition['instances'].reverse()
            right['composition_plan']=compile_assembly_layout(composition,right['composition_plan']['components'])
            a,b=(compile_geometry(admit_split_geometry_facts(x),numerics=numerics) for x in (left,right))
            self.assertEqual(a.frontend_gems,b.frontend_gems)
            self.assertEqual(a.frontend_geometry['electrode_bindings'],b.frontend_geometry['electrode_bindings'])
            self.assertEqual(a.frontend_geometry['rf_instance_order'],b.frontend_geometry['rf_instance_order'])

    def test_intersecting_sheet_without_a_node_and_wrong_published_order_fail(self):
        with tempfile.TemporaryDirectory() as directory:
            assembly,numerics=retained_inputs(Path(directory),fine=True)
            fine=numerics['frontend_domains']['entrance_refinement']
            fine['pa_bounds_mm']['x_max']=numerics['frontend_domains']['parent']['pa_bounds_mm']['x_max']
            for end in ('min','max'):
                fine['pa_bounds_mm']['z_'+end] += fine['cell_mm_xyz']['z']/2
            with self.assertRaisesRegex(ValueError,'intersecting OA member has no represented'):
                compile_geometry(admit_split_geometry_facts(assembly),numerics=numerics)
        with tempfile.TemporaryDirectory() as directory:
            assembly,numerics=retained_inputs(Path(directory))
            geometry=compile_geometry(admit_split_geometry_facts(assembly),numerics=numerics).frontend_geometry
            geometry['rf_instance_order'].reverse()
            with self.assertRaisesRegex(ValueError,'published RF instance order differs'):
                frontend_electrode_maps(geometry)

    def test_invalid_fine_guards_and_actual_zero_gap_conductor_contact_fail(self):
        with tempfile.TemporaryDirectory() as directory:
            assembly,numerics=retained_inputs(Path(directory),fine=True)
            for guard in (True,0,100000):
                bad=copy.deepcopy(numerics);bad['frontend_domains']['entrance_refinement']['guard_cells']=guard
                with self.subTest(guard=guard),self.assertRaises(ValueError):
                    compile_geometry(admit_split_geometry_facts(assembly),numerics=bad)
        with tempfile.TemporaryDirectory() as directory:
            assembly,numerics=retained_inputs(Path(directory),gap_mm=0.)
            with self.assertRaisesRegex(ValueError,'contacts'):
                compile_geometry(admit_split_geometry_facts(assembly),numerics=numerics)
