"""Software replay of native PA selection; no Refine or commercial Fly."""
import copy
from pathlib import Path
import subprocess
import tempfile
import unittest

from msplatform.adapters.simion.tracing_program import render_assembly_pulse_selection, render_native_pulse_scalar
from msplatform.adapters.simion.rf_tracing_program import render_assembly_pulse_controls
from msplatform.adapters.simion.particle_source_wire import render_restart_fly2


ROOT = Path(__file__).resolve().parents[2]
RESOURCES = ROOT / 'src/msplatform/adapters/simion/resources'
LUA = Path('C:/Program Files/SIMION-2020/lua.exe')


def binding():
    roles = []
    for index, box in enumerate(([[2, 18]]*3, [[3, 5]]*3, [[10, 12]]*3), 1):
        fields = {name: dict(mode='native_static_pa', scalar_pa=f'{index}_{name}.pa',
                            symmetry='none', origin_mm=[0, 0, 0], pitch_mm=[1, 1, 1],
                            dimensions=[21, 21, 21]) for name in ('off', 'on')}
        roles.append(dict(name=f'role_{index}', instance_index=index, active_box_mm=box, **fields))
    return dict(clock_epoch_id='experiment', physical_source_sha256='a'*64, roles=roles)


def render(value):
    return render_assembly_pulse_selection(value, clock_epoch_id='experiment',
        scalar_adapter_source=(RESOURCES/'scalar_field_adapter.lua').read_text(encoding='utf-8'),
        scalar_composer_source=(RESOURCES/'split_scalar_field.lua').read_text(encoding='utf-8'))


