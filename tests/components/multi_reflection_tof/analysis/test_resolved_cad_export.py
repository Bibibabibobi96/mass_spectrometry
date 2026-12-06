"""MR geometry, electrical identity and historical cold-evidence checks."""
from __future__ import annotations
import copy
import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from msplatform.components.multi_reflection_tof.cad_parts import compile_parts, rectangle


def fixture():
    def box(lo,hi):
        return {f'{a}_{s}_mm':(lo if s=='min' else hi)[i] for s in ('min','max') for i,a in enumerate('xyz')}
    detector=dict(id=25,box=[-1,-4,5,1,-2,6])
    g=dict(mirror_electrodes=[dict(id=2,box=[-5,-10,10,5,10,12],beam_slot=[-1,-9,9,1,9,13])],
           mirror_ground_shields=[],mirror_e_closures=[],stripe_electrodes=[],
           central_ground_electrodes=[],central_ground_slots=[],prism_electrodes=[],prism_ground_shields=[],detector=detector)
    oa=dict(local_to_pa_translation_mm=[0,2,0],grounded_enclosure=dict(component_electrode_id=15,
           outer_box_mm=box([-3,-3,0],[3,3,5]),cavity_box_mm=box([-2,-2,0],[2,2,4]),
           exit_opening_box_mm=box([-1,-1,0],[1,1,1])),
           repeller=dict(component_electrode_id=22,solid_box_mm=box([-2,-2,4],[2,2,5])),grid_supports=[],rings=[])
    a=dict(analyzer_electrode_voltages_v=list(range(20)),assembly=dict(accelerator_resolved_electrodes=oa,
           accelerator_iob_origin_mm=[0,-12,-1],detector=detector),
           component_voltages_v=[dict(component_namespace=ns,component_electrode_id=i,voltage_v=v)
             for ns,i,v in [('accelerator',15,0),('accelerator',22,300),('detector',25,0)]],
           boundary_contract=dict(box_mm=[0,-20,-20,10,20,20]))
    return g,a


class CadPlanTests(unittest.TestCase):
    def test_tilted_mirror_uses_resolved_polygons_and_slots_not_bounds(self):
        geometry,authority=fixture()
        electrode=geometry['mirror_electrodes'][0]
        polygon=[[-10,10.2],[10,9.8],[10,11.8],[-10,12.2]]
        hole=[[-9,9.18],[9,8.82],[9,12.82],[-9,13.18]]
        electrode.update(x=[-5,5],polygon_yz_mm=polygon,
            holes=[dict(x=[-1,1],polygon_yz_mm=hole)])
        shield=copy.deepcopy(electrode)
        shield['role']='inner_stripe_facing_4mm_slot'
        geometry['mirror_ground_shields']=[shield]
        geometry['mirror_inner_shield_slot']=electrode['beam_slot']
        closure=copy.deepcopy(electrode)
        closure.update(id=5,holes=[])
        geometry['mirror_e_closures']=[closure]
        parts=compile_parts(geometry,authority)
        for part in parts[:3]:
            self.assertEqual(part['solids'],[dict(x=[-5,5],polygon_yz_mm=polygon)])
            self.assertNotEqual(part['solids'],[rectangle(electrode['box'])])
        self.assertEqual(parts[0]['cuts'],[dict(x=[-1,1],polygon_yz_mm=hole)])
        self.assertEqual(parts[1]['cuts'],parts[0]['cuts'])
        self.assertEqual(parts[2]['cuts'],[])
        self.assertEqual(parts[2]['voltage_v'],authority['analyzer_electrode_voltages_v'][4])

    def test_box_pose_and_slot_preserved(self):
        g,a=fixture();parts=compile_parts(g,a);p=parts[0]
        self.assertEqual(p['solids'],[rectangle(g['mirror_electrodes'][0]['box'])])
        self.assertEqual(p['cuts'],[rectangle(g['mirror_electrodes'][0]['beam_slot'])])
        self.assertEqual(p['voltage_v'],1)

    def test_oa_full_translation_not_old_minus50_default(self):
        g,a=fixture();p=next(p for p in compile_parts(g,a) if p['name']=='oa_repeller')
        self.assertEqual(p['solids'][0],rectangle([-2,-12,3,2,-8,4]))
        self.assertEqual(p['voltage_v'],300)

    def test_oa_open_cavity_retains_redundant_exit_provenance(self):
        g,a=fixture();p=next(p for p in compile_parts(g,a) if p['name']=='oa_enclosure')
        self.assertEqual(len(p['cuts']),1)
        self.assertEqual(p['declared_redundant_cuts'][0]['source'],'exit_opening_box_mm')
        self.assertEqual(p['declared_redundant_cuts'][0]['reason'],'fully_contained_in_declared_cavity')
        e=a['assembly']['accelerator_resolved_electrodes']['grounded_enclosure']
        e['exit_opening_box_mm']['z_max_mm']=5
        p=next(p for p in compile_parts(g,a) if p['name']=='oa_enclosure')
        self.assertEqual(len(p['cuts']),2)
        self.assertNotIn('declared_redundant_cuts',p)

    def test_reference_boundary_has_no_manufacturing_thickness(self):
        g,a=fixture();refs=[p for p in compile_parts(g,a) if p['group']=='reference']
        self.assertEqual(len(refs),6)
        for p in refs:
            b=p['solids'][0]['box_mm']
            self.assertTrue(any(b[i]==b[i+3] for i in range(3)))
            self.assertEqual(p['geometry_kind'],'reference_sheet')

    def test_no_input_mutation(self):
        g,a=fixture();before=copy.deepcopy((g,a));compile_parts(g,a)
        self.assertEqual((g,a),before)

    def test_invalid_voltage_rejected(self):
        g,a=fixture();a['analyzer_electrode_voltages_v'][0]=float('nan')
        with self.assertRaises(ValueError):compile_parts(g,a)

    def test_detector_assembly_drift_rejected(self):
        g,a=fixture();a['assembly']['detector']=dict(id=25,box=[0]*6)
        with self.assertRaises(ValueError):compile_parts(g,a)

    def test_split_prism_parts_share_bias_but_not_merged(self):
        g,a=fixture();poly=[[0,0],[1,0],[0,1]]
        g['prism_electrodes']=[dict(id=16,parts=[dict(x=[-12,-2],polygon_yz_mm=poly),dict(x=[2,12],polygon_yz_mm=poly)])]
        p=[x for x in compile_parts(g,a) if x['group']=='prism']
        self.assertEqual(len(p),2);self.assertEqual([x['voltage_v'] for x in p],[15,15])

    def test_sampled_stripe_not_refitted(self):
        g,a=fixture();poly=[[0,1],[1,2],[2,1],[2,3],[1,4],[0,3]]
        g['stripe_electrodes']=[dict(id=11,x=[-12,12],polygon_yz_mm=poly,terminal_polygon_yz_mm=[[0,1],[-1,1],[-1,3],[0,3]])]
        g['stripe_slot']=[-2,0,-10,2,10,10]
        p=next(x for x in compile_parts(g,a) if x['group']=='stripe')
        self.assertEqual(p['solids'][0]['polygon_yz_mm'],poly)



