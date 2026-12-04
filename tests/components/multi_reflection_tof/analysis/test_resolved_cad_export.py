"""MR geometry, electrical identity and historical cold-evidence checks."""
from __future__ import annotations
import copy
import hashlib
import importlib.util
import json
import math
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from msplatform.components.multi_reflection_tof.cad_parts import compile_parts, rectangle
from msplatform.components.multi_reflection_tof.cad_semantics import (
    PROJECT_TRANSFORM, compare_trimmed_curve_samples, connected_step_groups, electrical_step_groups,
    individual_step_groups, original_stripe_instances, verify_assembly_leaves,
    verify_preserved_bspline_edges,
)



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

    def test_individual_step_splits_same_voltage_and_excludes_c0_from_view(self):
        with tempfile.TemporaryDirectory() as task:
            root=Path(task);raw=root/'sample.json';raw.write_text('{}')
            def row(name):return dict(name=name,solid_count=1,sheet_count=0,project_transform=list(PROJECT_TRANSFORM),project_box_mm=[0]*6,trimmed_curve_sample_files=[str(raw)])
            names=['positive','negative','c0_reference_x_0'];rows=[row(name) for name in names]
            groups=[dict(name='grounded',voltage_v=0,optional_boundary_reference=False,rows=rows[:2],parts=[dict(name=name,voltage_v=0) for name in names[:2]]),
                dict(name='c0_boundary_reference',voltage_v=0,optional_boundary_reference=True,rows=rows[2:],parts=[dict(name=names[2],voltage_v=0)])]
            state=root/'cad_api_state.json';state.write_text(json.dumps(dict(electrical_step_reopen={g['name']:dict(expected=g['rows']) for g in groups})))
            records=[dict(path=str(path.resolve()),bytes=path.stat().st_size,sha256=hashlib.sha256(path.read_bytes()).hexdigest()) for path in (state,raw)]
            (root/'run_manifest.json').write_text(json.dumps(dict(status='success',outputs=records)))
            result=individual_step_groups(groups,root)
            self.assertEqual([g['name'] for g in result],['positive','negative','c0_reference_x_negative','mrtof_electrode_assembly'])
            self.assertEqual([r['name'] for r in result[-1]['rows']],names[:2])
            self.assertTrue(result[-1]['overview_only'])
            raw.write_text('tampered')
            with self.assertRaisesRegex(ValueError,'identity'):individual_step_groups(groups,root)

    def test_step_line_endpoints_roundoff_does_not_require_interior_overlap(self):
        with tempfile.TemporaryDirectory() as task:
            files=[]
            for name,points in [('native',[[0,0,0],[1,0,0]]),('step',[[1e-12,0,0],[1-1e-12,0,0]])]:
                path=Path(task)/(name+'.json');path.write_text(json.dumps(dict(edges=[dict(edge_ordinal=0,is_bspline=False,world_points_mm=points)])));files.append(str(path))
            result=compare_trimmed_curve_samples(files[:1],files[1:])
            self.assertLess(result['max_sampled_delta_mm'],1e-10)

    def test_finite_step_geometry_uses_world_points_not_curve_parameters(self):
        with tempfile.TemporaryDirectory() as task:
            root=Path(task);edges=[]
            for offset in (0,0.001,0.006):
                points=[[i/2000,offset+(i/2000)**2,3] for i in range(2001)]
                edge=dict(edge_ordinal=1,is_bspline=True,world_points_mm=points)
                path=root/f'{offset}.json';path.write_text(json.dumps(dict(edges=[edge])));edges.append(str(path))
            result=compare_trimmed_curve_samples(edges[:1],edges[1:2])
            self.assertAlmostEqual(result['max_sampled_delta_mm'],0.001)
            with self.assertRaisesRegex(RuntimeError,'approved'):compare_trimmed_curve_samples(edges[:1],edges[2:])

    def test_step_engineering_volume_is_reported_native_remains_strict(self):
        with tempfile.TemporaryDirectory() as task:
            path=Path(task)/'raw.json';path.write_text(json.dumps(dict(edges=[])))
            row=dict(name='part',native='owned/part.SLDPRT',project_box_mm=[0]*6,volume_mm3=100,
                solid_count=1,sheet_count=0,trimmed_curve_sample_files=[str(path)])
            leaf=dict(name='part',native_reference=row['native'],world_box_mm=[0.001]*6,volume_mm3=100.002,
                solid_count=1,sheet_count=0,trimmed_curve_sample_files=[str(path)],transform=list(PROJECT_TRANSFORM))
            inspected=dict(leaf_count=1,leaves=[leaf])
            verify_assembly_leaves(inspected,[row],native=False,engineering_step=True)
            self.assertAlmostEqual(leaf['volume_delta_mm3'],0.002)
            with self.assertRaisesRegex(RuntimeError,'geometry/volume'):verify_assembly_leaves(inspected,[row],native=True,engineering_step=True)

    def test_electrical_step_groups_keep_world_poses_and_separate_c0(self):
        with tempfile.TemporaryDirectory() as directory:
            source=Path(directory);(source/'cad').mkdir();(source/'inputs').mkdir()
            specs=[dict(name=name,electrode_namespace=ns,electrode_id=i,voltage_v=v,geometry_kind='reference_sheet' if ns=='boundary' else 'physical_conductor')
                for name,ns,i,v in [('ground','analyzer',15,0),('s1a','analyzer',11,-27),('s1b','analyzer',12,-27),('c0','boundary',0,0)]]
            parts=[]
            for spec in specs:
                path=source/'cad'/(spec['name']+'.SLDPRT');path.write_bytes(b'native')
                parts.append(dict(name=spec['name'],native=str(path),project_transform=PROJECT_TRANSFORM))
            (source/'cad_parts_plan.json').write_text(json.dumps(specs))
            (source/'cad_validation.json').write_text(json.dumps(dict(status='PASS',mounting_holes_omitted=True,parts=parts)))
            physical={}
            for key,name in [('geometry','resolved_geometry.json'),('authority','frozen_input.json'),('materialization','assembly_materialization.json')]:
                path=source/'inputs'/name;path.write_bytes(b'physical');physical[key]=path
            records=[dict(path=str(path),bytes=path.stat().st_size,sha256=hashlib.sha256(path.read_bytes()).hexdigest())
                for path in [source/'cad_parts_plan.json',source/'cad_validation.json']+[Path(p['native']) for p in parts]]
            (source/'run_manifest.json').write_text(json.dumps(dict(status='success',project='multi_reflection_tof',outputs=records)))
            groups=electrical_step_groups(source,physical)
            self.assertEqual([g['name'] for g in groups],['grounded_conductors','potential_s1a','c0_boundary_reference'])
            self.assertEqual([len(g['rows']) for g in groups],[1,2,1])
            self.assertEqual(groups[1]['rows'][0]['project_transform'],PROJECT_TRANSFORM)
            self.assertTrue(groups[2]['optional_boundary_reference'])
            Path(parts[1]['native']).write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError,'Sealed electrical CAD source differs'):electrical_step_groups(source,physical)

    def test_exact_modified_curve_check_preserves_controls_knots_and_all_edges(self):
        edge=dict(order=4,knots=[0,0,0,0,1,1,1,1],control_points_local_m=[[0,0,0],[.1,0,0],[.2,0,0],[.3,0,0]])
        reverse=copy.deepcopy(edge);reverse['control_points_local_m'].reverse()
        self.assertEqual(verify_preserved_bspline_edges([reverse],[edge])['max_control_delta_mm'],0)
        reverse['control_points_local_m'][0][0]+=2e-8
        with self.assertRaisesRegex(RuntimeError,'controls or knots'):verify_preserved_bspline_edges([reverse],[edge])
        with self.assertRaisesRegex(RuntimeError,'count'):verify_preserved_bspline_edges([],[edge])

    def test_original_native_controls_are_not_fit_or_mutated(self):
        with tempfile.TemporaryDirectory() as directory:
            native=Path(directory)/'ion foil 1.SLDPRT';native.write_bytes(b'pure hash fixture, not supplier CAD')
            identity=[1,0,0,0,1,0,0,0,1,0,0,0,1,0,0,0]
            points=[[0,0,1],[0,1,2],[0,2,2],[0,3,1]];knots=[0]*4+[1]*4
            curve=dict(basis='cubic_bspline',order=4,knots=knots,control_points_yz_mm=[p[1:] for p in points])
            contract=dict(dual_stripe=dict(theory_profile=dict(set_1=dict(lower_edge=curve))))
            audit=dict(status='success',documents=[dict(name=native.name,path=str(native),exact_local_box_mm=[0,0,1,0,3,2],volume_mm3=0,
                body_bspline_edges=[dict(order=4,knots=knots,edge_index=1,control_points_local_m=[[v/1000 for v in p] for p in points])])])
            geometry=dict(frame_id='frame',cad_body_topology_identity=dict(source_native_sha256=dict(ion_foil_1=hashlib.sha256(native.read_bytes()).hexdigest())))
            parent=dict(status='success',parent=dict(transform=identity));child=dict(components=[dict(instance_name='ion foil 1-3',solidworks_transform_array=identity)])
            frame=dict(target_frame='frame',target_from_source=dict(rotation=[[1,0,0],[0,1,0],[0,0,1]],translation_mm=[0,0,0]))
            parts=[dict(name='s1_electrode_11',electrode_namespace='analyzer',electrode_id=11)]
            others=[dict(name=name,electrode_namespace=namespace,electrode_id=15,geometry_kind='physical_conductor',
                         project_transform=list(PROJECT_TRANSFORM)) for name,namespace in
                    [('mirror_ground_shield_1','analyzer'),('mirror_ground_shield_2','analyzer'),
                     ('oa_enclosure','accelerator'),('detector','detector')]]
            parts.extend(others)
            result=original_stripe_instances(parts,geometry,contract,audit,parent,child,frame)
            self.assertEqual(result[0]['project_transform'],identity)
            self.assertEqual(result[0]['original_curve_matches'][0]['max_control_delta_mm'],0)
            self.assertNotIn('original_native',parts[0])
            self.assertEqual(result[1:],others)
            wrong=copy.deepcopy(parts);wrong[0]['electrode_namespace']='accelerator'
            with self.assertRaisesRegex(ValueError,'electrical identity'):
                original_stripe_instances(wrong,geometry,contract,audit,parent,child,frame)
            curve['control_points_yz_mm'][1][1]+=.001
            with self.assertRaisesRegex(ValueError,'controls/knots differ'):
                original_stripe_instances(parts,geometry,contract,audit,parent,child,frame)

    def test_original_instance_pose_is_checked_per_saved_leaf(self):
        transform=list(PROJECT_TRANSFORM);transform[9]=.03
        row=dict(native='owned/original.SLDPRT',project_box_mm=[0]*6,volume_mm3=1,project_transform=transform)
        leaf=dict(name='original-1',native_reference=row['native'],world_box_mm=[0]*6,volume_mm3=1,transform=list(transform))
        verify_assembly_leaves(dict(leaf_count=1,leaves=[leaf]),[row],native=True)
        leaf['transform']=list(PROJECT_TRANSFORM)
        with self.assertRaisesRegex(RuntimeError,'world pose'):
            verify_assembly_leaves(dict(leaf_count=1,leaves=[leaf]),[row],native=True)

    def test_saved_leaf_pose_and_individual_geometry_are_required(self):
        row=dict(project_box_mm=[-1,-2,-3,1,2,3],volume_mm3=12,native='owned/part.SLDPRT')
        leaf=dict(name='part-1',world_box_mm=row['project_box_mm'],volume_mm3=12,transform=list(PROJECT_TRANSFORM),
                  native_reference=row['native'])
        evidence=dict(leaf_count=1,leaves=[leaf])
        verify_assembly_leaves(evidence,[row],native=True)
        leaf['native_reference']='old-run/part.SLDPRT'
        with self.assertRaisesRegex(RuntimeError,'world geometry'):verify_assembly_leaves(evidence,[row],native=True)
        leaf['native_reference']=row['native']
        leaf['transform'][9]=.001
        with self.assertRaisesRegex(RuntimeError,'world pose'):verify_assembly_leaves(evidence,[row],native=True)
        leaf['world_box_mm']=[-1,-2,-3,1,2,4]
        with self.assertRaisesRegex(RuntimeError,'box_delta_mm.*volume_delta_mm3'):verify_assembly_leaves(evidence,[row],native=False)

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


