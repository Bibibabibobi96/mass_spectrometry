"""Current plan6 field projections; no native solve or qualification claim."""
from __future__ import annotations
from msplatform.applications.assembly_fields import admit_split_field_facts
from msplatform.applications.prepared_model_admission import rebuild_split_tracing_model
from msplatform.assembly.models.oa_tof.split_geometry import admit_split_geometry_facts
from tests.contracts.test_support.split_rf_fixture import compiled_split_facts
import copy
from pathlib import Path
import tempfile
import unittest
from tests.contracts.test_simion_prepared_model import model_inputs
from msplatform.adapters.simion.prepared_model import PHYSICS
from msplatform.applications.prepared_model_admission import compile_admitted_prepared_model
from msplatform.adapters.simion.native_plans import plan_solve_fields
from msplatform.adapters.simion.field_identity import frontend_field_identity


class FrontendMemberCacheIdentityTests(unittest.TestCase):
    def test_zero_normal_and_zero_potential_keep_their_distinct_cache_keys(self):
        from msplatform.adapters.simion.pa_identity import canonical_pa_family_cache_key

        domain = dict(domain_id='parent', dimensions=dict(nx=9, ny=7, nz=5),
                      bounds_mm=dict(x_min=-1., x_max=1.), gem_sha256='A'*64,
                      cell_mm_xyz=dict(x=.25, y=.5, z=1.), instance_origin_mm=dict(x=-1., y=0., z=2.),
                      refine_convergence_v=dict(carrier_off=1e-5, rf_reference=1e-6))
        design = dict(surface='fractional', rf_reference_voltage_v=10000., domains=[domain], working_points=[
            dict(kind='carrier_off', electrode_voltages_v={'1': 0.}),
            dict(kind='rf_reference', working_point_id='rf_a', electrode_voltages_v={'1': 10000.}),
        ])
        expected = {
            ('native_zero_neumann', 'carrier_off'): '9860FF93D5DCDF43B5C9912CDA2938B0F74A6009B513986CA431764D2E04AB1F',
            ('native_zero_neumann', 'rf_a'): '58037871C42357B4AAB2560A26AB9C3AF95F001A1431A619EFDA87C19EAF50B9',
            ('zero_dirichlet', 'carrier_off'): 'D3683D9B3396DEFC7558B22C2D2B0098F42FEC5FD20208094DA66C3D45E1A786',
            ('zero_dirichlet', 'rf_a'): 'E8E70780198C976422D0802455D3CAFD0528CA34F96F4DF555AB5A8B6F7534F7',
        }
        for (boundary, member), digest in expected.items():
            with self.subTest(boundary=boundary, member=member):
                # Test the identity projection, not admission of a grounded split model.
                domain['boundary_policy'] = boundary
                identity = frontend_field_identity(design, 'parent', member_id=member)
                self.assertEqual(identity['boundary_policy'], boundary)
                self.assertEqual('rf_reference_voltage_v' in identity, member == 'rf_a')
                key = canonical_pa_family_cache_key(dict(identity, simion_identity=dict(release='fixture'),
                    builder_identity=dict(operating_builder='B'*64, exporter='C'*64)))
                self.assertEqual(key, digest)


class SplitFrontendFieldDesignTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary=tempfile.TemporaryDirectory()
        cls.addClassCleanup(temporary.cleanup)
        cls.root=Path(temporary.name)
        cls.assembly,cls.numerics,cls.compiled,cls.drive=model_inputs(Path(temporary.name))

    def retained_fields(self, *, count=2, fine=False, identical=False):
        from tests.contracts.test_retained_split_geometry import retained_inputs
        from msplatform.adapters.simion.geometry_compiler import compile_geometry
        from msplatform.components.rf_multipole.drive import scientific_multipole_drive
        assembly,numerics=retained_inputs(self.root,count=count,fine=fine,identical=identical)
        compiled=compile_geometry(admit_split_geometry_facts(assembly),numerics=numerics)
        drive=copy.deepcopy(self.drive)
        del drive['groups']['multipole']
        for name,component in assembly['components_resolved'].items():
            if name in {'oa','tof'}:continue
            drive['groups'][name]=scientific_multipole_drive(component)
            for row in drive['groups'][name].values():
                if row['kind']=='rf':row['dc_v']+=row['polarity']*.25
        model,plan=self.fields(drive,assembly=assembly,numerics=numerics,compiled=compiled)
        return assembly,numerics,compiled,drive,model,plan

    def test_current_fixed_fine_and_two_rf_reach_shared_workbench_and_program(self):
        from msplatform.adapters.simion.field_bank import field_bank
        from msplatform.adapters.simion.native_plans import plan_field_workbench
        from msplatform.adapters.simion.model_types import CompiledSimionGeometry
        from msplatform.adapters.simion.prepared_model import model_geometry
        from msplatform.adapters.simion.resources import native_resource_path, structural_seed_path
        from msplatform.adapters.simion.tracing_execution import _render_tracing_controls
        from msplatform.execution.resources import resource_path
        from msplatform.io.manifest_records import file_record

        _, _, _, _, model, plan = self.retained_fields(fine=True)
        compiled = model_geometry(model, downstream_drive=True)
        self.assertIsInstance(compiled, CompiledSimionGeometry)
        self.assertEqual(set(compiled.frontend_gems), {'parent', 'entrance_refinement'})
        design = plan['field_design']
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            record = lambda name: dict(path=str(root/name), exists=True, bytes=123, sha256='a'*64)
            domains = [row['domain_id'] for row in design['domains']]
            frontend, responses = {}, []
            carriers = {role: record(role+'.pa') for role in ('flight_tube', 'reflectron', 'detector')}
            for domain in design['domains']:
                name = domain['domain_id']
                stem = 'frontend' if name == 'parent' else 'frontend_entrance_refinement'
                grid = dict(domain['dimensions'], **{'d'+a+'_mm':domain['cell_mm_xyz'][a] for a in 'xyz'})
                frontend[name] = {}
                for point in design['working_points']:
                    member = point.get('working_point_id', point['kind'])
                    row = frontend[name][member] = record(stem+'.'+member+'.pa')
                    if member == 'carrier_off':
                        carriers['accelerator' if name == 'parent' else name] = row
                    else:
                        responses.append(dict(domain=name, kind=member, path=row['path'], grid=grid))
            native_path = resource_path('native_run_path.lua')
            workbench = plan_field_workbench(compiled, field_design=design,field_facts=admit_split_field_facts(model,rf_reference_voltage_v=design.get("rf_reference_voltage_v")),
                components_resolved=model.document['components_resolved'],carriers=carriers,response_fields=responses,
                run_directory=root/'run',seed_record=file_record(structural_seed_path(5)),native_path_resource=native_path)
            self.assertEqual([op['operation_id'] for op in workbench.operations], ['build_fields', 'verify_fields'])
            iob = workbench.materializations[str(root/'run/inputs/field_iob.lua')]
            for filename in ('frontend.rf_reference_01.pa','frontend.rf_reference_02.pa',
                             'frontend_entrance_refinement.rf_reference_01.pa','frontend_entrance_refinement.rf_reference_02.pa'):
                self.assertIn(filename,iob)
            downstream = {}
            for role in ('flight_tube','reflectron','detector'):
                family = [record(role+s) for s in ('.pa#','.pa0','.pa1','.pa-surf')] if role != 'reflectron' else []
                downstream[role] = dict(carrier_record=family[1] if family else record(role+'.pa'), family_records=family)
            sources = {key:native_resource_path(name).read_text(encoding='utf8') for key,name in dict(
                analyzer_component_source='oatof_analyzer_component.lua',pulse_hook_source='pulse_timing_hook.lua',
                frontend_hook_source='rf_oatof_frontend_hook.lua',rf_drive_kernel_source='rf_drive.lua',
                voltage_waveforms_source='voltage_waveforms.lua').items()}
            sources['native_path_source'] = native_path.read_text(encoding='utf8')
            flight = dict(pulse=model.document['drive']['pulse'], maximum_flight_us=10., maximum_step_us=.1,
                trajectory_quality=8, rf_steps_per_period=20, tracing_kind='split_oa_tof',detector_instance=4)
            birth = dict(particle_id=1,instrument_time_us=0.,particle_birth_time_us=0.,
                velocity_x_m_s=1000.,velocity_y_m_s=0.,velocity_z_m_s=0.)
            trace = dict(rows=[birth],flight=flight,absolute_deadlines_us_by_particle_id={1:10.},
                observations=dict(plane_observations=[]),propagation=dict(consumed_plane_events=[],stop=None))
            render = lambda design, bank: _render_tracing_controls(model, trace, field_design=design,stored_bank=bank,
                frontend_records=frontend,downstream_assets=downstream,downstream_receipt=record('audit.json'),native_sources=sources,rebuild_split_model=rebuild_split_tracing_model,split_facts=compiled_split_facts(compiled),field_facts=admit_split_field_facts(model,rf_reference_voltage_v=design.get("rf_reference_voltage_v")))
            output = render(design,field_bank(design,domains))
            self.assertEqual(output['build_metadata']['rf_instance_order'], compiled.frontend_geometry['rf_instance_order'])
            self.assertEqual(output['build_metadata']['instance_roles']['entrance_refinement'], 5)
            self.assertEqual(output['build_metadata']['instance_roles']['detector'], 4)
            self.assertIn('frontend_entrance_refinement.rf_reference_02.pa',output['program'])
            changed = copy.deepcopy(design)
            changed['working_points'][1]['working_point_id'] = 'rf_reference_06'
            with self.assertRaises(ValueError):
                render(changed,field_bank(changed,domains))
            self.assertFalse((root/'run').exists())

    def test_multiple_actual_rf_instances_keep_dc_and_isolated_signed_responses(self):
        from msplatform.adapters.simion.frontend import frontend_electrode_maps
        for count in (2,3):
            with self.subTest(count=count):
                assembly,numerics,compiled,drive,model,plan=self.retained_fields(count=count,identical=count==3)
                if count==3:
                    self.assertEqual(assembly['components_resolved']['rf_1'],assembly['components_resolved']['rf_2'])
                    self.assertEqual(assembly['components_resolved']['rf_2'],assembly['components_resolved']['rf_3'])
                bindings,_=frontend_electrode_maps(compiled.frontend_geometry)
                points=plan['field_design']['working_points']
                self.assertEqual([row.get('working_point_id') for row in points[1:-1]],
                    [f'rf_reference_{i:02d}' for i in range(1,count+1)])
                self.assertEqual([row['member_id'] for row in plan['ordered_members']],
                    ['carrier_off',*[f'rf_reference_{i:02d}' for i in range(1,count+1)],'pulse_delta'])
                for instance,response in zip(bindings,points[1:-1],strict=True):
                    for other,mapping in bindings.items():
                        for group,label in mapping.items():
                            row=drive['groups'][other][group]
                            carrier=row['voltage_v'] if row['kind']=='static' else row['common_mode_v']+row['dc_v']
                            self.assertEqual(points[0]['electrode_voltages_v'][str(label)],carrier)
                            expected=10000.*row['polarity'] if other==instance and row['kind']=='rf' else 0.
                            self.assertEqual(response['electrode_voltages_v'][str(label)],expected)
                self.assertEqual(set(model.document['electrical_projection']['rf_groups']),set(bindings))
                for row in model.document['native_drive_rows']:
                    if row['instance_id']!='tof':
                        self.assertEqual([target['domain'] for target in row['native_targets']],['parent'])
                if count==2:
                    changed=copy.deepcopy(drive)
                    for index,instance in enumerate(bindings,1):
                        for row in changed['groups'][instance].values():
                            if row['kind']=='rf':
                                row['phase_rad']+=index*.4
                                row['frequency_hz']*=1.+index*.1
                    _,other=self.fields(changed,assembly=assembly,numerics=numerics,compiled=compiled)
                    self.assertEqual(plan['field_design'],other['field_design'])

    def test_fixed_fine_uses_actual_samples_targets_and_same_member_parent(self):
        from msplatform.adapters.simion.native_plans import operating_member_identity
        _,numerics,compiled,_,model,plan=self.retained_fields(fine=True)
        geometry=compiled.frontend_geometry
        domains=plan['field_design']['domains']
        self.assertEqual([row['domain_id'] for row in domains],['parent','entrance_refinement'])
        fine=domains[1]
        self.assertEqual(fine['boundary_policy'],'parent_dirichlet')
        self.assertEqual(fine['parent_domain_id'],'parent')
        self.assertEqual(fine['guard_cells'],numerics['frontend_domains']['entrance_refinement']['guard_cells'])
        self.assertEqual(fine['active_bounds_mm'],geometry['numerical_domains']['entrance_refinement']['active_bounds_mm'])
        for domain in domains:
            expected=[row for row in geometry['raw_physical_samples'][domain['domain_id']] if 'electrode_id' in row]
            self.assertEqual([(row['label'],row['electrode_id'],row['gu']) for row in domain['physical_samples']],
                [(row['label'],row['electrode_id'],row['gu']) for row in expected])
            self.assertEqual(set(domain['refine_convergence_v']),{'carrier_off','rf_reference','pulse_delta'})
        for row in model.document['native_drive_rows']:
            if row['instance_id']!='tof':
                self.assertEqual([target['domain'] for target in row['native_targets']],['parent','entrance_refinement'])
        tool=dict(simion_identity=dict(release='SIMION 2020',executable_bytes=1,executable_sha256='1'*64),
            builder_identity=dict(operating_builder='2'*64,exporter='3'*64))
        # Identity-only inert records; these do not assert native PA qualification.
        for point in plan['field_design']['working_points']:
            member=point.get('working_point_id',point['kind'])
            parent=dict(cache_key='4'*64,record=dict(path=str(self.root/('frontend.'+member+'.pa')),
                bytes=1,sha256='5'*64,kind=point['kind'],**({'working_point_id':member} if member!=point['kind'] else {})))
            identity=operating_member_identity(plan,domain_id='entrance_refinement',member_id=member,
                tool_identity=tool,published_parent=parent)
            self.assertEqual(identity['boundary_policy']['parent_working_points'][0]['name'],'frontend.'+member+'.pa')
            bad=copy.deepcopy(parent);bad['record']['kind']='carrier_off';bad['record'].pop('working_point_id',None)
            if member!='carrier_off':
                with self.assertRaisesRegex(ValueError,'same-member parent'):
                    operating_member_identity(plan,domain_id='entrance_refinement',member_id=member,
                        tool_identity=tool,published_parent=bad)
        fine_members=[row for row in plan['ordered_members'] if row['domain_id']=='entrance_refinement']
        self.assertEqual(len(fine_members),4)
        self.assertTrue(all(row['requires_published_parent']==row['member_id'] for row in fine_members))

    def test_explicit_native_labels_keep_each_actual_rf_response_binding(self):
        from msplatform.adapters.simion.geometry_compiler import compile_geometry
        from msplatform.adapters.simion.frontend import frontend_electrode_maps
        assembly,numerics,compiled,drive,_,_=self.retained_fields()
        changed=copy.deepcopy(numerics)
        changed['electrode_group_native_ids']={name:{group:500-label for group,label in mapping.items()}
            for name,mapping in compiled.frontend_geometry['electrode_bindings'].items()}
        permuted=compile_geometry(admit_split_geometry_facts(assembly),numerics=changed)
        model,plan=self.fields(drive,assembly=assembly,numerics=changed,compiled=permuted)
        rf,_=frontend_electrode_maps(permuted.frontend_geometry)
        self.assertEqual(list(rf),permuted.frontend_geometry['rf_instance_order'])
        for instance,point in zip(rf,plan['field_design']['working_points'][1:-1],strict=True):
            groups=model.document['electrical_projection']['rf_groups'][instance]
            nonzero={key for key,value in point['electrode_voltages_v'].items() if value!=0.}
            self.assertEqual(nonzero,set(groups))
            for key,sign in groups.items():
                self.assertEqual(point['electrode_voltages_v'][key],10000. if sign==1 else -10000.)

    def fields(self, drive=None, *, assembly=None, numerics=None, compiled=None):
        assembly=self.assembly if assembly is None else assembly
        compiled=self.compiled if compiled is None else compiled
        numerics=copy.deepcopy(self.numerics if numerics is None else numerics)
        for domain in numerics['frontend_domains'].values():
            domain['refine_convergence_v']=dict(carrier_off=.001,rf_reference=.002,pulse_delta=.003)
        model=compile_admitted_prepared_model(compiled,assembly['components_resolved'],
            drive=copy.deepcopy(self.drive if drive is None else drive),physics=PHYSICS, split_facts=compiled_split_facts(compiled))
        return model,plan_solve_fields(model,numerics=dict(frontend_domains=numerics['frontend_domains'],rf_reference_voltage_v=10000.), field_facts=admit_split_field_facts(model, rf_reference_voltage_v=(dict(frontend_domains=numerics['frontend_domains'],rf_reference_voltage_v=10000.)).get("rf_reference_voltage_v")))

    def test_waveform_phase_and_clock_change_no_static_field_operator(self):
        model,plan=self.fields()
        drive=copy.deepcopy(self.drive)
        for row in drive['groups']['multipole'].values():
            if row['kind']=='rf':
                row['phase_rad']+=.73
                row['frequency_hz']*=1.7
                row['rf_amplitude_v']*=.5
        drive['clock']['clock_epoch_id']='other_model_epoch'
        drive['clock']['authority_sha256']='B'*64
        drive['pulse']['time_us']+=7.
        changed,other=self.fields(drive)
        self.assertNotEqual(model.document['model_identity_sha256'],changed.document['model_identity_sha256'])
        self.assertEqual(plan['field_design'],other['field_design'])
        for member in ('carrier_off','rf_reference','pulse_delta'):
            self.assertEqual(frontend_field_identity(plan['field_design'],'parent',member_id=member),
                frontend_field_identity(other['field_design'],'parent',member_id=member))

    def test_exact_zero_dc_keeps_signed_reference_and_whole_held_off_omits_pulse(self):
        drive=copy.deepcopy(self.drive)
        for row in drive['groups']['multipole'].values():
            if row['kind']=='rf':
                row.update(common_mode_v=0.,dc_v=0.,rf_amplitude_v=0.)
        drive['pulse']={'mode':'held_off'}
        model,plan=self.fields(drive)
        points=plan['field_design']['working_points']
        self.assertEqual([row['kind'] for row in points],['carrier_off','rf_reference'])
        self.assertNotIn('working_point_id',points[1])
        projection=model.document['electrical_projection']
        self.assertEqual(set(projection['carrier'].values()),{0.})
        self.assertTrue(all(points[0]['electrode_voltages_v'][key]==0. for key in projection['carrier']))
        for key,sign in projection['rf_groups']['multipole'].items():
            self.assertEqual(points[1]['electrode_voltages_v'][key],10000. if sign==1 else -10000.)

    def test_field_author_cannot_change_compiled_grid_or_convergence(self):
        model,_=self.fields()
        for mode in ('bounds','pitch','missing_convergence','nonfinite'):
            domains=copy.deepcopy(self.numerics['frontend_domains'])
            domains['parent']['refine_convergence_v']=dict(carrier_off=.001,rf_reference=.002,pulse_delta=.003)
            if mode=='bounds':domains['parent']['pa_bounds_mm']['x_min']-=1.
            elif mode=='pitch':domains['parent']['cell_mm_xyz']['x']*=2
            elif mode=='missing_convergence':del domains['parent']['refine_convergence_v']['rf_reference']
            else:domains['parent']['refine_convergence_v']['rf_reference']=float('nan')
            with self.subTest(mode=mode),self.assertRaises(ValueError):
                plan_solve_fields(model,numerics=dict(frontend_domains=domains,rf_reference_voltage_v=10000.), field_facts=admit_split_field_facts(model, rf_reference_voltage_v=(dict(frontend_domains=domains,rf_reference_voltage_v=10000.)).get("rf_reference_voltage_v")))


if __name__=='__main__':unittest.main()
