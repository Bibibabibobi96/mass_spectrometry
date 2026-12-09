"""Portable callback double; no SIMION/native qualification is claimed."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

LUA = r'''
local recorder=assert(loadfile(arg[1]))()
local order={}
segment={
 initialize_run=function() order[#order+1]='run' end,
 initialize=function() order[#order+1]='init';ion_px_mm=1 end,
 other_actions=function() order[#order+1]='action';ion_splat=5;ion_px_mm=ion_px_mm+1;return 'ok',nil,'tail' end,
 terminate=function() order[#order+1]='terminate' end,
}
local block_splat=false
setmetatable(_G,{__index=function(_,key) if block_splat and key=='ion_splat' then error('terminate read ion_splat') end end})
ion_number=1;ion_run=1;sim_grouped=0;ion_time_of_birth=12.5;ion_time_of_flight=0
ion_time_step=.1;ion_instance=2;ion_px_mm=0;ion_py_mm=3;ion_pz_mm=4
ion_vx_mm=5;ion_vy_mm=6;ion_vz_mm=nil;ion_splat=0
recorder.install(segment,{native_run='run-"A',particle_id=function() return 91 end,
 source_origin_us=function() return 100 end,pipeline_clock_us=function() return 200 end,
 instrument_time_us=function() return 300 end})
segment.initialize_run();segment.initialize()
ion_time_of_flight=8;local a,b,c=segment.other_actions();assert(a=='ok' and b==nil and c=='tail')
ion_splat=0;ion_time_of_flight=10;segment.other_actions()
ion_time_of_flight=9;ion_px_mm=99;ion_py_mm=88;ion_pz_mm=77;ion_vx_mm=66;ion_vy_mm=55;ion_vz_mm=44
ion_splat=nil;block_splat=true;segment.terminate();block_splat=false
assert(table.concat(order,',')=='run,init,action,action,terminate')
ion_run=2;ion_splat=0;ion_time_of_birth=20;ion_time_of_flight=0
segment.initialize_run();segment.initialize();ion_splat=nil;block_splat=true;segment.terminate();block_splat=false
assert(order[#order]=='terminate')
segment.initialize_run();ion_run=3;ion_splat=0;segment.initialize();ion_run=4;segment.initialize()
ion_splat=nil;block_splat=true;segment.terminate();ion_run=3;segment.terminate();block_splat=false
ion_run=0;ion_splat=0;local valid=pcall(segment.initialize);assert(not valid)
local failing={initialize=function() end,other_actions=function() error('original failure') end}
recorder.install(failing,{native_run='fail',particle_id=function() return 91 end,
 source_origin_us=function() return nil end,pipeline_clock_us=function() return nil end,
 instrument_time_us=function() return nil end})
ion_run=3;ion_splat=0;failing.initialize();local ok,err=pcall(failing.other_actions)
assert(not ok and string.find(err,'original failure',1,true))
for _,bad in ipairs({0/0,1/0,-1/0}) do
  local invalid={}
  recorder.install(invalid,{native_run='invalid',particle_id=function() return 91 end,
    source_origin_us=function() return nil end,pipeline_clock_us=function() return nil end,
    instrument_time_us=function() return nil end})
  ion_run=5;ion_px_mm=bad;invalid.initialize()
  local accepted,reason=pcall(invalid.terminate)
  assert(not accepted and string.find(reason,'nonfinite field: x_mm',1,true))
end
io.write('RECORDER_TEST_PASS\n')
'''

ENERGY_LUA = r'''
local recorder=assert(loadfile(arg[1]))()
local speed_seen,mass_seen
simion={speed_to_ke=function(speed,mass) speed_seen,mass_seen=speed,mass;return speed*mass end,
        ke_to_speed=function(energy,mass) return energy/mass end}
ion_ke=99999
assert(recorder.kinetic_energy_ev(3,4,12,2)==26 and speed_seen==13 and mass_seen==2)
assert(recorder.launch_energy_reference_ev(26,2,{0,0,1})==26)
simion.speed_to_ke=nil
assert(not pcall(recorder.kinetic_energy_ev,3,4,12,2))
simion.speed_to_ke=function(speed,mass) return speed*mass end
simion.ke_to_speed=nil
assert(not pcall(recorder.launch_energy_reference_ev,26,2,{0,0,1}))
print('ENERGY_ADAPTER_TEST_PASS')
'''

DIAGNOSTIC_LUA = r'''
segment={}
simion={workbench_program=function() end,early_access=function() end,
 speed_to_ke=function(speed,mass) return speed*mass end,
 ke_to_speed=function(energy,mass) return energy/mass+0.125 end,wb={instances={{}}}}
ion_instance=1
ion_number=1;ion_mass=2;ion_charge=1;ion_time_of_flight=0;ion_px_mm=0;ion_py_mm=280;ion_pz_mm=0
ion_vx_mm=0;ion_vy_mm=0;ion_vz_mm=13.125;ion_ke=99999;ion_splat=0
assert(loadfile(arg[1]))()
assert(sim_relativity==0)
segment.initialize_run();segment.initialize()
ion_vz_mm=12
local ok,why=pcall(segment.initialize)
assert(not ok and string.find(why,'launch energy differs',1,true))
ion_vz_mm=13.125;segment.initialize()
ion_pz_mm=1;ion_time_of_flight=1;segment.other_actions()
ion_vz_mm=-13.125;ion_time_of_flight=2;segment.other_actions()
ion_pz_mm=-1;ion_time_of_flight=3;segment.other_actions()
ion_vz_mm=13.125;ion_time_of_flight=4;segment.other_actions()
ion_pz_mm=1;ion_time_of_flight=5;segment.other_actions()
assert(ion_splat==1)
segment.terminate()
print('DIAGNOSTIC_CALLBACK_TEST_PASS')
'''

L1_DIAGNOSTIC_LUA = r'''
segment={}
simion={workbench_program=function() end,early_access=function() end,
 speed_to_ke=function(speed,mass) return speed*mass end,
 ke_to_speed=function(energy,mass) return energy/mass end,wb={instances={{}}}}
ion_instance=1
ion_mass=2;ion_charge=1;ion_px_mm=0;ion_py_mm=280;ion_ke=99999
assert(loadfile(arg[1]))();segment.initialize_run()
for n=1,10 do
 ion_number=n;ion_time_of_flight=0;ion_pz_mm=0;ion_vx_mm=0;ion_vy_mm=0;ion_vz_mm=13;ion_splat=0
 segment.initialize()
 ion_pz_mm=1;ion_time_of_flight=1;segment.other_actions()
 ion_vz_mm=-13;ion_time_of_flight=2;segment.other_actions()
 ion_pz_mm=-1;ion_time_of_flight=3;segment.other_actions()
 ion_vz_mm=13;ion_time_of_flight=4;segment.other_actions()
 ion_pz_mm=1;ion_time_of_flight=5;segment.other_actions();assert(ion_splat==1);segment.terminate()
end
print('Fly completed. 10 splats')
'''


class NativeTerminalRecordingTests(unittest.TestCase):
    def test_energy_helpers_and_mirror_callback_use_independent_source(self):
        lua = os.environ.get('SIMION_LUA_EXE') or shutil.which('lua5.1') or shutil.which('lua')
        if not lua:
            self.skipTest('Lua 5.1 provider unavailable')
        resources = Path(__file__).resolve().parents[2] / 'src/msplatform/adapters/simion/resources'
        recorder = resources / 'native_terminal_recording.lua'
        diagnostic = resources / 'mr_mirror_diagnostic.lua'
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            script = root / 'energy.lua'
            script.write_text(ENERGY_LUA, encoding='utf-8')
            result = subprocess.run([str(lua), str(script), str(recorder)], cwd=root,
                                    capture_output=True, text=True, encoding='utf-8', timeout=30, check=False)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('ENERGY_ADAPTER_TEST_PASS', result.stdout)
            program = root / 'mirror.lua'
            shutil.copyfile(diagnostic, program)
            shutil.copyfile(recorder, root / 'mirror.native_terminal_recording.lua')
            (root / 'mirror.scalar_field_adapter.lua').write_text('return function() return function() return 0,0,0 end end', encoding='utf-8')
            (root / 'mirror.operating_point.lua').write_text("""return {schema_version=1,role='mr_mirror_native_diagnostic',
 dynamics={kinematics='nonrelativistic',relativity=0},probe_kind='period',maximum_step_us=1,maximum_flight_us=10,
 trajectory_quality=1,static_field={mode='native_static_pa'},instance_routing={parent_index=1,windows={}},probe_contract={schema_version=2,
 role='mrtof_bare_mirror_real_field_period_probe',status='prepared',particle_mass_th=2,particle_charge_e=1,
 particles={{particle_id=1,time_of_birth_us=0,target_energy_ev=26,position_project_mm={0,280,0},direction_project={0,0,1}}}}}""", encoding='utf-8')
            # Test first-match active boxes independent of native priority order.
            base_controls = (root / 'mirror.operating_point.lua').read_text(encoding='utf-8')
            routed_controls = base_controls.replace(
                "instance_routing={parent_index=1,windows={}}",
                "instance_routing={parent_index=1,windows={{instance_index=3,active_box_mm={{-1,1},{279,281},{100,329}}},{instance_index=2,active_box_mm={{-1,1},{279,281},{-99,99}}}}}")
            (root / 'mirror.operating_point.lua').write_text(routed_controls, encoding='utf-8')
            routing = root / 'routing.lua'
            routing.write_text("""segment={}
