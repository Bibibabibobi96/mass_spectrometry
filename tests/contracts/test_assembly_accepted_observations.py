"""Accepted callback observations; standalone Lua replay, never native Fly."""
import copy
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from msplatform.adapters.simion.rf_tracing_collection import read_rf_tracing_facts
from msplatform.adapters.simion.rf_tracing_program import render_assembly_pulse_controls

from msplatform.applications.simion_tracing_execution import (
    _particle_observation_bindings,
    build_simion_trace_result,
)
from msplatform.contracts.particle_physics import CONSTANTS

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

    def test_v2_detector_binds_accepted_hit_and_requires_authority_even_without_a_hit(self):
        def log(path, pid, crosses):
            birth = dict(event='source_release', reason='none', particle_id=pid, ion=1, instance=2,
                         instrument_time_us=4, x_mm=-1, y_mm=0, z_mm=0, vx_mm_per_us=1,
                         vy_mm_per_us=0, vz_mm_per_us=0, mass_amu=100, charge_state=1)
            terminal = dict(birth, event='terminal', reason='unknown', instrument_time_us=7,
                            x_mm=3 if crosses else -0.5)
            lines = ['RF_DYNAMICS_V1: {"grouped":0,"repulsion":"none","relativity":0,"segment_global":1}',
                     'RF_NATIVE_STATE_V1: ' + json.dumps(birth)]
            if crosses:
                lines.append(
                    f'PLANE_OBSERVATION_V1: observation_id=detector ion=1 particle_id={pid} '
                    'direction=outward occurrence=1 instrument_time_us=4.5 x_mm=0 y_mm=0 z_mm=0 '
                    'vx_mm_per_us=1 vy_mm_per_us=0 vz_mm_per_us=0 step_start_instrument_time_us=4 '
                    'step_end_instrument_time_us=5 signed_distance_before_mm=-1 signed_distance_after_mm=1 '
                    'step_start_x_mm=-1 step_start_y_mm=0 step_start_z_mm=0 '
                    'step_end_x_mm=1 step_end_y_mm=0 step_end_z_mm=0 '
                    'step_start_vx_mm_per_us=1 step_start_vy_mm_per_us=0 step_start_vz_mm_per_us=0 '
                    'step_end_vx_mm_per_us=1 step_end_vy_mm_per_us=0 step_end_vz_mm_per_us=0 '
                    'method=accepted_step_linear_interpolation')
            lines.extend(('RF_NATIVE_STATE_V1: ' + json.dumps(terminal), 'status,Fly completed. 1 splats'))
            path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
            return path

        def collect(paths, ids, *metadata, frame='world'):
            rows = {pid: dict(instrument_time_us=4, position_x_mm=-1, position_y_mm=0, position_z_mm=0,
                              velocity_x_m_s=1000, velocity_y_m_s=0, velocity_z_m_s=0,
                              mass_amu=100, charge_state=1) for pid in ids}
            provenance = dict(state_kind='source_birth', execution_particle_ids=ids, mother_particle_ids=ids,
                              mother_records=[dict(particle_id=pid, particle_birth_time_us=4) for pid in ids])
            if frame is not None:
                provenance['target_frame_id'] = frame
            batches = [dict(source_row_range=[index, index], expected_particle_ids=[pid], build_metadata=data)
                       for index, (pid, data) in enumerate(zip(ids, metadata, strict=True), 1)]
            return read_rf_tracing_facts(paths, source_rows=rows, source_provenance=provenance,
                flight=dict(tracing_kind='assembly_pulse'), batches=batches)['observation']

        args = arguments()
        _, metadata = render(args)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            hit, zero = log(root/'hit.log', 91, True), log(root/'zero.log', 92, False)
            observation = collect([hit, zero], [91, 92], metadata, metadata)
            self.assertEqual(observation['status'], 'complete')
            self.assertEqual([(row['particle_id'], row['instrument_time_us'], row['x_mm'])
                              for row in observation['rows']], [(91, 4.5, 0.)])
            zero_observation = collect([zero], [92], metadata)
            self.assertEqual(zero_observation['status'], 'complete')
            self.assertEqual(zero_observation['rows'], [])

            missing = dict(metadata)
            missing.pop('plane_observation_authority')
            with self.assertRaisesRegex(ValueError, 'frozen native surface authority'):
                collect([zero], [92], missing)
            for frame in (None, 'other'):
                with self.subTest(frame=frame), self.assertRaisesRegex(ValueError, 'source frame'):
                    collect([zero], [92], metadata, frame=frame)

            forged = copy.deepcopy(metadata)
            forged['plane_observation_authority']['detector']['center_mm'][0] = 0.25
            with self.assertRaisesRegex(ValueError, 'bracket differs from frozen surface'):
                collect([hit], [91], forged)
            with self.assertRaisesRegex(ValueError, 'units disagree'):
                collect([hit, zero], [91, 92], metadata, forged)

            args['plan']['observations']['plane_observations'] = []
            _, not_requested = render(args)
            self.assertNotIn('plane_observation_authority', not_requested)
            self.assertIsNone(collect([zero], [92], not_requested))

    def test_selected_field_and_accepted_slot_crossing_share_exact_callback_endpoint(self):
        from tests.contracts.test_simion_assembly_pulse_selection import binding
        from tests.test_support.standalone_lua import standalone_lua

        lua = standalone_lua()
        if lua is None:
            self.skipTest('standalone Lua unavailable')
        args = arguments()
        args['binding'] = binding()
        args['binding']['clock_epoch_id'] = 'world'
        args['plan']['observations']['plane_observations'] = []
        args['geometry']['ideal_surface_projections'] = [
            dict(instance_id='oa', member_id='sheet', axis=0, world_coordinate_mm=5,
                 minimum_mm=[5, 3, 3], maximum_mm=[5, 5, 5], inclusion=dict(kind='rectangle'))]
        program, _ = render_assembly_pulse_controls(**args)
        prefix = '''
segment={};simion={workbench_program=function() end,early_access=function() end,pas={},wb={instances={}}}
sim_grouped=0;ion_number=1;ion_time_step=.1;ion_mass=100;ion_charge=1;ion_splat=0
ion_py_mm=4;ion_pz_mm=4;ion_vx_mm=1;ion_vy_mm=0;ion_vz_mm=0
function simion.pas:open(path)
  local scale=tonumber(path:sub(1,1))*(path:find('_on') and 10 or 1)
  local function potential(_,x,y,z) return scale*(x-2*y+3*z) end
  return {symmetry='3dplanar',nx=21,ny=21,nz=21,dx_mm=1,dy_mm=1,dz_mm=1,
    potential=potential,potential_vc=potential,inside_vc=function() return true end,
    field_vc=function() return scale,-2*scale,3*scale end}
end
for i=1,3 do
  simion.wb.instances[i]={scale=1,pa={dx_mm=1,dy_mm=1,dz_mm=1},
    wb_to_pa_orient=function(_,x,y,z) return x,y,z end}
end
'''
        suffix = '''
local function query(t,x,expected_slot,scale)
  ion_time_of_flight=t;ion_px_mm=x
  local winner=0
  for i=1,3 do
    ion_instance=i;segment.instance_adjust()
    if ion_instance~=0 then assert(winner==0);winner=ion_instance end
  end
  assert(winner==expected_slot)
  ion_instance=winner;segment.efield_adjust()
  assert(ion_dvoltsx_gu==-scale and ion_dvoltsy_gu==2*scale and ion_dvoltsz_gu==-3*scale)
end
segment.initialize_run()
query(0,4,2,2);segment.initialize()
if arg[1]=='pre' then
  query(.25,4,2,2);segment.other_actions()
  query(.5,6,1,1);segment.other_actions()
  query(.75,7,1,1);segment.other_actions()
  segment.terminate()
  return
end
query(.5,4,2,2);segment.other_actions()
query(1,4,2,20);segment.other_actions()
query(1.5,6,1,10);segment.other_actions()
query(1.75,7,1,10);segment.other_actions()
segment.terminate()
'''
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'seam.lua'
            path.write_text(prefix + program + suffix, encoding='utf-8')
            result = subprocess.run([str(lua), str(path)], cwd=path.parent,
                                    capture_output=True, text=True, timeout=30)
            pre = subprocess.run([str(lua), str(path), 'pre'], cwd=path.parent,
                                 capture_output=True, text=True, timeout=30)
        for run in (result, pre):
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

        def records(marker, stdout=result.stdout):
            return [json.loads(line.split(': ', 1)[1]) for line in stdout.splitlines()
                    if line.startswith(marker + ': ')]

        transition, = records('ASSEMBLY_NATIVE_INSTANCE_TRANSITION_V1')
        self.assertEqual((transition['particle_id'], transition['old_instance'], transition['new_instance']),
                         (91, 2, 1))
        self.assertEqual((transition['start_time_us'], transition['instrument_time_us']), (5, 5.5))
        self.assertEqual((transition['start_position_mm'], transition['position_mm']), ([4, 4, 4], [6, 4, 4]))
        crossing, = records('ASSEMBLY_IDEAL_SURFACE_CROSSING_V1')
        self.assertEqual((crossing['particle_id'], crossing['member_id'], crossing['instrument_time_us']),
                         (91, 'sheet', 5.25))
        self.assertEqual(crossing['position_mm'], [5, 4, 4])
        self.assertEqual((crossing['start_time_us'], crossing['end_time_us']), (5, 5.5))
        pre_crossing, = records('ASSEMBLY_IDEAL_SURFACE_CROSSING_V1', pre.stdout)
        self.assertEqual(pre_crossing['position_mm'], crossing['position_mm'])
        self.assertEqual(pre_crossing['instrument_time_us'], 4.375)
        self.assertLess(pre_crossing['end_time_us'], args['drive']['pulse']['time_us'])


    def test_mr_turn_is_one_accepted_event_after_the_original_particle_crosses_p2(self):
        from msplatform.contracts.rigid_transform import PlaneSurface
        from tests.test_support.standalone_lua import standalone_lua

        lua = standalone_lua()
        if lua is None:
            self.skipTest('standalone Lua unavailable')
        args = arguments()
        args['geometry']['ideal_surface_projections'] = []
        args['plan']['rows'][0].update(velocity_x_m_s=0, velocity_y_m_s=1000, velocity_z_m_s=3000)
        args['geometry']['passive_observation_planes'] = {
            'tof': {name: PlaneSurface('world', (0, 0, z), (0, 0, 1))
                    for name, z in [('p2_exit', 10), ('p2_entry', 9)]}}
        args['plan']['observations']['plane_observations'] = [
            dict(schema_version=3, observation_id=name, source_instance_id='tof',
                 surface_id=name, particle_id=91, max_records=8) for name in ('p2_exit', 'p2_entry')]
        args['native_sources']['mirror_cycle_counter.lua'] = (
            RESOURCES / 'mirror_cycle_counter.lua').read_text(encoding='utf-8')
        args['mirror_turn'] = dict(particle_id=91, arm_observation_id='p2_exit', frame_id='world',
            entry_path=[dict(observation_id='p2_entry', direction='outward')],
            arm_aperture_mm=dict(x_mm=[-1, 1], y_mm=[0, 2]),
            mirror_regions=dict(negative=dict(z_min_mm=-20, z_max_mm=-10), positive=dict(z_min_mm=10, z_max_mm=20)),
            target_half_oscillation_count=3)
        program, metadata = render(args)
        self.assertEqual(metadata['mirror_turn'], args['mirror_turn'])
        prefix = '''segment={};simion={workbench_program=function() end};sim_grouped=0
ion_number=1;ion_instance=2;ion_time_of_flight=0;ion_time_step=.1
ion_px_mm=0;ion_py_mm=0;ion_pz_mm=8;ion_vx_mm=0;ion_vy_mm=1;ion_vz_mm=3
ion_mass=100;ion_charge=1;ion_splat=0
'''
        suffix = '''
local function step(t,z,vz)
  ion_time_of_flight=t;ion_py_mm=t;ion_pz_mm=z;ion_vz_mm=vz;segment.other_actions()
end
segment.initialize_run();segment.initialize()
step(1,11,1);step(2,14,-1)
if arg[1]=='retract' then
  ion_time_of_flight=1.25;ion_pz_mm=12.;ion_vz_mm=.5;ion_py_mm=1.25
elseif arg[1]=='stripe_phase' then
  step(3,5,-2)
  ion_vy_mm=-1;step(4,-5,-2)
  step(5,-12,-1);step(6,-14,1);step(7,-13,2)
else
  step(3,13,-2);step(4,12,-3)
end
segment.terminate()
'''
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'mirror.lua'
            def run(generated, protocol, *flags):
                birth_z = 9.5 if 'missing_entry' in flags else 8
                path.write_text(prefix.replace('ion_pz_mm=8;', f'ion_pz_mm={birth_z};') + generated + suffix,
                                encoding='utf-8')
                replay = subprocess.run([str(lua), str(path), *flags], cwd=folder,
                                        capture_output=True, text=True, timeout=30)
                self.assertEqual(replay.returncode, 0, replay.stdout + replay.stderr)
                self.assertIn('PLANE_OBSERVATION_V1: observation_id=p2_exit', replay.stdout)
                log = Path(folder) / 'mirror.log'
                log.write_text(replay.stdout + 'status,Fly completed. 1 splats\n', encoding='utf-8')
                row = dict(args['plan']['rows'][0], position_x_mm=0, position_y_mm=0, position_z_mm=birth_z,
                           mass_amu=100, charge_state=1)
                facts = read_rf_tracing_facts([log], source_rows={91: row}, source_provenance=dict(
                    state_kind='source_birth', execution_particle_ids=[91], mother_particle_ids=[91],
                    mother_records=[dict(particle_id=91, particle_birth_time_us=4)], target_frame_id='world'),
                    flight=dict(tracing_kind='assembly_pulse'), batches=[dict(source_row_range=[1, 1],
                        expected_particle_ids=[91], build_metadata=protocol)])
                return facts['mirror_turn'], facts

            turn, facts = run(program, metadata)
            self.assertEqual((turn['particle_id'], turn['instrument_time_us'], turn['z_mm'],
                              turn['vz_mm_per_us'], turn['localization']), (91, 5.5, 12.5, 0, 'linear_bracket'))
            self.assertEqual({row['observation_id'] for row in facts['observation']['rows']},
                             {'p2_entry', 'p2_exit'})
            self.assertIsNone(run(program, metadata, 'missing_entry')[0])
            self.assertIsNone(run(program, metadata, 'retract')[0])
            self.assertEqual(run(program, metadata, 'stripe_phase')[1]['stripe_phase'], [])
            stripe = copy.deepcopy(args)
            stripe['mirror_turn'].update(observe_stripe_phase=True, target_half_oscillation_count=1)
            stripe_program, stripe_metadata = render(stripe)
            observed = run(stripe_program, stripe_metadata, 'stripe_phase')[1]['stripe_phase']
            self.assertEqual([row['event_kind'] for row in observed],
                             ['mr_central_plane', 'mr_first_slow_turn', 'mr_target_k'])
            self.assertEqual(observed[1]['vy_mm_per_us'], 0.)
            self.assertEqual(observed[2]['vz_mm_per_us'], 0.)
            blocked = copy.deepcopy(args)
            blocked['mirror_turn']['arm_aperture_mm']['x_mm'] = [0, 1]
            self.assertIsNone(run(*render(blocked))[0])
            args['mirror_turn']['mirror_regions']['positive']['z_min_mm'] = 13
            self.assertIsNone(run(*render(args))[0])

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


