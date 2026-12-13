"""IP–MR generated callback software tests with inert PA and HS1 doubles."""
import copy
import json
import os
import shutil
from pathlib import Path
import subprocess
import tempfile
import unittest

from tests.contracts import test_ip_mr_model as models
from msplatform.adapters.simion.prepared_model import RF_IP_PHYSICS
from msplatform.applications.prepared_model_admission import compile_admitted_prepared_model
from msplatform.adapters.simion.resources import native_resource_path

from msplatform.adapters.simion import rf_tracing_program as renderer
LUA = Path(os.environ.get('SIMION_LUA_EXE') or shutil.which('lua') or shutil.which('lua5.1') or 'C:/Program Files/SIMION-2020/lua.exe')


def render_admitted_rf_controls(model, plan, **options):
    from msplatform.applications.ip_hs1_admission import admit_ip_hs1_render_gas

    return renderer.render_rf_controls(model, plan, hs1_gas=admit_ip_hs1_render_gas(model, plan), **options)


def fixture_hs1_identity(document):
    """Real gas projection for a software-only inert HS1 callback fixture."""
    from msplatform.components.ion_processor.gas_regions import project_ip_baseline, resolve_ip_environment
    from msplatform.contracts.gas import BoxDomain
    root = Path(__file__).resolve().parents[2]
    author = json.loads((root / 'src/msplatform/components/ion_processor/config/gas_environment.json').read_text(encoding='utf8'))
    baseline = document['drive']['ip_schedule']['baseline']
    domain = BoxDomain((-1000., -1000., -1000.), (1000., 1000., 1000.), (True, True, True), (True, True, True))
    environment = resolve_ip_environment(author, baseline, domain=domain).to_dict()
    return dict(environment_instance_id='ion_processor', gas_environment=environment,
                native_gas_view=project_ip_baseline(author, baseline)['gas'],
                numerics=dict(seed=40, hs1_steps_per_mfp=20))


class IpMrProgramTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        models.RfIpMrModelTests.setUpClass()
        cls.model = compile_admitted_prepared_model(models.RfIpMrModelTests.compiled,
            models.RfIpMrModelTests.compiled.components_resolved,
            drive=models.RfIpMrModelTests.drive,physics=RF_IP_PHYSICS)
        cls.three_model = compile_admitted_prepared_model(models.IpMrModelTests.compiled,
            models.IpMrModelTests.compiled.components_resolved,
            drive=models.IpMrModelTests.drive,physics=RF_IP_PHYSICS)

    def fixture(self,root):
        document=self.model.document
        names=list(document['geometry']['frontend_geometry']['asset_components'])
        rows=[row for row in document['native_drive_rows'] if row['kind']=='ip_schedule']
        keys=['carrier']+['ip_'+str(row['schedule_index']) for row in rows]
        if any(row['kind']=='rf' for row in document['native_drive_rows']): keys.append('rf_reference')
        def item(name):
            return dict(grid=dict(origin_mm=[0.,0.,0.],pitch_mm=[1.,1.,1.],dimensions=[3,3,3]),
                records={key:dict(path='C:/inert/'+name+'_'+key,bytes=1,sha256='0'*64,exists=True)
                    for key in ('field_v','field_valid','grid')},ideal_sheet_projection=[])
        groups=[dict(instance_id=row['instance_id'],electrode_group_id=row['electrode_group_id'],
            schedule_index=row['schedule_index'],coefficient='model_drive.evaluate_at.voltage_v') for row in rows]
        rf=next((row for row in document['native_drive_rows'] if row['kind']=='rf'),None)
        rf_identity=(dict(instance_id=rf['instance_id'],waveform=rf['waveform'],frequency_hz=rf['frequency_hz'],
            phase_rad=rf['phase_rad'],coefficient='dimensionless_rf_waveform') if rf else None)
        basis=dict(schema_version=1,role='ip_mr_scalar_basis_binding',
            model_identity_sha256=document['model_identity_sha256'],bases={name:item(name) for name in keys},
            ip_groups=groups,rf=rf_identity)
        hs1={key:str(root/(key+'.lua')) for key in ('vendor_path','bath_path','outer_path')}
        hs1.update(query_frame_id=document['native_frame_id'],numerics=dict(seed=40,hs1_steps_per_mfp=20))
        gas="return {sample=function() return {status='vacuum',pressure_pa=0,temperature_k=300,bulk_velocity_m_s={0,0,0}} end}"
        (root/'bath_path.lua').write_text(gas,encoding='utf8')
        (root/'outer_path.lua').write_text(gas,encoding='utf8')
        row=dict(particle_id=7,instrument_time_us=4.,particle_birth_time_us=4.,velocity_x_m_s=1.,velocity_y_m_s=2.,velocity_z_m_s=3.)
        plan=dict(flight=dict(tracing_kind='ip_mr',maximum_step_us=.001,rf_steps_per_period=80,
                             trajectory_quality=17,grouped=0),rows=[row],absolute_deadlines_us_by_particle_id={7:204.},
            hs1=hs1,observations=dict(plane_observations=[]),propagation=dict(consumed_plane_events=[],stop=None))
        plan['hs1_identity'] = fixture_hs1_identity(document)
        resources={name:native_resource_path(name).read_text(encoding='utf8') for name in
            ('scalar_field_adapter.lua','generic_scalar_field.lua','rf_ip_tracing_hs1.lua')}
        resources['rf_ip_tracing_hs1.lua']=resources['rf_ip_tracing_hs1.lua'].replace('adjustable ','')
        return basis,names,plan,resources

    def test_four_asset_callback(self):
        self.exercise(self.model)

    def test_three_asset_callback(self):
        self.exercise(self.three_model)

    def exercise(self,model):
        self.model=model
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);basis,names,plan,resources=self.fixture(root)
            bindings=copy.deepcopy(basis)
            for name,item in bindings['bases'].items():
                item['refinement_windows']=[]
                for window in ('first','second'):
                    level=copy.deepcopy(item)
                    level.pop('refinement_windows',None)
                    level.update(name=window,active_box_mm=[[.5,1.5]]*3);level['grid'].update(origin_mm=[-1.,-1.,-1.],dimensions=[5,5,5])
                    for key,record in level['records'].items(): record['path']='C:/inert/'+name+'_'+window+'_'+key
                    item['refinement_windows'].append(level)
            before=copy.deepcopy((bindings,plan,names))
            missing_resource = dict(resources)
            missing_resource.pop('generic_scalar_field.lua')
            with self.assertRaisesRegex(ValueError, 'scalar resources'):
                render_admitted_rf_controls(self.model,plan,assets={},native_sources=missing_resource,
                    scalar_bindings=bindings,slot_domains=[*names,None])
            result=render_admitted_rf_controls(self.model,plan,assets={},native_sources=resources,
                scalar_bindings=bindings,slot_domains=[*names,None])
            with self.assertRaisesRegex(ValueError, 'requires an admitted gas view'):
                renderer.render_rf_controls(self.model, plan, assets={}, native_sources=resources,
                    scalar_bindings=bindings, slot_domains=[*names, None])
            for mutation in ('missing_identity', 'wrong_instance', 'wrong_frame', 'wrong_view', 'wrong_environment'):
                invalid_plan = copy.deepcopy(plan)
                if mutation == 'missing_identity':
                    del invalid_plan['hs1_identity']
                elif mutation == 'wrong_instance':
                    invalid_plan['hs1_identity']['environment_instance_id'] = 'other'
                elif mutation == 'wrong_frame':
                    invalid_plan['hs1']['query_frame_id'] = 'other'
                elif mutation == 'wrong_view':
                    invalid_plan['hs1_identity']['native_gas_view']['mass_amu'] *= 2
                else:
                    invalid_plan['hs1_identity']['gas_environment']['species_data'][0]['mass_amu'] *= 2
                with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                    render_admitted_rf_controls(self.model, invalid_plan, assets={}, native_sources=resources,
                        scalar_bindings=bindings, slot_domains=[*names,None])
            self.assertEqual((bindings,plan,names),before)
            self.assertEqual(len(result['immutable_input_records']),(17 if 'rf_reference' in bindings['bases'] else 16)*9)
            self.assertIn('ip_mr_scalar(instance,ion_px_mm,ion_py_mm,ion_pz_mm,single_flight_instrument_time_us())',result['program'])
            bad=copy.deepcopy(bindings);bad['bases'].pop('ip_1')
            with self.assertRaisesRegex(ValueError,'coverage'):render_admitted_rf_controls(self.model,plan,assets={},native_sources=resources,scalar_bindings=bad,slot_domains=[*names,None])
            with self.assertRaisesRegex(ValueError,'slot domains'):render_admitted_rf_controls(self.model,plan,assets={},native_sources=resources,scalar_bindings=bindings,slot_domains=[names[0]]*len(names)+[None])
            with self.assertRaisesRegex(ValueError,'slot domains'):render_admitted_rf_controls(self.model,plan,assets={},native_sources=resources,scalar_bindings=bindings,slot_domains=names)
            changed=copy.deepcopy(bindings);changed['ip_groups'][0]['schedule_index']=2
            with self.assertRaisesRegex(ValueError,'group/index'):render_admitted_rf_controls(self.model,plan,assets={},native_sources=resources,scalar_bindings=changed,slot_domains=[*names,None])
            unadmitted=copy.deepcopy(bindings);unadmitted['model_identity_sha256']='0'*64
            with self.assertRaisesRegex(ValueError,'matching admitted'):render_admitted_rf_controls(self.model,plan,assets={},native_sources=resources,scalar_bindings=unadmitted,slot_domains=[*names,None])
            if 'rf_reference' in bindings['bases']:
                import json
                from msplatform.adapters.simion.model_types import CompiledPreparedModel
                from msplatform.io.file_identity import canonical_json_sha256
                changed_document = self.model.document
                rf_rows = [row for row in changed_document['native_drive_rows'] if row['kind'] == 'rf']
                self.assertGreater(len(rf_rows), 1)
                rf_rows[1]['phase_rad'] += 0.25
                changed_document.pop('model_identity_sha256')
                changed_document['model_identity_sha256'] = canonical_json_sha256(changed_document).lower()
                changed_model = CompiledPreparedModel(json.dumps(changed_document))
                changed_binding = copy.deepcopy(bindings)
                changed_binding['model_identity_sha256'] = changed_document['model_identity_sha256']
                with self.assertRaisesRegex(ValueError, 'one admitted RF reference'):
                    render_admitted_rf_controls(changed_model,plan,assets={},native_sources=resources,
                        scalar_bindings=changed_binding,slot_domains=[*names,None])
            self.assertTrue(LUA.is_file())
            prefix = r'''
segment={}; simion={pas={},experimental={},wb={instances={}}}
function simion.workbench_program() end
function simion.early_access() end
local calls=0;local chosen_first=0;local chosen_second=0;local invalid=false;local invalid_path=nil;local init_count=0;local seeds={}
function seed(n) seeds[#seeds+1]=n end
function simion.pas:open(path)
 local n=(path:find('_first_',1,true) or path:find('_second_',1,true)) and 5 or 3
 return {path=path,symmetry='3dplanar',nx=n,ny=n,nz=n,dx_mm=1,dy_mm=1,dz_mm=1,debug_max_voltage=100,
  potential=function(self) if path:find('_field_valid',1,true) and (invalid or path==invalid_path) then return 0 end return 1 end,
  potential_vc=function() return 1 end,electrode=function() end}
end
simion.experimental.field_array=function(t) return {efield=function() calls=calls+1;if t.V.path:find('_first_',1,true) then chosen_first=chosen_first+1 elseif t.V.path:find('_second_',1,true) then chosen_second=chosen_second+1 end;return 1,2,3 end} end
local hs={segment={}}
function hs.reset_run_state() end
function hs.bound_parameters() return {gas_mass_amu=_gas_mass_amu,temperature_k=_temperature_k,pressure_pa=_pressure_pa,
 sigma_m2=_sigma_m2,mean_free_path_mm=_mean_free_path_mm,steps_per_mfp=_steps_per_MFP,random_seed=_random_seed,
 mark_collisions=_mark_collisions,trace_level=_trace_level} end
function hs.segment.initialize() init_count=init_count+1 end
function hs.segment.tstep_adjust() end
function hs.segment.other_actions() end
function hs.segment.terminate() end
function simion.import()
 segment.initialize=hs.segment.initialize;segment.tstep_adjust=hs.segment.tstep_adjust
 segment.other_actions=hs.segment.other_actions;segment.terminate=hs.segment.terminate
 return hs
end
ion_number=1;ion_time_of_flight=0;ion_instance=1;ion_px_mm=1;ion_py_mm=1;ion_pz_mm=1
ion_vx_mm=0;ion_vy_mm=0;ion_vz_mm=0;ion_mass=100;ion_charge=1;ion_splat=0;ion_time_step=.001
simion.wb.instances[1]={scale=2,pa={dx_mm=.5,dy_mm=1,dz_mm=2},wb_to_pa_orient=function(self,x,y,z) return y,-x,z end}
adj_elect=setmetatable({}, {__newindex=function() error("background fast_adjust wrote electrode") end})
simion.wb.instances[2]={scale=1,pa={dx_mm=1,dy_mm=1,dz_mm=1},wb_to_pa_orient=function(self,x,y,z) return x,y,z end}
for i=3,BG_INDEX do simion.wb.instances[i]=simion.wb.instances[2] end
'''
            suffix = r'''
segment.initialize_run();assert(init_count==1 and seeds[#seeds]==40)
assert(_gas_mass_amu==EXPECTED_GAS.mass_amu and _temperature_k==EXPECTED_GAS.temperature_k)
assert(_sigma_m2==EXPECTED_GAS.cross_section_m2 and _mean_free_path_mm==EXPECTED_GAS.mean_free_path_mm)
ion_instance=BG_INDEX;segment.fast_adjust();ion_instance=1
segment.initialize();segment.tstep_adjust();segment.tstep_adjust()
assert(init_count==2 and seeds[#seeds]==46)
calls=0;segment.efield_adjust();assert(calls==EXPECTED_SUPPORTS);assert(chosen_first==EXPECTED_SUPPORTS and chosen_second==0)
local x1,y1,z1=ion_dvoltsx_gu,ion_dvoltsy_gu,ion_dvoltsz_gu
ion_instance=2;calls=0;segment.efield_adjust();assert(calls==EXPECTED_SUPPORTS)
local x2,y2,z2=ion_dvoltsx_gu,ion_dvoltsy_gu,ion_dvoltsz_gu
for slot=3,BG_INDEX do ion_instance=slot;calls=0;segment.efield_adjust();assert(calls==EXPECTED_SUPPORTS) end
ion_instance=2
assert(math.abs(x1-2*x2)<1e-8 and math.abs(y1+2*x2)<1e-8 and math.abs(z1-4*z2)<1e-8)
local schedule=rf_model_config.ip_schedule.baseline.schedule
local edges={schedule.capture_end_us,schedule.transfer_end_us,schedule.lift_end_us,schedule.terminal_us}
for _,edge in ipairs(edges) do
 if edge>=4 then
  for _,time in ipairs({edge-1e-7,edge,edge+1e-7}) do
   ion_time_of_flight=time-4;calls=0;segment.efield_adjust();assert(calls==EXPECTED_SUPPORTS)
   local total=1;local values=rf_consumer.evaluate_at(time)
   for i,row in ipairs(rf_model_config.groups) do if row.kind=='ip_schedule' then total=total+values[i].voltage_v end end
   if RF_PRESENT then
    for _,row in ipairs(rf_model_config.groups) do if row.kind=='rf' then
      local wave=rf_kernel.compile_physical{waveform=row.waveform,frequency_hz=row.frequency_hz,phase_rad=row.phase_rad,rf_amplitude_v=1,rf_scale=1}
      total=total+wave.differential_at(time);break end end
   end
   assert(math.abs(ion_dvoltsx_gu+total)<1e-7*(1+math.abs(total)))
  end
 end
end
local values=rf_consumer.evaluate_at(single_flight_instrument_time_us());local zero_index=nil
for i,row in ipairs(rf_model_config.groups) do if row.kind=='ip_schedule' and values[i].voltage_v==0 then zero_index=row.schedule_index;break end end
assert(zero_index,"fixture must expose a zero IP coefficient")
if zero_index then
 invalid_path='C:/inert/ip_'..zero_index..'_first_field_valid'
 local ok,err=pcall(segment.efield_adjust);assert(not ok and string.find(err,'V_SUPPORT_UNKNOWN',1,true));invalid_path=nil
end
invalid=true;local ok,err=pcall(segment.efield_adjust);assert(not ok and string.find(err,'V_SUPPORT_UNKNOWN',1,true))
invalid=false;ion_instance=99;ok,err=pcall(segment.efield_adjust);assert(not ok and string.find(err,'selected instance required',1,true))
ion_time_of_flight=0;segment.initialize_run();segment.initialize();segment.tstep_adjust();assert(seeds[#seeds]==46)
print('IP_MR_PROGRAM_INERT_LUA=PASS')
'''
            # Compare the two actual composers on identical admitted bindings.
            from msplatform.adapters.simion.ip_mr_field_transport import project_ip_mr_bindings
            from msplatform.adapters.simion.lua_serialization import lua_value
            terms, _ = project_ip_mr_bindings(self.model.document, bindings)
            legacy = dict(carrier=terms['bases'][0]['binding'], ip_unit_volt=[])
            for term in terms['bases'][1:]:
                coefficient = term['coefficient']
                if coefficient['kind'] == 'scientific_group_voltage':
                    legacy['ip_unit_volt'].append(dict(instance_id=coefficient['instance_id'],
                        electrode_group_id=coefficient['electrode_group_id'], binding=term['binding']))
                else:
                    legacy['rf_reference'] = dict(binding=term['binding'], signature=dict(
                        waveform=coefficient['waveform'], frequency_hz=coefficient['frequency_hz'],
                        phase_rad=coefficient['phase_rad'], phase_reference_instrument_time_us=0))
            legacy_source = native_resource_path('ip_mr_scalar_field.lua').read_text(encoding='utf8')
            suffix += '\nlocal legacy_module=(function()\n' + legacy_source + '\nend)()\n'
            suffix += 'local legacy=legacy_module.new(ip_mr_scalar_adapter,rf_consumer,rf_kernel,' + lua_value(legacy) + ')\n'
            suffix += r'''
local schedule=rf_model_config.ip_schedule.baseline.schedule
local points={0,1,schedule.capture_end_us,schedule.transfer_end_us,schedule.lift_end_us,schedule.terminal_us}
for _,row in ipairs(rf_model_config.groups) do
 if row.kind=='rf' then points[#points+1]=0.25e6/row.frequency_hz;points[#points+1]=0.5e6/row.frequency_hz;break end
end
for _,edge in ipairs(points) do
 for _,time in ipairs({edge-1e-7,edge,edge+1e-7}) do
  local a,b,c=legacy(simion.wb.instances[2],1,1,1,time)
  local x,y,z=ip_mr_scalar(simion.wb.instances[2],1,1,1,time)
  assert(a==x and b==y and c==z,'legacy/generic callback differs')
 end
end
'''
            suffix='local EXPECTED_GAS='+lua_value(plan['hs1_identity']['native_gas_view'])+'\n'+suffix
            suffix=suffix.replace('EXPECTED_SUPPORTS',str(17 if 'rf_reference' in bindings['bases'] else 16)).replace('RF_PRESENT','true' if 'rf_reference' in bindings['bases'] else 'false').replace('BG_INDEX',str(len(names)+1))
            prefix=prefix.replace('BG_INDEX',str(len(names)+1))
            script=root/'check.lua';script.write_text(prefix+result['program']+suffix,encoding='utf8')
            run=subprocess.run([str(LUA),str(script)],cwd=root,capture_output=True,text=True,encoding='utf8',timeout=30,check=False)
            self.assertEqual(run.returncode,0,run.stdout+run.stderr)
            self.assertIn('IP_MR_PROGRAM_INERT_LUA=PASS',run.stdout)
            # Actual generated IP–MR Program, committed samples and original mother census.
            import json
            from msplatform.applications.simion_tracing_execution import collect_tracing_logs
            plan2=copy.deepcopy(plan)
            plan2['flight']['observation_times_us']=[4.25]
            source=[]
            for pid in (7,91):
                row=dict(particle_id=pid,instrument_time_us=4.,particle_birth_time_us=4.,mass_amu=100.,charge_state=1,
                         position_x_mm=1.,position_y_mm=1.,position_z_mm=1.,velocity_x_m_s=1.,velocity_y_m_s=2.,velocity_z_m_s=3.)
                source.append(row)
            plan2['rows']=source
            plan2['absolute_deadlines_us_by_particle_id']={7:5.,91:4.5}
            resources2=dict(resources,**{'rf_tracing.lua':native_resource_path('rf_tracing.lua').read_text(encoding='utf8')})
            rendered=render_admitted_rf_controls(self.model,plan2,assets={},native_sources=resources2,
                scalar_bindings=bindings,slot_domains=[*names,None])
            from msplatform.adapters.simion.terminal_recording import append_terminal_recorder, parse_terminal_wire
            recorded=append_terminal_recorder(rendered['program'],recorder_source=native_resource_path('native_terminal_recording.lua').read_text(encoding='utf8'),native_run='test-ip-mr')
            continuation=r"""
ion_run=1;ion_time_of_birth=0
segment.initialize_run()
for ion=1,2 do
 ion_number=ion;ion_instance=1;ion_splat=0;ion_time_of_flight=0;ion_mass=100;ion_charge=1
 ion_px_mm=1;ion_py_mm=1;ion_pz_mm=1;ion_vx_mm=.001;ion_vy_mm=.002;ion_vz_mm=.003
 segment.initialize()
end
for ion=1,2 do
 ion_number=ion;ion_instance=1;ion_splat=0;ion_time_of_flight=.5;ion_px_mm=2
 segment.tstep_adjust();segment.other_actions()
end
ion_number=1;local ok,why=pcall(segment.tstep_adjust)
assert(not ok and tostring(why):find('interleaved particle stream is unsupported',1,true))
for ion=1,2 do
 ion_number=ion;ion_instance=1;ion_splat=ion==1 and 0 or 1
 if ion==1 then assert(ion_splat==0);ion_time_of_flight=0;ion_px_mm=1
 else assert(ion_splat==1);ion_time_of_flight=.4;ion_px_mm=1.8 end
 segment.terminate()
end
assert(seeds[#seeds-1]==46 and seeds[#seeds]==130,'original particle HS1 seed differs')
print('status,Fly completed. 2 splats')
"""
            actual=root/'ip_mr_collect.lua';actual.write_text(prefix+recorded+continuation,encoding='utf8')
            flown=subprocess.run([str(LUA),str(actual)],cwd=root,capture_output=True,text=True,encoding='utf8',timeout=30)
            self.assertEqual(flown.returncode,0,flown.stdout+flown.stderr)
            for ion,pid in ((1,7),(2,91)):
                evidence=parse_terminal_wire(flown.stdout.splitlines(),native_run='test-ip-mr',ion=ion,particle_id=pid)
                self.assertEqual(evidence['status'],'recorded_v1')
                terminal=next(row for row in evidence['records'] if row['event']=='terminate')
                self.assertEqual((terminal['ion'],terminal['particle_id'],terminal['ion_run']),(ion,pid,1))
                self.assertEqual(terminal['source_origin_us'],4.)
                self.assertEqual(terminal['instrument_time_us'],4.+terminal['raw_tof_us'])
                self.assertTrue(all(terminal[k] is not None for k in ('x_mm','y_mm','z_mm','vx_mm_per_us','vy_mm_per_us','vz_mm_per_us')))
            log=root/'ip_mr_collect.log';log.write_text(flown.stdout,encoding='utf8')
            provenance=dict(state_kind='source_birth',execution_particle_ids=[7,91],mother_particle_ids=[7,91],
                mother_records=[dict(particle_id=pid,particle_birth_time_us=4.) for pid in (7,91)],
                mother_fates=[dict(particle_id=pid,status='not_propagated') for pid in (7,91)],
                clock_authority_sha256='A'*64,clock_records={})
            batch=dict(source_row_range=[1,2],expected_particle_ids=[7,91],build_metadata=rendered['build_metadata'])
            result=collect_tracing_logs([log],source_rows={r['particle_id']:r for r in source},
                source_provenance=provenance,flight=plan2['flight'],batches=[batch])
            self.assertEqual(result['tracing_kind'],'ip_mr')
            self.assertEqual(result['census']['mother_particle_ids'],[7,91])
            outcomes=result['census']['terminal_taxonomy']['particle_outcomes']
            self.assertEqual([r['category'] for r in outcomes],['unknown_native_terminal','programmatic_deadline_stop'])
            self.assertEqual(outcomes[1]['terminal_instrument_time_us'],4.4)
            self.assertEqual(outcomes[1]['request_boundary']['instrument_time_us'],4.5)
            self.assertEqual([(r['particle_id'],r['instrument_time_us']) for r in result['native_shared_states']],[(91,4.25)])
            self.assertFalse(result['census']['unknown_is_loss'])
            self.assertEqual(result['mr_observations']['status'],'not_recorded')
            # A later callback contact is retained separately from the cached terminal;
            # terminal ion_splat is unavailable and is never used as contact proof.
            contact_case=continuation.replace("if ion==1 then assert(ion_splat==0)", "if ion==2 then ion_splat=-1;segment.other_actions() end\n if ion==1 then assert(ion_splat==0)")
            contact_case=contact_case.replace("else assert(ion_splat==1);ion_time_of_flight=.4", "else assert(ion_splat==-1);ion_time_of_flight=.4")
            contact_case=contact_case.replace(" segment.terminate()", " ion_splat=nil;segment.terminate()")
            actual.write_text(prefix+rendered['program']+contact_case,encoding='utf8')
            contact_run=subprocess.run([str(LUA),str(actual)],cwd=root,capture_output=True,text=True,encoding='utf8',timeout=30)
            self.assertEqual(contact_run.returncode,0,contact_run.stdout+contact_run.stderr)
            log.write_text(contact_run.stdout,encoding='utf8')
            contact_result=collect_tracing_logs([log],source_rows={r['particle_id']:r for r in source},source_provenance=provenance,flight=plan2['flight'],batches=[batch])
            fact=contact_result['census']['terminal_taxonomy']['particle_outcomes'][1]
            self.assertEqual(fact['category'],'unknown_native_terminal')
            self.assertEqual(fact['native_preaction_contact']['reason'],'native_splat_minus_one')
            self.assertEqual(fact['terminal_splat_availability'],'not_read')
            self.assertIsNone(fact['terminal_splat'])
            self.assertEqual(fact['request_boundary']['instrument_time_us'],4.5)
            log.write_text(flown.stdout,encoding='utf8')
            for fault,step in [('equal_time_conflict','ion_time_of_flight=.6;ion_px_mm=2.2;segment.other_actions();ion_px_mm=2.3'),('callback_before_pending','ion_time_of_flight=.6;ion_px_mm=2.2;segment.other_actions();ion_time_of_flight=.3;ion_px_mm=1.6')]:
                fault_case=continuation.replace("if ion==1 then assert(ion_splat==0)", "if ion==2 then "+step+";segment.other_actions() end\n if ion==1 then assert(ion_splat==0)")
                actual.write_text(prefix+rendered['program']+fault_case,encoding='utf8')
                fault_run=subprocess.run([str(LUA),str(actual)],cwd=root,capture_output=True,text=True,encoding='utf8',timeout=30)
                self.assertEqual(fault_run.returncode,0,fault_run.stdout+fault_run.stderr)
                log.write_text(fault_run.stdout,encoding='utf8')
                fault_result=collect_tracing_logs([log],source_rows={r['particle_id']:r for r in source},source_provenance=provenance,flight=plan2['flight'],batches=[batch])
                self.assertFalse(fault_result['observation_complete'])
                self.assertEqual(fault_result['observation_incomplete'][91],fault)
                self.assertEqual(fault_result['census']['mother_particle_ids'],[7,91])
                self.assertEqual(len(fault_result['native_terminals']),2)
                self.assertEqual(fault_result['native_shared_states'],[])
                self.assertEqual(len(fault_result['uncommitted_observations']['shared']),1)
                self.assertFalse(any(row['event']=='shared' for row in fault_result['canonical_events']))
            log.write_text(flown.stdout,encoding='utf8')
            altered=copy.deepcopy(provenance);altered['mother_particle_ids']=[7]
            with self.assertRaisesRegex(ValueError,'complete original birth cohort'):
                collect_tracing_logs([log],source_rows={r['particle_id']:r for r in source},
                    source_provenance=altered,flight=plan2['flight'],batches=[batch])
            rows=[json.loads(line.split('RF_NATIVE_STATE_V1:',1)[1]) for line in flown.stdout.splitlines() if 'RF_NATIVE_STATE_V1:' in line]
            future=next(row for row in rows if row['event']=='shared');future['instrument_time_us']=4.75
            bad=flown.stdout.replace(next(line for line in flown.stdout.splitlines() if 'RF_NATIVE_STATE_V1:' in line and '"event":"shared"' in line),
                                     'RF_NATIVE_STATE_V1: '+json.dumps(future))
            log.write_text(bad,encoding='utf8')
            with self.assertRaisesRegex(ValueError,'shared observation exceeds native lifetime'):
                collect_tracing_logs([log],source_rows={r['particle_id']:r for r in source},
                    source_provenance=provenance,flight=dict(plan2['flight'],observation_times_us=[4.75]),batches=[batch])
            # The same generated Program uses the canonical provider plane math.
            from msplatform.contracts.rigid_transform import RigidTransform, PlaneSurface
            composition=self.model.document['geometry']['frontend_geometry']['composition_plan']
            connection=next(item for item in composition['composition']['connections'] if item['connection_id']=='ip_to_mr')
            provider=connection['upstream']['instance_id'];port_id=connection['upstream']['port_id']
            component=composition['components'][provider]
            pose=next(item['transform'] for item in composition['composition']['instances'] if item['instance_id']==provider)
            port=component['ports'][port_id]
            plane=RigidTransform.from_contract(pose).transform_plane(PlaneSurface(component['local_frame_id'],tuple(port['center_mm']),tuple(port['outward_normal'])))
            center=list(plane.center_mm);normal=list(plane.normal)
            definition=dict(schema_version=1,observation_id='ip_mr_port',source_instance_id=provider,port_id=port_id,max_records=10)
            for row in source:
                for index,axis in enumerate('xyz'):
                    row['position_'+axis+'_mm']=center[index]-.25*normal[index]
                    row['velocity_'+axis+'_m_s']=1000*normal[index]
            plan2['observations']['plane_observations']=[definition]
            rendered=render_admitted_rf_controls(self.model,plan2,assets={},native_sources=resources2,
                scalar_bindings=bindings,slot_domains=[*names,None])
            from msplatform.adapters.simion.tracing_program import _lua_value
            plane_case=r"""
local center=__CENTER__;local normal=__NORMAL__
segment.initialize_run()
for ion=1,2 do
 ion_number=ion;ion_instance=1;ion_splat=0;ion_time_of_flight=0;ion_mass=100;ion_charge=1
 ion_px_mm=center[1]-.25*normal[1];ion_py_mm=center[2]-.25*normal[2];ion_pz_mm=center[3]-.25*normal[3]
 ion_vx_mm=normal[1];ion_vy_mm=normal[2];ion_vz_mm=normal[3];segment.initialize()
 ion_time_of_flight=.5;ion_px_mm=center[1]+.25*normal[1];ion_py_mm=center[2]+.25*normal[2];ion_pz_mm=center[3]+.25*normal[3]
 segment.other_actions()
 if ion==1 then ion_time_of_flight=0;ion_px_mm=center[1]-.25*normal[1];ion_py_mm=center[2]-.25*normal[2];ion_pz_mm=center[3]-.25*normal[3]
 else ion_time_of_flight=.4;ion_px_mm=center[1]+.15*normal[1];ion_py_mm=center[2]+.15*normal[2];ion_pz_mm=center[3]+.15*normal[3] end
 segment.terminate()
end
print('status,Fly completed. 2 splats')
""".replace('__CENTER__',_lua_value(center)).replace('__NORMAL__',_lua_value(normal))
            actual.write_text(prefix+rendered['program']+plane_case,encoding='utf8')
            flown=subprocess.run([str(LUA),str(actual)],cwd=root,capture_output=True,text=True,encoding='utf8',timeout=30)
            self.assertEqual(flown.returncode,0,flown.stdout+flown.stderr)
            log.write_text(flown.stdout,encoding='utf8')
            batch['build_metadata']=rendered['build_metadata']
            result=collect_tracing_logs([log],source_rows={r['particle_id']:r for r in source},
                source_provenance=provenance,flight=plan2['flight'],batches=[batch])
            planes=result['plane_observations']['rows']
            self.assertEqual([r['particle_id'] for r in planes],[91])
            self.assertAlmostEqual(planes[0]['instrument_time_us'],4.25)
            self.assertEqual(planes[0]['step_end_instrument_time_us'],4.4)