simion={workbench_program=function() end,early_access=function() end,wb={instances={{},{},{}}}}
assert(loadfile(arg[1]))()
ion_px_mm=0;ion_py_mm=280
for _,case in ipairs({{99.5,1},{100,3},{99,2},{-99,2},{0,2}}) do
 ion_pz_mm=case[1]
 for _,permutation in ipairs({{1,2,3},{3,2,1},{2,1,3}}) do
  local kept={}
  for _,candidate in ipairs(permutation) do ion_instance=candidate;segment.instance_adjust();if ion_instance~=0 then kept[#kept+1]=ion_instance end end
  assert(#kept==1 and kept[1]==case[2])
 end
end
ion_instance=4;assert(not pcall(segment.instance_adjust))
print('REGIONAL_ROUTE_TEST_PASS')
""", encoding='utf-8')
            result = subprocess.run([str(lua), str(routing), str(program)], cwd=root,
                                    capture_output=True, text=True, encoding='utf-8', timeout=30, check=False)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('REGIONAL_ROUTE_TEST_PASS', result.stdout)
            overlap_controls = routed_controls.replace('{279,281},{-99,99}', '{279,281},{-99,100}')
            (root / 'mirror.operating_point.lua').write_text(overlap_controls, encoding='utf-8')
            overlap = root / 'overlap.lua'
            overlap.write_text("""segment={}
simion={workbench_program=function() end,early_access=function() end,wb={instances={{},{},{}}}}
assert(loadfile(arg[1]))()
ion_px_mm=0;ion_py_mm=280;ion_pz_mm=100
for _,candidate in ipairs({1,2,3}) do ion_instance=candidate;segment.instance_adjust();assert(ion_instance==(candidate==3 and 3 or 0)) end
""", encoding='utf-8')
            result = subprocess.run([str(lua), str(overlap), str(program)], cwd=root,
                                    capture_output=True, text=True, encoding='utf-8', timeout=30, check=False)
            self.assertEqual(result.returncode, 0, result.stderr)
            (root / 'mirror.operating_point.lua').write_text(base_controls, encoding='utf-8')
            script.write_text(DIAGNOSTIC_LUA, encoding='utf-8')
            result = subprocess.run([str(lua), str(script), str(program)], cwd=root,
                                    capture_output=True, text=True, encoding='utf-8', timeout=30, check=False)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('MRTOF_MIRROR_PERIOD ion=1 target_energy_ev=26', result.stdout)
            self.assertIn('reference_energy_ev=26.25 launch_energy_ev=26.25 nominal_readback_delta_ev=0.25 relativity=0', result.stdout)
            self.assertIn('DIAGNOSTIC_CALLBACK_TEST_PASS', result.stdout)
            particles = [dict(particle_id=i, direction_z=1, probe_kind='center', energy_ev=26.) for i in range(1, 11)]
            lua_particles = ','.join("{particle_id=%d,time_of_birth_us=0,energy_ev=26,direction_z=1,probe_kind='center',position_project_mm={0,280,0},direction_project={0,0,1}}" % i for i in range(1, 11))
            (root / 'mirror.operating_point.lua').write_text("return {schema_version=1,role='mr_mirror_native_diagnostic',dynamics={kinematics='nonrelativistic',relativity=0},probe_kind='native_l1',maximum_step_us=1,maximum_flight_us=10,trajectory_quality=1,static_field={mode='native_static_pa'},instance_routing={parent_index=1,windows={}},probe_contract={schema_version=1,role='mrtof_native_simion_transverse_l1_probe',status='prepared',particle_mass_th=2,particle_charge_e=1,particles={" + lua_particles + "}}}", encoding='utf-8')
            script.write_text(L1_DIAGNOSTIC_LUA, encoding='utf-8')
            result = subprocess.run([str(lua), str(script), str(program)], cwd=root,
                                    capture_output=True, text=True, encoding='utf-8', timeout=30, check=False)
            self.assertEqual(result.returncode, 0, result.stderr)
            from msplatform.adapters.simion.mirror_period_observations import read_native_l1_events
            log = root / 'l1.log'
            log.write_text(result.stdout, encoding='utf-8')
            self.assertEqual(len(read_native_l1_events(log, contract=dict(particles=particles))), 20)

    def test_regional_mirror_wire_plans_current_levels_and_rejects_bad_sources(self):
        from copy import deepcopy
        from msplatform.adapters.simion.oa_mr_trial import prepare_mirror_diagnostic_wire
        from msplatform.execution.resources import resource_path
        grid = dict(origin_mm=[0.,0.,0.],pitch_mm=[1.,1.,1.],dimensions=[201,401,401])
        parent = dict(pa_path=r'C:\fields\parent.pa',grid=grid)
        windows = [dict(name='near',level_label='near',parent_label='parent',
                        active_box_mm=[[-10.,10.],[20.,30.],[100.,110.]],
                        pa_path=r'C:\fields\near.pa',grid=grid),
                   dict(name='far',level_label='far',parent_label='parent',
                        active_box_mm=[[-10.,10.],[20.,30.],[120.,130.]],
                        pa_path=r'C:\fields\far.pa',grid=grid)]
        binding = dict(schema_version=1,role='mrtof_paired_mirror_operating_field',
                       mirror_voltages_v=[0.,1.,2.,3.,4.],parent=parent,refinement_windows=windows,
                       geometry_record={'path':'geometry'},materialization_receipts=[{}, {}, {}])
        probe = dict(schema_version=2,role='mrtof_bare_mirror_real_field_period_probe',status='prepared',
                     mirror_voltages_v=[0.,1.,2.,3.,4.],particle_mass_th=2,particle_charge_e=1,
                     particles=[dict(particle_id=1,time_of_birth_us=0,target_energy_ev=26,
                                     position_project_mm=[0,25,0],direction_project=[0,0,1])])
        kwargs = dict(binding=binding,probe=probe,trajectory_profile=dict(trajectory_quality=1,maximum_step_us=1),
                      maximum_flight_us=2,run_directory=r'C:\scratch\diagnostic',
                      native_run_path=resource_path('native_run_path.lua'))
        result = prepare_mirror_diagnostic_wire(**kwargs)
        spec = next(v for k,v in result['materializations'].items() if k.endswith('regional_iob.lua'))
        controls = next(v for k,v in result['materializations'].items() if k.endswith('operating_point.lua'))
        self.assertIn('regional_static_tracing_iob', spec)
        self.assertIn('instance_index=3', controls)
        self.assertIn('collision_pa_path=', controls)
        self.assertIn('collision_geometry_pa_paths=', controls)
        reordered=deepcopy(binding)
        reordered['refinement_windows'][0]['parent_label']='far'
        prepare_mirror_diagnostic_wire(**dict(kwargs,binding=reordered))
        self.assertEqual(len(result['source_copies']),4)
        native_path = str(resource_path('native_run_path.lua'))
        self.assertIn(native_path, result['build_arguments'])
        self.assertIn(native_path, result['verify_arguments'])
        self.assertTrue(any(item.get('path') == native_path for item in result['required_sources']))
        for mutate in ('same_path','missing_level','missing_receipt','outside_halo'):
            bad=deepcopy(binding)
            if mutate=='same_path': bad['refinement_windows'][0]['pa_path']=parent['pa_path']
            if mutate=='missing_level': bad['refinement_windows'][0]['parent_label']='missing'
            if mutate=='missing_receipt': bad['materialization_receipts'].pop()
            if mutate=='outside_halo': bad['refinement_windows'][0]['active_box_mm'][2]=[0.,2.]
            with self.subTest(mutate=mutate), self.assertRaises(ValueError):
                prepare_mirror_diagnostic_wire(**dict(kwargs,binding=bad))

    def test_regional_iob_inert_build_and_reopen(self):
        from msplatform.adapters.simion.lua_serialization import lua_value
        from tests.contracts.test_support.dual_cone_transport import HARNESS
        lua = os.environ.get('SIMION_LUA_EXE') or shutil.which('lua5.1') or shutil.which('lua')
        if not lua:
            self.skipTest('Lua 5.1 provider unavailable')
        resource = Path(__file__).resolve().parents[2] / 'src/msplatform/adapters/simion/resources'
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory); seed=root/'seed.iob'; seed.write_bytes(b'inert')
            out=root/'out.iob';out.with_suffix('.lua').write_text('-- inert');out.with_suffix('.fly2').write_text('particles{coordinates=0,}')
            rows=[]
            for i in range(1,3):
                pa=root/f'{i}.pa';pa.write_bytes(b'inert')
                rows.append(dict(role=f'level{i}',instance_index=i,priority_number=i,path=str(pa),
                    grid=dict(nx=3,ny=3,nz=3,dx_mm=1,dy_mm=1,dz_mm=1),
                    rotation=[[1,0,0],[0,1,0],[0,0,1]],
                    placement=dict(x_mm=0,y_mm=0,z_mm=0,az_deg=0,el_deg=0,rt_deg=0,scale=1)))
            spec=dict(schema_version=1,role='regional_static_tracing_iob',instances=rows,seed_iob=str(seed),
                      output_iob=str(out),bootstrap_paths=[str(root/f'iob_seed_placeholder_{i:02d}.pa0') for i in range(1,3)])
            code=(HARNESS.replace('electrode_numbers=spec.instances[1].response_ids}',
                     "electrode_numbers={},symmetry='3dplanar[x]',potential_type=(failure=='wrong_type' and 'magnetic' or 'electric')}")
                .replace('getmetatable(instances).__len=function()return 1 end','getmetatable(instances).__len=function()return #spec.instances end')
                .replace(" local row=spec.instances[1]\n local path=mode:match('^verify')and row.path or spec.bootstrap_paths[1]",
                         " for i,row in ipairs(spec.instances) do\n local path=mode:match('^verify')and row.path or spec.bootstrap_paths[i]")
                .replace(' slots[1]=item\nend',
                         " if failure=='foreign' and i==2 then item.pa.path=item.pa.path..'.foreign' end\n slots[i]=item\n end\nend"))
            code=code.replace('function simion.wb:save(path)',
                "function simion.wb:save(path) for i=1,#spec.instances do assert(slots[i].pa.refinable==false,'unprotected build PA') end")
            code=code.replace('open=function(_,path)return pa(path)end',
                "open=function(_,path)local p=pa(path);if path then table.insert(simion.pas,p) end;return p end")
            code=code.replace('local item={pa=pa(path),x=0',
                "local selected=pa(path);if mode=='verify' then for _,p in ipairs(simion.pas) do if p.path==norm(path) then selected=p end end end;if failure=='replaced' and mode=='verify' then selected=pa(path) end;if failure=='flag' and mode=='verify' then selected.refinable=true end;local item={pa=selected,x=0")
            code=code[:code.index('arg={arg[1],mode,arg[5]}')]+"function simion.wb:load(path) simion.command(path) end\nassert(loadfile(arg[5]..'/iob_core.lua'))()(spec,mode,function(path)return path end)\n"
            script=root/'harness.lua';script.write_text(code,encoding='utf-8');request=root/'spec.lua';request.write_text('return '+lua_value(spec),encoding='utf-8')
            def run(mode, failure='valid'):
                return subprocess.run([str(lua),str(script),str(request),mode,failure,'unused',str(resource)],
                                      cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=30)
            for mode in ('build','verify'):
                result=run(mode);self.assertEqual(result.returncode,0,result.stderr)
                self.assertIn('REGIONAL_STATIC_PA_GUARD_'+('BUILD' if mode=='build' else 'REOPEN')+'=PASS',result.stdout)
            self.assertIn('REGIONAL_STATIC_TRACING_COLD=PASS',result.stdout)
            for failure in ('wrong_type','foreign','replaced','flag'):
                result=run('verify',failure);self.assertNotEqual(result.returncode,0)

    def test_bounded_snapshots_order_nulls_and_callback_errors(self):
        lua = os.environ.get('SIMION_LUA_EXE') or shutil.which('lua5.1') or shutil.which('lua')
        if not lua:
            self.skipTest('Lua 5.1 provider unavailable')
        resource = Path(__file__).resolve().parents[2] / 'src/msplatform/adapters/simion/resources/native_terminal_recording.lua'
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / 'test.lua'
            script.write_text(LUA, encoding='utf-8')
            result = subprocess.run([str(lua), str(script), str(resource)], cwd=directory,
                                    capture_output=True, text=True, encoding='utf-8', timeout=30, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = [json.loads(line.split(':', 1)[1]) for line in result.stdout.splitlines()
                if line.startswith('SIMION_TERMINAL_V1:')]
        self.assertIn('RECORDER_TEST_PASS', result.stdout)
        self.assertEqual(len(rows), 10)
        required = {'schema_version','particle_id','ion','native_run','ion_run','capture_sequence','event',
                    'raw_birth_us','raw_tof_us','raw_step_us','source_origin_us','pipeline_clock_us',
                    'instrument_time_us','instance','x_mm','y_mm','z_mm','vx_mm_per_us','vy_mm_per_us',
                    'vz_mm_per_us','splat','grouped'}
        self.assertTrue(all(set(row) == required for row in rows))
        self.assertEqual([row['event'] for row in rows], ['initialize','other_actions_before','other_actions_after',
                         'terminate','initialize','terminate','initialize','terminate','initialize','terminate'])
        self.assertEqual([row['capture_sequence'] for row in rows], [1,4,5,6,1,2,1,2,1,2])
        self.assertEqual((rows[0]['raw_birth_us'],rows[0]['raw_tof_us'],rows[0]['x_mm']), (12.5,0,1))
        self.assertEqual((rows[1]['splat'],rows[2]['splat']), (0,5))
        self.assertEqual((rows[1]['raw_tof_us'],rows[3]['raw_tof_us']), (10,9))
        self.assertEqual([rows[3][name] for name in ('x_mm','y_mm','z_mm','vx_mm_per_us','vy_mm_per_us','vz_mm_per_us')],
                         [99,88,77,66,55,44])
        self.assertIsNone(rows[3]['splat'])
        self.assertIsNone(rows[3]['raw_step_us'])
        self.assertIsNone(rows[0]['vz_mm_per_us'])
        self.assertEqual([row['ion_run'] for row in rows], [1,1,1,1,2,2,4,4,3,3])
        self.assertTrue(all(row['particle_id'] == 91 and row['native_run'] == 'run-"A' for row in rows))


if __name__ == '__main__':
    unittest.main()
