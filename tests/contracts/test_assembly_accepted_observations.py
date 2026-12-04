"""Accepted callback observations; standalone Lua replay, never native Fly."""
import copy
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from msplatform.adapters.simion.rf_tracing_program import render_assembly_pulse_controls

RESOURCES = Path('src/msplatform/adapters/simion/resources')
LUA = Path('C:/Program Files/SIMION-2020/lua.exe')


def arguments():
    transform = dict(schema_version=1, role='rigid_transform', from_frame_id='world', to_frame_id='world',
                     rotation=[[1,0,0],[0,1,0],[0,0,1]], translation_mm=[0,0,0])
    geometry = dict(role='simion_assembly_pulse_geometry', native_frame_id='world',
        composition_plan=dict(scope=dict(instance_ids=['tof']), components=dict(tof=dict(local_frame_id='world', ports={})),
                              composition=dict(instances=[dict(instance_id='tof', transform=transform)])),
        detector_active_face=dict(instance_id='tof', surface_id='detector_active_face', native_frame_id='world',
                                  native=dict(center_mm=[0,0,0],normal=[1,0,0],radius_mm=1)),
        ideal_surface_projections=[dict(instance_id='oa',member_id='sheet',axis=0,world_coordinate_mm=0,
            minimum_mm=[0,-1,-1],maximum_mm=[0,1,1],inclusion=dict(kind='rectangle')),
            dict(instance_id='tof',member_id='disk',axis=0,world_coordinate_mm=0,
            minimum_mm=[0,-1,-1],maximum_mm=[0,1,1],inclusion=dict(kind='disk',center_mm=[0,0,0],radius_mm=1))])
    row=dict(particle_id=91,instrument_time_us=4,particle_birth_time_us=4,
             velocity_x_m_s=1000,velocity_y_m_s=0,velocity_z_m_s=0)
    plan=dict(rows=[row],absolute_deadlines_us_by_particle_id={91:104},
        flight=dict(maximum_step_us=.1,trajectory_quality=8),observations=dict(plane_observations=[
            dict(schema_version=2,observation_id='detector',source_instance_id='tof',surface_id='detector_active_face',max_records=20)]))
    return dict(plan=plan,binding=dict(roles=[dict(name=n) for n in ('background','oa','tof')]),
        drive=dict(pulse=dict(mode='timed',time_us=5,width_us=1),clock=dict(clock_epoch_id='world')),
        geometry=geometry,native_sources={name:(RESOURCES/name).read_text(encoding='utf-8') for name in (
            'rf_tracing.lua','pulse_timing_hook.lua','voltage_waveforms.lua','scalar_field_adapter.lua','split_scalar_field.lua')})


def render(args):
    with patch('msplatform.adapters.simion.tracing_program.render_assembly_pulse_selection',return_value='return {new=function() return {} end}'):
        return render_assembly_pulse_controls(**args)


