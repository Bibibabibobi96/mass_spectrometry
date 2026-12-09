-- Frozen bare-mirror period/L1 observations through the existing scalar consumer.
-- SIMION 2020/8.2 initialize/other_actions/terminate and field-array callbacks:
-- https://simion.com/info/trajectory_programming.html (reviewed 2026-12-08).
-- This diagnostic never changes, Fast Adjusts, Refines, or saves a PA.
simion.workbench_program()
simion.early_access(8.2)
sim_segment_global = 1

local path = debug.getinfo(1, 'S').source:sub(2)
local operating = assert(loadfile(path:gsub('%.lua$', '.operating_point.lua')))()
assert(operating.schema_version == 1 and operating.role == 'mr_mirror_native_diagnostic',
  'explicit mirror diagnostic controls required')
assert(type(operating.dynamics)=='table' and operating.dynamics.kinematics=='nonrelativistic'
  and operating.dynamics.relativity==0,'explicit nonrelativistic mirror dynamics required')
-- User-selected repository physics: freeze it before particles are created.
sim_relativity=0
local probe = assert(operating.probe_contract, 'frozen probe required')
local native_l1 = operating.probe_kind == 'native_l1'
assert(native_l1 or operating.probe_kind == 'period', 'unknown mirror diagnostic')
assert(probe.status == 'prepared' and ((native_l1 and probe.schema_version == 1
  and probe.role == 'mrtof_native_simion_transverse_l1_probe') or (not native_l1
  and probe.schema_version == 2 and probe.role == 'mrtof_bare_mirror_real_field_period_probe')),
  'probe identity differs from diagnostic mode')