class PublicationOwnerTests(unittest.TestCase):
    def test_shared_frozen_assembly_join_preserves_original_physical_refusals(self):
        from msplatform.assembly.models.mr_cad import require_mr_cad_physical_inputs
        geometry,authority=fixture()
        for key in ('mirror_slot','mirror_inner_shield_slot','stripe_slot'):geometry.setdefault(key,[])
        materialization=dict(analyzer_electrode_voltages_v=copy.deepcopy(authority['analyzer_electrode_voltages_v']),
            detector_box_mm=copy.deepcopy(geometry['detector']['box']),collision_geometry=copy.deepcopy(geometry))
        require_mr_cad_physical_inputs(geometry,authority,materialization)
        for kind,message in (('authority','Actual full20 authority differs'),('detector','Actual detector pose differs'),
                             ('shape','Actual assembly geometry differs: prism_ground_shields')):
            changed=copy.deepcopy(materialization)
            if kind=='authority':changed['analyzer_electrode_voltages_v'][0]+=1
            elif kind=='detector':changed['detector_box_mm'][0]+=1
            else:changed['collision_geometry']['prism_ground_shields']=[{'changed':True}]
            with self.subTest(kind=kind),self.assertRaisesRegex(ValueError,message):
                require_mr_cad_physical_inputs(geometry,authority,changed)


class RetiredMrWriterTests(unittest.TestCase):
    def test_no_legacy_mr_writer_module_or_broker_is_installed(self):
        from importlib.resources import files

        application_files = files('msplatform.applications')
        self.assertFalse((application_files/'resources/mr_cad_worker.ps1').is_file())
        modules = (
            'msplatform.applications.mr_cad_delivery',
            'msplatform.applications.mr_cad_worker',
            'msplatform.adapters.solidworks.mr_delivery',
            'msplatform.adapters.solidworks.resolved_geometry',
            'msplatform.compute.mr_cad_delivery',
            'msplatform.components.multi_reflection_tof.cad_semantics',
        )
        with tempfile.TemporaryDirectory() as directory:
            for module in modules:
                with self.subTest(module=module):
                    self.assertIsNone(importlib.util.find_spec(module))
                    env = dict(os.environ, PYTHONPATH=os.pathsep.join(map(os.path.abspath, sys.path)))
                    result = subprocess.run([sys.executable, '-B', '-m', module, '--help'],
                                            cwd=directory, env=env, capture_output=True, text=True, timeout=15)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn('No module named', result.stderr)
            self.assertEqual(list(Path(directory).iterdir()), [])