class AssemblyPulseSelectionTests(unittest.TestCase):
    def test_rejects_clock_overlap_and_unsupported_window(self):
        for mutate, error in (
            (lambda b: b.update(clock_epoch_id='other'), 'clock mismatch'),
            (lambda b: b['roles'][2].update(active_box_mm=[[5, 6]]*3), 'overlapping'),
            (lambda b: b['roles'][0].update(active_box_mm=[[0, 18]]*3), 'gradient support'),
            (lambda b: b['roles'][0]['off'].update(outer_boundary='native_zero_neumann'), 'complete background domain'),
            (lambda b: b['roles'][1]['off'].update(outer_boundary='native_zero_neumann'), 'only the solved background'),
            (lambda b: b['roles'][1]['on'].update(pitch_mm=[2, 1, 1]), 'grids differ'),
        ):
            value = copy.deepcopy(binding())
            mutate(value)
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                render(value)

    def test_mirrored_hierarchy_does_not_own_collision_slots(self):
        grid = dict(origin_mm=[0, 0, 0], pitch_mm=[1, 1, 1], dimensions=[21, 21, 21], symmetry="x")
        def endpoint(phase):
            levels = [dict(mode="native_static_pa", grid=grid, sources={"scalar_pa": f"{i}_{phase}.pa"})
                      for i in (1, 2, 3)]
            for level, name, box in zip(levels[1:], ("fine", "medium"), ([[3, 5]]*3, [[2, 6]]*3), strict=True):
                level.update(name=name, active_box_mm=[[-box[0][1], box[0][1]], *box[1:]])
            return dict(levels[0], geometry={"assembly": "same geometry"}, refinement_windows=levels[1:])
        off, on = endpoint("off"), endpoint("on")
        def native(first, second):
            return render_native_pulse_scalar(first, second,
                scalar_adapter_source=(RESOURCES/'scalar_field_adapter.lua').read_text(encoding='utf-8'),
                scalar_composer_source=(RESOURCES/'split_scalar_field.lua').read_text(encoding='utf-8'))
        with self.assertRaisesRegex(ValueError, "identical geometry"):
            native(off, dict(on, geometry={"assembly": "moved geometry"}))
        with self.assertRaisesRegex(ValueError, "scalar routing"):
            native(off, dict(on, refinement_windows=list(reversed(on["refinement_windows"]))))
        if not LUA.is_file():
            self.skipTest("standalone Lua unavailable")
        plan = dict(rows=[dict(particle_id=91, instrument_time_us=78, particle_birth_time_us=12,
                          velocity_x_m_s=1000, velocity_y_m_s=0, velocity_z_m_s=0)],
                    absolute_deadlines_us_by_particle_id={91:104},
                    flight=dict(maximum_step_us=20, trajectory_quality=8),
                    observations=dict(plane_observations=[]))
        program, metadata = render_assembly_pulse_controls(plan, scalar_fields=(off,on),
            collision_slots=["physical_mirror","physical_detector"],
            drive=dict(pulse=dict(mode="timed", time_us=80, width_us=5), clock=dict(clock_epoch_id="experiment")),
            geometry=dict(ideal_surface_projections=[]),
            native_sources={name:(RESOURCES/name).read_text(encoding='utf-8') for name in (
                'rf_tracing.lua','pulse_timing_hook.lua','voltage_waveforms.lua','scalar_field_adapter.lua',
                'split_scalar_field.lua')})
        self.assertEqual(metadata["native_instance_observations"]["slot_roles"],
                         ["physical_mirror","physical_detector"])
        self.assertEqual(metadata["source_clock"]["original_birth_times_us"], [12])
        row = plan["rows"][0]
        fly2 = render_restart_fly2([dict(
            mass_amu="100", charge_state="1", position_x_mm="-4", position_y_mm="4", position_z_mm="4",
            **{f"velocity_{axis}_m_s": str(row[f"velocity_{axis}_m_s"]) for axis in "xyz"})])
        source = r"""
local unpack=unpack or table.unpack
local query={}
segment={}
simion={early_access=function() end,workbench_program=function() end,pas={},wb={instances={}}}
function simion.pas:open(path)
  local coefficient=tonumber(path:sub(1,1))*(path:find('_on') and 10 or 1)
  return {path=path,symmetry='3dplanar[x]',nx=21,ny=21,nz=21,dx_mm=1,dy_mm=1,dz_mm=1,
    potential=function(_,x,y,z) assert(x>=0);return coefficient*x end,
    inside_vc=function(_,x,y,z) return math.abs(x)<20 and y<20 and z<20 end,
    field_vc=function(_,x,y,z) query[#query+1]=path;return x<0 and -coefficient or coefficient,0,0 end}
end
-- The physical electrode carrier is unrelated to the scalar field hierarchy.
local carrier={scale=2,pa={dx_mm=0.5,dy_mm=1,dz_mm=1},wb_to_pa_orient=function(_,x,y,z) return x,y,z end}
simion.wb.instances[2]=carrier
PROGRAM
assert(segment.instance_adjust==nil)
local beam
local function standard_beam(b) beam=b; return b end
local function vector(...) return {...} end
local function particles(p) assert(p.coordinates==0 and #p==1) end
FLY_SOURCE
assert(beam.tob==0 and beam.velocity[1]==1)
ion_number=1;ion_instance=2;ion_px_mm,ion_py_mm,ion_pz_mm=unpack(beam.position)
local function check(elapsed, y, expected)
  ion_time_of_flight=elapsed;ion_py_mm=y
  segment.efield_adjust()
  assert(ion_instance==2 and ion_dvoltsx_gu==expected)
end
check(beam.tob,4,2)
check(1.99,4,2)
assert(query[#query-1]=='2_off.pa' and query[#query]=='2_on.pa')
ion_time_of_flight=0;ion_time_step=20;segment.tstep_adjust()
assert(ion_time_step==2) -- cannot jump from 78 us past the pulse
check(2,4,20)
ion_time_step=20;segment.tstep_adjust()
assert(ion_time_step==5) -- cannot jump past the 85 us OFF edge
check(7,4,2)
check(2,6,30)
check(2,7,10)
""".replace("PROGRAM", program).replace("FLY_SOURCE", fly2)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'replay.lua'
            path.write_text(source, encoding='utf-8')
            result = subprocess.run([str(LUA), str(path)], cwd=path.parent, capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @unittest.skipUnless(LUA.is_file(), 'standalone Lua unavailable')
    def test_same_position_native_endpoints_canonical_clock_and_disjoint_windows(self):
        # Native API stand-in provides a finite linear solved potential. Neither
        # field selection nor interpolation is replaced with Python arithmetic.
        background = binding()
        background['roles'][0]['active_box_mm'] = [[0, 20]] * 3
        for endpoint in ('off', 'on'):
            background['roles'][0][endpoint]['outer_boundary'] = 'native_zero_neumann'
        script = r'''
local queries={}
local bad=false
simion={early_access=function() end,pas={},wb={instances={}}}
function simion.pas:open(path)
  local role=tonumber(path:sub(1,1))
  local coefficient=role*(path:find('_on') and 10 or 1)
  return {path=path,symmetry='3dplanar',nx=21,ny=21,nz=21,dx_mm=1,dy_mm=1,dz_mm=1,
    potential=function(_,x,y,z)
      assert(x>=0 and x<=20 and y>=0 and y<=20 and z>=0 and z<=20)
      return bad and 0/0 or coefficient*x
    end,
    potential_vc=function(_,x,y,z) return coefficient*x end,
    inside_vc=function(_,x,y,z) return x>=0 and x<=20 and y>=0 and y<=20 and z>=0 and z<=20 end,
    field_vc=function(_,x,y,z) queries[#queries+1]={path,x,y,z};return coefficient,0,0 end}
end
for i=1,3 do simion.wb.instances[i]={scale=1,pa={dx_mm=1,dy_mm=1,dz_mm=1},
  wb_to_pa_orient=function(_,x,y,z) return x,y,z end} end
local selection=(function()
SELECTION
end)()
local hook=dofile(PULSE)
local waveform=dofile(WAVEFORM)
local birth,elapsed=4,0
local pulse=hook.new{canonical_clock=function() return birth+elapsed end,
  voltage_waveforms=waveform,pulse_time_us=5,pulse_width_us=2,pulse_mode=function() return 1 end}
local callbacks=selection.new(pulse)
-- Discriminate direct endpoint selection from OFF+gate*(ON-OFF): the latter
-- loses the small ON field entirely when subtracting the large OFF field.
local composer=dofile(COMPOSER)
local reads={off=0,on=0}
local exact=composer.new(function(b) return function()
  reads[b.name]=reads[b.name]+1
  if b.name=='off' then return 1e30,-1e30,1e30 end
  return 1,-2,3
end end,pulse,{off={name='off'},on={name='on'}})
local ex,ey,ez=exact(simion.wb.instances[1],4,4,4,4)
assert(ex==1e30 and ey==-1e30 and ez==1e30)
ex,ey,ez=exact(simion.wb.instances[1],4,4,4,5)
assert(ex==1 and ey==-2 and ez==3 and reads.off==2 and reads.on==2)
local function check(x,y,z,slot,expected)
  assert(callbacks.instance_adjust(x,y,z)==slot)
  local ex,ey,ez=callbacks.efield_adjust(simion.wb.instances[slot],x,y,z)
  assert(ex==expected and ey==0 and ez==0)
  local off,on=queries[#queries-1],queries[#queries]
  assert(off[2]==on[2] and off[3]==on[3] and off[4]==on[4])
end
check(8,8,8,1,-1);check(4,4,4,2,-2);check(11,11,11,3,-3)
elapsed=1;check(4,4,4,2,-20) -- birth+elapsed reaches inclusive ON edge
assert(callbacks.cap_timestep(5)==2)
elapsed=3;check(4,4,4,2,-2) -- exclusive end is OFF
check(5,5,5,2,-2);check(5.1,5,5,1,-1) -- declared window, not solve-box edge
assert(not pcall(callbacks.instance_adjust,19,19,19))
assert(not pcall(callbacks.efield_adjust,simion.wb.instances[1],4,4,4))
assert(not pcall(callbacks.instance_adjust,0/0,4,4))
local extended=(function()
WHOLE_BOX
end)().new(pulse)
assert(extended.instance_adjust(0,20,20)==1)
assert(extended.efield_adjust(simion.wb.instances[1],0,20,20)==-1)
assert(not pcall(extended.instance_adjust,0,20,20.01))
-- Preserve the existing MR mirrored path, including negative-x support. A
-- nonmirrored PA at the same coordinate must fail rather than reflect it.
local adapter=dofile(ADAPTER)
local original_open=simion.pas.open
function simion.pas:open(path)
  local pa=original_open(self,path)
  if path=='1_mirror.pa' then
    pa.symmetry='3dplanar[x]'
    pa.inside_vc=function() return true end
    pa.potential=function(_,x,y,z) assert(x>=0);return x end
  end
  return pa
end
local mirror={mode='native_static_pa',scalar_pa='1_mirror.pa',symmetry='x',
  origin_mm={0,0,0},pitch_mm={1,1,1},dimensions={21,21,21}}
assert(adapter(mirror,'raw_sample')(-0.5,4,4)==-0.5)
mirror.scalar_pa='1_off.pa';mirror.symmetry='none'
assert(not pcall(adapter(mirror,'raw_sample'),-0.5,4,4))
-- A fresh adapter must reject nonfinite support, even while pulse is OFF.
bad=true
local fresh=selection.new(pulse)
assert(not pcall(fresh.efield_adjust,simion.wb.instances[2],4,4,4))
'''.replace('COMPOSER', repr((RESOURCES/'split_scalar_field.lua').as_posix())).replace(
            'ADAPTER', repr((RESOURCES/'scalar_field_adapter.lua').as_posix())).replace(
            'SELECTION', render(binding())).replace('WHOLE_BOX', render(background)).replace(
            'PULSE', repr((RESOURCES/'pulse_timing_hook.lua').as_posix())).replace(
            'WAVEFORM', repr((RESOURCES/'voltage_waveforms.lua').as_posix()))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'replay.lua'
            path.write_text(script, encoding='utf-8')
            result = subprocess.run([str(LUA), str(path)], cwd=path.parent, capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