class ConnectedStepContactsTests(unittest.TestCase):
    def frozen_pose_fixture(self):
        from msplatform.components.multi_reflection_tof.resolved_geometry import _apply_mirror_convergence
        g,a=fixture();g['frame_id']='project_xyz'
        g['mirror_electrodes']=[]
        for index in range(5):
            lo,hi=10+index*5,14+index*5
            for negative in (False,True):
                g['mirror_electrodes'].append(dict(id=index+1+(5 if negative else 0),
                    box=[-5,-10,-hi if negative else lo,5,10,-lo if negative else hi],
                    beam_slot=[-1,-9,-hi-1 if negative else lo-1,1,9,-lo+1 if negative else hi+1]))
        g['mirror_ground_shields']=[dict(box=[-5,-10,8,5,10,10],role='inner_stripe_facing_4mm_slot'),
            dict(box=[-5,-10,-10,5,10,-8],role='inner_stripe_facing_4mm_slot')]
        g['mirror_e_closures']=[dict(id=5,box=[-5,-10,34,5,10,35]),dict(id=10,box=[-5,-10,-35,5,10,-34])]
        g['mirror_inner_shield_slot']=[-1,-9,-11,1,9,11]
        n=copy.deepcopy(g)
        n['mirror_convergence_transform']=_apply_mirror_convergence(
            dict(inner_face_z_mm=8,convergence_transform=dict(angle_deg=.025688744787259285,pivot_y_mm=0)),
            [n['mirror_electrodes'],n['mirror_ground_shields'],n['mirror_e_closures']],n['mirror_inner_shield_slot'])
        v=copy.deepcopy(a);v['analyzer_electrode_voltages_v']=[x+1 for x in a['analyzer_electrode_voltages_v']]
        return g,n,a,v

    def test_frozen_pose_validates_fourteen_mirrors_and_exact_reflection(self):
        from msplatform.components.multi_reflection_tof.cad_semantics import (frozen_mirror_pose_transforms)
        values=self.frozen_pose_fixture();poses=frozen_mirror_pose_transforms(*values)
        self.assertEqual(len(poses),14)
        plus,minus=poses['mirror_positive_e01'],poses['mirror_negative_e06']
        self.assertEqual(plus[5],-minus[5]);self.assertEqual(plus[7],-minus[7])
        self.assertEqual(plus[10],minus[10]);self.assertEqual(plus[11],-minus[11])

    def test_frozen_pose_rejects_wrong_pivot_and_non_mirror_geometry(self):
        from msplatform.components.multi_reflection_tof.cad_semantics import (frozen_mirror_pose_transforms)
        g,n,a,v=self.frozen_pose_fixture()
        wrong=copy.deepcopy(n);wrong['mirror_convergence_transform']['pivot_positive_project_mm'][1]=1
        with self.assertRaisesRegex(ValueError,'declared rigid pose'):
            frozen_mirror_pose_transforms(g,wrong,a,v)
        wrong=copy.deepcopy(n);wrong['detector']['box'][1]-=1
        with self.assertRaisesRegex(ValueError,'Non-mirror'):
            frozen_mirror_pose_transforms(g,wrong,a,v)

    def test_frozen_pose_rejects_aperture_or_component_voltage_changes(self):
        from msplatform.components.multi_reflection_tof.cad_semantics import (frozen_mirror_pose_transforms)
        g,n,a,v=self.frozen_pose_fixture()
        wrong=copy.deepcopy(n);wrong['mirror_electrodes'][0]['holes'][0]['x'][0]-=.01
        with self.assertRaisesRegex(ValueError,'aperture differs'):
            frozen_mirror_pose_transforms(g,wrong,a,v)
        wrong=copy.deepcopy(n);points=wrong['mirror_electrodes'][0]['holes'][0]['polygon_yz_mm']
        points[0]=copy.deepcopy(points[1])
        with self.assertRaisesRegex(ValueError,'rigid rectangle'):
            frozen_mirror_pose_transforms(g,wrong,a,v)
        wrong=copy.deepcopy(v);wrong['component_voltages_v'][0]['voltage_v']=1
        with self.assertRaisesRegex(ValueError,'Non-analyzer'):
            frozen_mirror_pose_transforms(g,n,a,wrong)

    def contact_fixture(self, root):
        potentials = {
            'mirror_positive_e01':0,'mirror_ground_shield_1':0,
            'mirror_negative_e06':0,'mirror_ground_shield_2':0,
            'mirror_positive_e05':6000,'mirror_outer_closure_1':6000,
            'mirror_negative_e10':6000,'mirror_outer_closure_2':6000,
            'oa_enclosure':0,'oa_grid_frame_2':0,'oa_ideal_grid_sheet_2':0,
            'oa_grid_frame_1':4000,'oa_ideal_grid_sheet_1':4000,
            'p1_ground_shield':0,'p2_ground_shield':0,'c0_reference_x_negative':0,
        }
        groups=[]; previous=[]; records=[]
        for name, voltage in potentials.items():
            exchange=root/(name+'.step');exchange.write_bytes(b'sealed STEP fixture')
            records.append(dict(path=str(exchange.resolve()),bytes=exchange.stat().st_size,
                sha256=hashlib.sha256(exchange.read_bytes()).hexdigest()))
            part=dict(name=name,voltage_v=voltage,electrode_namespace='analyzer',electrode_id=1)
            groups.append(dict(name=name,voltage_v=voltage,optional_boundary_reference=name.startswith('c0_'),parts=[part],rows=[dict(name=name)]))
            previous.append(dict(name=name,assembly_exchange=str(exchange.resolve())))
        validation=root/'cad_validation.json';validation.write_text(json.dumps(dict(electrical_groups=previous)))
        records.append(dict(path=str(validation.resolve()),bytes=validation.stat().st_size,
            sha256=hashlib.sha256(validation.read_bytes()).hexdigest()))
        (root/'run_manifest.json').write_text(json.dumps(dict(status='success',outputs=records)))
        return groups

    def test_only_local_connected_sets_grouped_and_mapping_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);groups=self.contact_fixture(root);before=copy.deepcopy(groups)
            result=connected_step_groups(groups,root)
            repaired=[group for group in result if group.get('connected_contact_repair')]
            self.assertEqual(len(repaired),6)
            self.assertEqual(sum(len(group['parts']) for group in repaired),13)
            self.assertEqual(len(next(group for group in repaired if group['name']=='oa_grounded_enclosure_exit_grid')['parts']),3)
            self.assertEqual([group['name'] for group in result if group.get('reuse_sealed_exchange')],
                ['p1_ground_shield','p2_ground_shield','c0_reference_x_negative'])
            self.assertTrue(result[-1]['connected_overview'])
            self.assertEqual(len(result[-1]['parts']),15)
            self.assertEqual(groups,before)

    def test_different_voltage_contact_cannot_be_combined(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);groups=self.contact_fixture(root)
            groups[1]['voltage_v']=1
            with self.assertRaisesRegex(ValueError,'Different-potential'):
                connected_step_groups(groups,root)

    def test_missing_component_not_silently_skipped(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);groups=self.contact_fixture(root)
            with self.assertRaisesRegex(ValueError,'components missing'):
                connected_step_groups(groups[1:],root)

    def test_unchanged_exchange_identity_remains_checked(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);groups=self.contact_fixture(root)
            (root/'p1_ground_shield.step').write_bytes(b'wrong')
            with self.assertRaisesRegex(ValueError,'exchange identity differs'):
                connected_step_groups(groups,root)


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