assert(type(probe.particles) == 'table' and #probe.particles > 0
  and (not native_l1 or #probe.particles == 10), 'complete probe cohort required')
local function positive(value)
  assert(type(value) == 'number' and value > 0 and value < math.huge, 'positive finite numerical control required')
  return value
end
local maximum_step = positive(operating.maximum_step_us)
local maximum_flight = positive(operating.maximum_flight_us)
local quality = positive(operating.trajectory_quality)
local field = assert(operating.static_field, 'admitted static field required')
assert(field.mode == 'native_static_pa', 'mirror diagnostic requires the declared native scalar PA')
local adjust = assert(loadfile(path:gsub('%.lua$', '.scalar_field_adapter.lua')))()(field)
local native_observation = assert(loadfile(path:gsub('%.lua$', '.native_terminal_recording.lua')))()
-- SIMION 8.2 instance_adjust may only suppress the currently proposed PA.
-- Slot identities are established by the reopened Workbench, not by priority.
local routing=assert(operating.instance_routing, 'regional instance routing required')
assert(routing.parent_index==1 and type(routing.windows)=='table', 'invalid regional routing')
local seen={[1]=true}
for _,window in ipairs(routing.windows) do
  local index=window.instance_index
  assert(type(index)=='number' and index%1==0 and index>1 and index<=#simion.wb.instances and not seen[index], 'invalid regional slot')
  seen[index]=true
  assert(type(window.active_box_mm)=='table' and #window.active_box_mm==3, 'regional active box required')
  for _,bounds in ipairs(window.active_box_mm) do
    assert(type(bounds)=='table' and #bounds==2 and type(bounds[1])=='number' and type(bounds[2])=='number'
      and bounds[1]==bounds[1] and bounds[2]==bounds[2] and math.abs(bounds[1])<math.huge
      and math.abs(bounds[2])<math.huge and bounds[1]<=bounds[2], 'invalid regional active box')
  end
end
assert(#routing.windows+1==#simion.wb.instances, 'regional Workbench layers differ')
local function expected_instance(x,y,z)
  for _,window in ipairs(routing.windows) do
    local box=window.active_box_mm
    if x>=box[1][1] and x<=box[1][2] and y>=box[2][1] and y<=box[2][2]
      and z>=box[3][1] and z<=box[3][2] then return window.instance_index end
  end
  return routing.parent_index
end
function segment.instance_adjust()
  assert(seen[ion_instance], 'unknown regional candidate instance')
  if ion_instance~=expected_instance(ion_px_mm,ion_py_mm,ion_pz_mm) then ion_instance=0 end
end
local selected={}
local function verify_selection()
  local expected=expected_instance(ion_px_mm,ion_py_mm,ion_pz_mm)
  assert(ion_instance==expected, 'actual regional instance differs from active box')
  if not selected[expected] then print('MR_MIRROR_REGION_SELECTED slot='..expected);selected[expected]=true end
end

local sources, previous, turns, first, complete, launch_energy = {}, {}, {}, {}, {}, {}
local energy_reference, launch_relativity = {}, nil
for _, source in ipairs(probe.particles) do
  local id = source.particle_id
  assert(type(id) == 'number' and id > 0 and id % 1 == 0 and not sources[id], 'unique probe ID required')
  assert(source.time_of_birth_us == 0, 'mirror probes use their explicit diagnostic epoch')
  if native_l1 then assert(source.direction_z == -1 or source.direction_z == 1, 'explicit launch direction required') end
  sources[id] = source
end

function segment.initialize_run()
  selected={}
  sim_trajectory_quality = quality
  assert(sim_relativity==0 or sim_relativity==1,'actual Workbench relativity mode is required')
  launch_relativity=sim_relativity
  energy_reference={}
  for id,source in pairs(sources) do
    local nominal=native_l1 and source.energy_ev or source.target_energy_ev
    energy_reference[id]=native_observation.launch_energy_reference_ev(
      nominal,probe.particle_mass_th,source.direction_project)
  end
end

function segment.efield_adjust()
  verify_selection()
  if ion_instance >= 1 and ion_instance <= #simion.wb.instances then
    local instance = assert(simion.wb.instances[ion_instance], 'selected collision instance required')
    ion_dvoltsx_gu, ion_dvoltsy_gu, ion_dvoltsz_gu = adjust(instance, ion_px_mm, ion_py_mm, ion_pz_mm)
  end
end

function segment.tstep_adjust()
  ion_time_step = math.min(ion_time_step, maximum_step)
end

local function state()
  return {x=ion_px_mm, y=ion_py_mm, z=ion_pz_mm,
    vx=ion_vx_mm, vy=ion_vy_mm, vz=ion_vz_mm, t=ion_time_of_flight}
end

function segment.initialize()
  verify_selection()
  local source = assert(sources[ion_number], 'particle is outside the frozen diagnostic cohort')
  assert(ion_mass == probe.particle_mass_th and ion_charge == probe.particle_charge_e,
    'native diagnostic mass or charge differs')
  assert(ion_time_of_flight == 0, 'native diagnostic birth clock differs')
  local energy = native_l1 and source.energy_ev or source.target_energy_ev
  local speed = math.sqrt(ion_vx_mm^2 + ion_vy_mm^2 + ion_vz_mm^2)
  assert(speed > 0 and speed < math.huge, 'finite nonzero launch speed required')
  local kinetic_energy = native_observation.kinetic_energy_ev(ion_vx_mm,ion_vy_mm,ion_vz_mm,ion_mass)
  local reference=assert(energy_reference[ion_number],'independent launch reference is missing')
  assert(sim_relativity==launch_relativity,'Workbench relativity mode changed after reference creation')
  -- Keep the 1e-9 eV readback bound against an independently computed official
  -- representation, not against a value derived from this particle's state.
  assert(type(kinetic_energy) == 'number' and kinetic_energy == kinetic_energy
    and math.abs(kinetic_energy-reference) <= 1e-9,
    string.format('native diagnostic launch energy differs actual=%s reference=%.17g nominal=%.17g',
      tostring(kinetic_energy), reference, energy))
  local position = source.position_project_mm
  assert(ion_px_mm == position[1] and ion_py_mm == position[2] and ion_pz_mm == position[3],
    'native diagnostic launch position differs')
  -- Normalization involves a handful of IEEE binary64 operations; this is a
  -- roundoff bound, not a physical angle or focus acceptance tolerance.
  local direction = source.direction_project
  local roundoff = 16 * 2^-52
  assert(math.abs(ion_vx_mm/speed-direction[1]) <= roundoff
    and math.abs(ion_vy_mm/speed-direction[2]) <= roundoff
    and math.abs(ion_vz_mm/speed-direction[3]) <= roundoff,
    'native diagnostic launch direction differs')
  launch_energy[ion_number] = kinetic_energy
  previous[ion_number], turns[ion_number], first[ion_number], complete[ion_number] = state(), 0, false, false
end

local function crossing(before, after)
  local fraction = -before.z / (after.z-before.z)
  local result = {}
  for _, key in ipairs({'x','y','vx','vy','vz','t'}) do
    result[key] = before[key] + fraction*(after[key]-before[key])
  end
  return result
end

local function emit(phase, source, value)
  local nominal=native_l1 and source.energy_ev or source.target_energy_ev
  local energy_evidence=string.format(' reference_energy_ev=%.17g launch_energy_ev=%.17g nominal_readback_delta_ev=%.17g relativity=%d',
    energy_reference[ion_number],launch_energy[ion_number],energy_reference[ion_number]-nominal,launch_relativity)
  if native_l1 then
    print(string.format('MRTOF_NATIVE_L1 ion=%d direction_z=%d probe_kind=%s phase=%s energy_ev=%.17g time_us=%.17g turns=%d x_mm=%.17g y_mm=%.17g vx_mm_us=%.17g vy_mm_us=%.17g vz_mm_us=%.17g',
      ion_number, source.direction_z, source.probe_kind, phase, nominal, value.t,
      turns[ion_number], value.x, value.y, value.vx, value.vy, value.vz)..energy_evidence)
  else
    print(string.format('MRTOF_MIRROR_PERIOD ion=%d target_energy_ev=%.17g period_us=%.17g turns=%d x_mm=%.17g y_mm=%.17g z_mm=0 vx_mm_us=%.17g vy_mm_us=%.17g vz_mm_us=%.17g',
      ion_number, nominal, value.t, turns[ion_number],
      value.x, value.y, value.vx, value.vy, value.vz)..energy_evidence)
  end
end

function segment.other_actions()
  verify_selection()
  local id, source = ion_number, assert(sources[ion_number])
  local before, after = previous[id], state()
  if not before or complete[id] then return end
  if before.vz*after.vz < 0 then turns[id] = turns[id]+1 end
  local direction = native_l1 and source.direction_z or 1
  local first_crossed = direction*before.z > 0 and direction*after.z <= 0 and direction*after.vz < 0
  local full_crossed = direction*before.z < 0 and direction*after.z >= 0 and direction*after.vz > 0
  if native_l1 and not first[id] and turns[id] == 1 and first_crossed then
    emit('first_return', source, crossing(before, after)); first[id] = true
  elseif turns[id] == 2 and full_crossed and (not native_l1 or first[id]) then
    emit('full_return', source, crossing(before, after)); complete[id] = true; ion_splat = 1
  elseif after.t > maximum_flight then
    print(string.format('%s_TIMEOUT ion=%d turns=%d t_us=%.17g',
      native_l1 and 'MRTOF_NATIVE_L1' or 'MRTOF_MIRROR_PERIOD', id, turns[id], after.t))
    ion_splat = -4
  end
  previous[id] = after
end

function segment.terminate()
  if not complete[ion_number] then
    print(string.format('%s_TERMINAL ion=%d splat=%d turns=%d t_us=%.17g',
      native_l1 and 'MRTOF_NATIVE_L1' or 'MRTOF_MIRROR_PERIOD', ion_number,
      ion_splat, turns[ion_number] or -1, ion_time_of_flight))
  end
end