class AssemblyAcceptedObservationTests(unittest.TestCase):
    def test_explicit_geometry_and_metadata(self):
        args=arguments(); program,metadata=render(args)
        self.assertEqual(metadata['ideal_surface_observations']['definitions'],args['geometry']['ideal_surface_projections'])
        self.assertEqual(metadata['native_instance_observations']['none_instance'],0)
        self.assertIn('assembly_observe_planes(p,e)',program)
        for mutate in (lambda a:a['geometry'].pop('ideal_surface_projections'),
                       lambda a:a['geometry']['ideal_surface_projections'][0].update(axis=3),
                       lambda a:a['geometry']['ideal_surface_projections'][0].update(world_coordinate_mm=.1),
                       lambda a:a['geometry']['ideal_surface_projections'].append(copy.deepcopy(a['geometry']['ideal_surface_projections'][0]))):
            broken=copy.deepcopy(args);mutate(broken)
            with self.assertRaises((ValueError,KeyError)):
                render(broken)

    @unittest.skipUnless(LUA.is_file(),'standalone Lua unavailable')
    def test_committed_crossings_slots_aperture_duplicates_and_terminal(self):
        program,_=render(arguments())
        prefix='''segment={};simion={workbench_program=function() end};sim_grouped=0
ion_number=1;ion_instance=2;ion_time_of_flight=0;ion_time_step=.1
ion_px_mm=-1;ion_py_mm=0;ion_pz_mm=0;ion_vx_mm=1;ion_vy_mm=0;ion_vz_mm=0
ion_mass=100;ion_charge=1;ion_splat=0
'''
        suffix='''
segment.initialize_run();segment.initialize()
local function step(t,x,y,slot)
 ion_time_of_flight=t;ion_px_mm=x;ion_py_mm=y;ion_instance=slot;segment.other_actions()
end
step(1,1,0,1) -- pending only
step(1,1,0,1) -- duplicate callback
step(2,2,0,0) -- commits first crossing and actual slot 2->1
step(3,0,0,2) -- commits 1->0; exact sheet landing pending
step(4,-1,0,2) -- commits 0->2 but not sheet touch yet
step(5,1,2,3) -- confirms negative passage through exact landing
step(6,-1,2,3) -- diagonal crossing at y=1: rectangle yes, disk yes at edge
step(7,1,2,3) -- crossing outside both apertures
step(8,0,2,3) -- terminal touches plane outside, no invented crossing
segment.terminate()
'''
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'callbacks.lua';path.write_text(prefix+program+suffix,encoding='utf-8')
            result=subprocess.run([str(LUA),str(path)],cwd=path.parent,capture_output=True,text=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        def records(marker):
            return [json.loads(line.split(': ',1)[1]) for line in result.stdout.splitlines() if line.startswith(marker+': ')]
        transitions=records('ASSEMBLY_NATIVE_INSTANCE_TRANSITION_V1')
        self.assertEqual([(r['old_instance'],r['new_instance']) for r in transitions],[(2,1),(1,0),(0,2),(2,3)])
        self.assertEqual(transitions[1]['new_role'],'none')
        self.assertEqual(transitions[0]['start_time_us'],4)
        self.assertEqual(transitions[0]['instrument_time_us'],5)
        sheets=records('ASSEMBLY_IDEAL_SURFACE_CROSSING_V1')
        self.assertEqual([(r['member_id'],r['direction'],r['occurrence']) for r in sheets],
            [('sheet','positive',1),('disk','positive',1),('sheet','negative',1),('disk','negative',1),
             ('sheet','positive',2),('disk','positive',2)])
        self.assertEqual([r['instrument_time_us'] for r in sheets],[4.5,4.5,7,7,8.5,8.5])
        self.assertTrue(all(r['start_time_us']<r['instrument_time_us']<r['end_time_us'] for r in sheets))
        self.assertTrue(any(line.startswith('PLANE_OBSERVATION_V1:') for line in result.stdout.splitlines()),result.stdout)
        self.assertEqual(len([r for r in records('RF_NATIVE_STATE_V1') if r['event']=='terminal']),1)

    @unittest.skipUnless(LUA.is_file(),'standalone Lua unavailable')
    def test_terminal_retraction_exact_touch_tangent_and_disk_corner(self):
        program,_=render(arguments())
        prefix="""segment={};simion={workbench_program=function() end};sim_grouped=0
ion_number=1;ion_instance=2;ion_time_of_flight=0;ion_time_step=.1
ion_px_mm=-1;ion_py_mm=.9;ion_pz_mm=.9;ion_vx_mm=1;ion_vy_mm=0;ion_vz_mm=0
ion_mass=100;ion_charge=1;ion_splat=0
"""
        suffix="""
local function begin()
 ion_time_of_flight=0;ion_px_mm=-1;segment.initialize_run();segment.initialize()
end
local function step(t,x)
 ion_time_of_flight=t;ion_px_mm=x;segment.other_actions()
end
begin();step(1,1);ion_time_of_flight=.5;ion_px_mm=-.5;segment.terminate()
print('RETRACTED_END')
begin();step(1,0);segment.terminate()
print('TOUCH_END')
begin();step(1,0);step(2,-1);step(3,-2);segment.terminate()
print('TANGENT_END')
begin();step(1,1);step(2,2);segment.terminate()
print('CORNER_END')
-- A fresh initialize_run clears exact-plane debounce and occurrence counts.
begin();step(1,1);step(2,2);segment.terminate()
"""
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'callbacks.lua';path.write_text(prefix+program+suffix,encoding='utf-8')
            result=subprocess.run([str(LUA),str(path)],cwd=path.parent,capture_output=True,text=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertNotIn('ASSEMBLY_IDEAL_SURFACE_CROSSING_V1:',result.stdout.split('TANGENT_END')[0])
        rows=[json.loads(line.split(': ',1)[1]) for line in result.stdout.splitlines()
              if line.startswith('ASSEMBLY_IDEAL_SURFACE_CROSSING_V1: ')]
        self.assertEqual([(r['member_id'],r['occurrence']) for r in rows],[('sheet',1),('sheet',1)])


if __name__=='__main__':
    unittest.main()