PORT = dict(schema_version=1, observation_id='exit_plane', source_instance_id='oa',
            port_id='axial_exit', max_records=2)
FACE = dict(schema_version=2, observation_id='detector', source_instance_id='tof',
            surface_id='detector_active_face', max_records=1)
GEOMETRY = dict(detector_active_face=dict(instance_id='tof', surface_id='detector_active_face'))


def plan(*definitions):
    return dict(observations=dict(plane_observations=list(definitions)),
                flight=dict(tracing_kind='assembly_pulse', detector_instance=4))


def state(time, *, instance=1):
    return dict(particle_id=91, instrument_time_us=time, instance=instance, splat=0,
                x_mm=time, y_mm=0, z_mm=0, vx_mm_per_us=1, vy_mm_per_us=0, vz_mm_per_us=0)


class AssemblyObservationPublicationTests(unittest.TestCase):
    def result(self, *definitions, hit=False):
        bindings = _particle_observation_bindings(plan(*definitions), GEOMETRY)
        source = dict(particle_id=91, parent_particle_id=None, generation=0, species_id='ion',
                      mass_amu=100, charge_state=1, particle_weight=1, instrument_time_us=0,
                      position_x_mm=0, position_y_mm=0, position_z_mm=0,
                      velocity_x_m_s=1000, velocity_y_m_s=0, velocity_z_m_s=0)
        final = state(2, instance=4 if hit else 1)
        category = 'detector_crossing' if hit else 'programmatic_deadline_stop'
        evidence = dict(particle_id=91, raw=dict(status='recorded_v1', records=[
            dict(state(0), event='initialize'), dict(final, event='terminate')]))
        planes = [dict(state(1 if row['schema_version'] == 1 else 2),
                       observation_id=row['observation_id'], direction='outward',
                       method='accepted_step_linear_interpolation') for row in definitions]
        collection = dict(native_complete=True, native_terminals=[final],
            census=dict(terminal_taxonomy=dict(particle_outcomes=[dict(particle_id=91, category=category)])),
            terminal_evidence=dict(status='recorded_v1', particle_evidence=[evidence]),
            plane_observations=dict(status='complete', definitions=list(definitions), rows=planes),
            canonical_events=[dict(particle_id=91, event='detector_crossing')] if hit else [])
        return build_simion_trace_result({91: source}, collection, backend_version='fixture',
            observation_bindings=bindings, observation_times_us=[], constants=CONSTANTS, detector_instance=4)

    def test_confirmed_native_contact_joins_later_terminate_and_cold_reads(self):
        from msplatform.applications.simion_tracing_execution import collect_tracing_logs
        from msplatform.contracts.particle_events import CLOCKS, COORDINATES
        from msplatform.results.particle_data import read_particle_data, write_particle_data
        from tests.contracts.test_support.species import fixture_ion_species

        args = arguments()
        args['plan']['observations']['plane_observations'] = []
        _, metadata = render(args)
        metadata['terminal_evidence'] = dict(schema_version=1, native_run='fixture-run')
        pid = 91
        source = dict(particle_id=pid, parent_particle_id=None, generation=0, species_id='ion',
                      mass_amu=100, charge_state=1, particle_weight=1, instrument_time_us=4,
                      position_x_mm=-1, position_y_mm=0, position_z_mm=0,
                      velocity_x_m_s=1000, velocity_y_m_s=0, velocity_z_m_s=0)
        provenance = dict(schema_version=2, state_kind='source_birth', execution_particle_ids=[pid],
                          mother_particle_ids=[pid], mother_records=[dict(particle_id=pid, particle_birth_time_us=4)],
                          target_frame_id='world', mother_fates=[], clock_authority_sha256='A'*64, clock_records={})
        birth = dict(event='source_release', reason='none', particle_id=pid, ion=1, instance=2,
                     instrument_time_us=4, x_mm=-1, y_mm=0, z_mm=0, vx_mm_per_us=1, vy_mm_per_us=0,
                     vz_mm_per_us=0, mass_amu=100, charge_state=1)
        contact = dict(birth, event='preaction_contact', reason='native_splat_minus_one',
                       instrument_time_us=6, x_mm=-.5)
        terminal = dict(contact, event='terminal', reason='unknown', instrument_time_us=6.000821)

        def snapshot(row, event, sequence, splat):
            return dict({key: None for key in CLOCKS}, **{key: row[key] for key in COORDINATES},
                        schema_version=1, particle_id=pid, ion=1, native_run='fixture-run', ion_run=1,
                        capture_sequence=sequence, event=event, instance=row['instance'], splat=splat,
                        grouped=0) | {'instrument_time_us': row['instrument_time_us']}

        raw = [snapshot(birth, 'initialize', 0, None), snapshot(contact, 'other_actions_before', 7, -1),
               snapshot(contact, 'other_actions_after', 8, -1), snapshot(terminal, 'terminate', 9, None)]
        batch = dict(source_row_range=[1, 1], expected_particle_ids=[pid], build_metadata=metadata)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            log = root / 'native.log'
            for case in ('contact', 'same_callback_clock', 'earlier_terminal_clock', 'absent', 'wrong_slot', 'wrong_time', 'wrong_state', 'after_terminal',
                         'missing_before', 'script_action', 'deadline'):
                with self.subTest(case=case):
                    mark, end, phases = dict(contact), dict(terminal), copy.deepcopy(raw)
                    if case in ('same_callback_clock', 'earlier_terminal_clock'):
                        end['instrument_time_us'] = 6. if case == 'same_callback_clock' else 5.999179
                        phases[-1]['instrument_time_us'] = end['instrument_time_us']
                    if case == 'wrong_slot':
                        mark['instance'] = 1
                    if case == 'wrong_time':
                        mark['instrument_time_us'] = 5.999999
                    if case == 'wrong_state':
                        mark['vx_mm_per_us'] = 2.
                    if case == 'missing_before':
                        phases.pop(1)
                    if case == 'script_action':
                        phases[2]['splat'] = 1
                    lines = ['RF_DYNAMICS_V1: {"grouped":0,"repulsion":"none","relativity":0,"segment_global":1}',
                             'RF_NATIVE_STATE_V1: ' + json.dumps(birth)]
                    if case not in {'absent', 'after_terminal'}:
                        lines.append('RF_NATIVE_STATE_V1: ' + json.dumps(mark))
                    if case == 'deadline':
                        end['reason'] = 'deadline'
                        lines.append('RF_NATIVE_STATE_V1: ' + json.dumps(dict(end, event='deadline_endpoint',
                                     reason='absolute_deadline', instrument_time_us=104)))
                    lines.extend('SIMION_TERMINAL_V1: ' + json.dumps(row) for row in phases)
                    lines.append('RF_NATIVE_STATE_V1: ' + json.dumps(end))
                    if case == 'after_terminal':
                        lines.append('RF_NATIVE_STATE_V1: ' + json.dumps(mark))
                    log.write_text('\n'.join([*lines, 'status,Fly completed. 1 splats', '']), encoding='utf-8')
                    collection = collect_tracing_logs([log], source_rows={pid: source}, source_provenance=provenance,
                        flight=dict(tracing_kind='assembly_pulse'), batches=[batch])
                    result = build_simion_trace_result({pid: source}, collection, backend_version='fixture',
                        observation_bindings={}, observation_times_us=[], constants=CONSTANTS, detector_instance=3)
                    row, = result.terminal_states
                    expected = 'surface_hit' if case in ('contact', 'same_callback_clock', 'earlier_terminal_clock') else 'unknown'
                    self.assertEqual(row['physical_outcome'], expected)
                    self.assertEqual(row['time_s'], end['instrument_time_us'] * 1e-6)
                    if expected == 'surface_hit':
                        evidence, = collection['terminal_evidence']['particle_evidence']
                        snapshots = {item['event']: item for item in evidence['raw']['records']}
                        self.assertEqual(snapshots['other_actions_before']['instrument_time_us'], 6.)
                        self.assertEqual(snapshots['terminate']['instrument_time_us'], end['instrument_time_us'])
                    self.assertTrue(all(row[key] is None for key in
                                        ('component_id', 'electrode_id', 'surface_id', 'native_entity_id')))
                    self.assertEqual(result.events, [])
                    if case == 'contact':
                        write_particle_data(root, result, metadata=dict(schema_version=2,
                            initial_state_basis='native_birth_verified', frame_id='world',
                            clock=dict(basis='experiment_relative', unit='s'),
                            species=fixture_ion_species(result.initial_states)))
                        self.assertEqual(read_particle_data(root)['terminal_states'], [row])
                        for key in ('request_boundary', 'accepted_endpoint'):
                            invalid = copy.deepcopy(collection)
                            invalid['census']['terminal_taxonomy']['particle_outcomes'][0][key] = {}
                            refused = build_simion_trace_result({pid: source}, invalid, backend_version='fixture',
                                observation_bindings={}, observation_times_us=[], constants=CONSTANTS, detector_instance=3)
                            self.assertEqual(refused.terminal_states[0]['physical_outcome'], 'unknown')
                        detected_plane = copy.deepcopy(collection)
                        detected_plane['plane_observations'] = dict(status='complete', rows=[
                            dict(state(5), observation_id='detector', direction='outward',
                                 method='accepted_step_linear_interpolation')])
                        refused = build_simion_trace_result({pid: source}, detected_plane, backend_version='fixture',
                            observation_bindings=_particle_observation_bindings(plan(FACE), GEOMETRY),
                            observation_times_us=[], constants=CONSTANTS, detector_instance=3)
                        self.assertEqual(refused.terminal_states[0]['physical_outcome'], 'unknown')

    def test_generic_plane_only_not_a_detector(self):
        result = self.result(PORT)
        self.assertEqual(result.data_integrity['detector_observation']['status'], 'not_requested')
        self.assertEqual(result.terminal_states[0]['physical_outcome'], 'unknown')
        event, = result.events
        self.assertEqual((event['particle_id'], event['event_kind'], event['component_id'], event['surface_id']),
                         (91, 'observation', 'oa', 'exit_plane'))

    def test_native_detector_stop_with_only_a_port_request_is_not_missing_observation(self):
        result = self.result(PORT, hit=True)
        self.assertEqual(result.data_integrity['detector_observation']['status'], 'not_requested')
        self.assertEqual(result.terminal_states[0]['physical_outcome'], 'unknown')
        self.assertEqual([row['event_kind'] for row in result.events], ['observation'])

    def test_mixed_port_plane_and_real_detector(self):
        result = self.result(PORT, FACE, hit=True)
        self.assertEqual(result.data_integrity['detector_observation']['status'], 'complete')
        self.assertEqual(result.terminal_states[0]['physical_outcome'], 'detected')
        self.assertEqual([(r['event_kind'], r['surface_id']) for r in result.events],
                         [('observation', 'exit_plane'), ('detector', 'detector_active_face')])

    def test_unknown_version_wrong_face_and_duplicate_identity_rejected(self):
        for definitions in ((dict(PORT, schema_version=3),), (dict(FACE, source_instance_id='oa'),),
                            (dict(FACE, surface_id='axial_exit'),), (PORT, dict(FACE, observation_id='exit_plane'))):
            with self.subTest(definitions=definitions), self.assertRaisesRegex(ValueError, 'Assembly particle observation'):
                _particle_observation_bindings(plan(*definitions), GEOMETRY)


if __name__=='__main__':
    unittest.main()
