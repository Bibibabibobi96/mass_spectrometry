-- Plain-Lua callback regression, not a native trajectory or timing result.
local repo=assert(arg[1],'repository root required')
local directory=repo..'/src/msplatform/adapters/simion/resources/'
-- Exercise the production CSV writer; the fixture owns only this temporary file.
local events_path=os.tmpname()
-- MSVC tmpnam may return a drive-root-relative name; keep test CSVs writable.
if package.config:sub(1,1)=='\\' and events_path:sub(1,1)=='\\' and events_path:sub(2,2)~='\\' then
  events_path=assert(os.getenv('TEMP') or os.getenv('TMP'),'explicit temporary directory required')..'/'..events_path:sub(2)
end
local original_open,output_stream=io.open,nil
io.open=function(path,mode)
  if path==events_path and mode=='w' then
    if output_stream and io.type(output_stream)=='file' then output_stream:close() end
    output_stream=assert(original_open(path,mode)); return output_stream
  end
  return original_open(path,mode)
end
local original_loadfile,original_print=loadfile,print
local original_flush,flush_count=io.flush,0
io.flush=function() flush_count=flush_count+1; return original_flush() end
local program_file=assert(io.open(repo..'/src/msplatform/adapters/simion/resources/mr_transport.lua','rb'))
local program=program_file:read('*a'); program_file:close()
local map=assert(loadfile(directory..'mr_electrode_voltages.lua'))()
local priority={schema_version=1,role='mrtof_native_corridor_iob_priority_contract',
  instances={{role='global_fallback',priority_number=1},{role='native_corridor',priority_number=2},
    {role='accelerator',priority_number=3},{role='detector',priority_number=4}},
  corridor_voltage_groups={{2,7},{3,8},{4,9},{5,10},{11,12},{13,14},{16},{17}}}
local point={schema_version=2,role='mrtof_native_transport_controls',accelerator_provider='orthogonal_accelerator',scientific_event_output={csv_writer_path=repo..'/src/msplatform/adapters/simion/resources/scientific_event_csv.lua',
  reconciliation_path=repo..'/src/msplatform/adapters/simion/resources/scientific_event_reconciliation.lua',
  events_path=events_path,environment_required=false},mirror_voltages_v={0,-10,20,30,50},stripe_biases_v={-4,6},
  prism_voltages_v={141.3329402510257,0},
  accelerator_voltages_v={40,30,0},accelerator_ring_voltages_v={25,20,15,10,5},
  nonaccelerator_scale=1,detector_box_mm={-2,-3,8,2,3,10},detector_normal_project='+z',
  first_prism_l0={target_plane_z_mm=-5},
  mirror_regions_project={negative={z_min_mm=-20,z_max_mm=-10},positive={z_min_mm=10,z_max_mm=20}},
  prism_regions_project={p1={y_min_mm=-6,y_max_mm=6,z_min_mm=-4,z_max_mm=1},
    p2={y_min_mm=-6,y_max_mm=6,z_min_mm=-8,z_max_mm=-4}},
  p2_low_field_reference={z_mm=0,x_min_mm=-4,x_max_mm=4,y_min_mm=-6,y_max_mm=6},
  phase_origin_mirror_side=1,return_mirror_side=-1,
  target_drift_period_ratio=25.5,target_half_oscillation_count=51,trajectory_quality=8,maximum_step_us=0.002,
  full_path_timeout_us=1000}
loadfile=function(path)
  if path=='virtual/source.voltage_waveforms.lua' then return original_loadfile(repo..'/src/msplatform/adapters/simion/resources/voltage_waveforms.lua') end
  if path=='virtual/source.operating_point.lua' then return function() return point end end
  if path=='virtual/source.voltage_map.lua' then return function() return map end end
  if path=='virtual/source.mirror_cycle_counter.lua' then
    return assert(original_loadfile(repo..'/src/msplatform/adapters/simion/resources/mirror_cycle_counter.lua'))
  end
  if path=='virtual/source.priority.lua' then
    return function() return priority end
  end
  return original_loadfile(path)
end
simion={workbench_program=function() segment={} end,
  early_access=function(version) assert(version==8.2) end,wb={instances={
  {filename='mrtof_analyzer.pa0'}, {filename='mrtof_analyzer_corridor.pa0',pa={fast_adjust=function() end}},
  {filename='orthogonal_accelerator_focus.pa0',pa={fast_adjust=function() end}}, {filename='mrtof_detector.pa#'}}}}
local records={}
print=function(value) records[#records+1]=value end
assert(loadstring(program:gsub('\nadjustable ','\n'),'@virtual/source.lua'))()
local function state(z,vz,t,x,y,vy)
  ion_number,ion_splat,ion_instance=1,0,1
  ion_px_mm,ion_py_mm,ion_pz_mm=x or 0,y or 0,z
  ion_vx_mm,ion_vy_mm,ion_vz_mm=0,vy or 0,vz
  ion_time_of_flight=t
end
local function begin(z,vz,x,y,vy)
  records={}; terminated=false; segment.initialize_run(); state(z,vz,0,x,y,vy); segment.initialize()
end
local function step(z,vz,t,x,y,vy)
  local before=flush_count
  state(z,vz,t,x,y,vy); segment.other_actions()
  assert(flush_count-before<=1,'a turn event group must flush at most once')
end
-- Inspect emitted CSV, without substituting a writer or scientific stdout.
-- Explicit fixture drains make intermediate callback assertions observable;
-- the independent io.flush counters below still observe the actual callbacks.
local function csv_cells(line)
  local cells,field,quoted={},'',false
  local index=1
  while index<=#line do
    local character=line:sub(index,index)
    if character=='"' then
      if quoted and line:sub(index+1,index+1)=='"' then field=field..'"';index=index+1
      else quoted=not quoted end
    elseif character==',' and not quoted then cells[#cells+1]=field;field=''
    else field=field..character end
    index=index+1
  end
  assert(not quoted,'unterminated fixture CSV field')
  cells[#cells+1]=field; return cells
end
local function events(kind,confirm)
  assert(output_stream and io.type(output_stream)=='file','real CSV writer not open')
  -- Drain the last pending interval through normal callback advancement before
  -- inspecting legacy intermediate assertions. Explicit stop tests terminate first.
  if confirm~=false and not terminated and ion_time_of_flight then
    ion_time_of_flight=ion_time_of_flight+1e-9
    segment.other_actions()
  end
  assert(output_stream:flush())
  local stream=assert(original_open(events_path,'r'))
  local columns=csv_cells(assert(stream:read('*l')))
  local found={}
  for line in stream:lines() do
    local cells,row=csv_cells(line),{}
    assert(#cells==#columns,'real CSV row width differs')
    for index,key in ipairs(columns) do row[key]=cells[index] end
    if row.kind==kind then found[#found+1]=row end
  end
  stream:close(); return found
end
local function value(row,key) return tonumber(assert(row[key])) end

-- Provider-derived geometric exit is optional, not an implicit z=0 plane.
begin(3,-1); step(-1,-1,4)
assert(#events('accelerator_geometric_exit')==0)
point.accelerator_exit_plane_project_z_mm=2
assert(loadstring(program:gsub('\nadjustable ','\n'),'@virtual/source.lua'))()
begin(3,-1,1,2,2); step(1,-1,2,3,6,2)
local exits=events('accelerator_geometric_exit')
assert(#exits==1 and exits[1].localization=='linear_bracket')
assert(value(exits[1],'t_us')==1 and value(exits[1],'x_mm')==2
  and value(exits[1],'y_mm')==4 and value(exits[1],'z_mm')==2
  and value(exits[1],'vy_mm_us')==2 and value(exits[1],'vz_mm_us')==-1)
assert(#events('central_plane')==0 and ion_splat==0)
step(3,-1,3); step(1,-1,4)
assert(#events('accelerator_geometric_exit')==1)
begin(3,-1); step(2,-1,1); step(1,-1,2)
assert(#events('accelerator_geometric_exit')==1)
begin(1,1); step(3,1,2)
assert(#events('accelerator_geometric_exit')==0)

-- A later crossing after P1 cannot masquerade as the initial OA exit.
point.accelerator_exit_plane_project_z_mm=-7
assert(loadstring(program:gsub('\nadjustable ','\n'),'@virtual/source.lua'))()
begin(-4,-1); step(-6,-1,2); step(-8,-1,4)
assert(#events('p1_plane')==1 and #events('accelerator_geometric_exit')==0)
point.accelerator_exit_plane_project_z_mm=nil
assert(loadstring(program:gsub('\nadjustable ','\n'),'@virtual/source.lua'))()

-- A geometric detector crossing before the complete return chain is diagnostic only.
begin(12,-1); step(8,-1,4); assert(#events('detector')==0)
begin(7,1); step(11,1,4); assert(#events('detector')==0)

-- Before the first safe accelerator exit, the accelerating field may bring a
-- small source-angle +z component through zero while forming the -z beam.
-- It is launch diagnostics, not an analyser reflection or topology failure.
records={}; segment.initialize_run(); state(1,1,0,0,0,1); ion_instance=2; segment.initialize()
state(0,-1,1,0,0,1); ion_instance=2; segment.other_actions()
assert(#events('accelerator_launch_vz_zero')==1,table.concat(records,'\n'))
assert(#events('nonmirror_reversal')==0 and ion_splat==0,table.concat(records,'\n'))

-- Injection: P1, negative pre-reflection, P2, then positive mirror phase origin.
begin(0,-1,3,-5,1)
step(-6,-1,1,3,-4,1)
step(-11,-1,2,3,-3,1); step(-12,0,3,3,-2,1); step(-11,1,4,3,-1,1)
step(-3,1,5,3,2.5,1); step(2,1,6,3,2,1)
assert(#events('p1_plane')==1 and #events('prism_pass')==2)
assert(#events('p2_low_field_reference')==1
  and value(events('p2_low_field_reference')[1],'z_mm')==0)
assert(#events('pre_injection_mirror_turn')==1 and #events('drift_phase_origin')==0)
step(11,1,7,3,0,1); step(12,0,8,3,0,1); step(11,-1,9,3,0,1)
assert(#events('pre_origin_positive_mirror_turn')==1 and #events('drift_phase_origin')==1)
local origins=events('drift_phase_origin')
assert(#origins==1 and value(origins[1],'y_mm')==0 and value(origins[1],'z_mm')>0
  and value(origins[1],'vz_mm_us')==0,table.concat(records,'\n'))

-- K=25.5 is 51 half oscillations from the positive to the negative turn.
local t=9
for half=1,51 do
  local returning=half==51
  local vy=returning and -1 or 1
  local side=half%2==1 and -1 or 1
  t=t+1; step(11*side,side,t,3,returning and 1 or 10,vy)
  t=t+1; step(12*side,0,t,3,returning and 0.5 or 10,vy)
  t=t+1; step(11*side,-side,t,3,returning and 0 or 10,vy)
end
assert(#events('drift_phase_return')==1,table.concat(records,'\n'))
assert(#events('drift_phase_candidate')==51)
assert(#events('target_k_phase_sample')==1 and #events('target_k')==1)
assert(#events('central_plane')>0)
assert(flush_count>0,'turn events must become visible before flight completion')

-- Real 4 ns detector collisions stopped just before the z=97 face. Execute
-- the actual callbacks; only mock the already completed return-stage state.
point.detector_box_mm={-25,-87,95,25,-37,97}
assert(loadstring(program:gsub('\nadjustable ','\n'),'@virtual/source.lua'))()
local function set_return_stage(stage)
  for index=1,100 do
    local name,upvalue=debug.getupvalue(segment.other_actions,index)
    if name=='prism_stage' then upvalue[1]=stage; return end
    if name==nil then break end
  end
  error('actual callback return-stage upvalue missing')
end
local function contact_case(offset,y,instance,vz,stage,x,previous_z,span,code)
  begin(previous_z or 97.04,-40,x or 0,y or -48,0)
  set_return_stage(stage or 'awaiting_static_detector')
  state(97+offset,vz or -40,span or .001,x or 0,y or -48,-3)
  ion_instance,ion_splat,ion_volts=instance or 4,code or -1,0
  segment.other_actions(); terminated=true; segment.terminate()
  return events('detector'),events('terminal')
end
for _,case in ipairs({{1.063e-7,-47.7260387338},
    {1.103e-7,-48.8314196835},{1.417e-7,-48.3985661607}}) do
  local hits,terminals=contact_case(case[1],case[2])
  assert(#hits==1 and #terminals==1,table.concat(records,'\n'))
  assert(hits[1].localization=='detector_contact_projection'
    and hits[1].native_splat=='-1')
  assert(value(hits[1],'z_mm')==97)
  assert(math.abs(value(hits[1],'t_us')-(.001+case[1]/40))<1e-14)
  assert(value(hits[1],'raw_z_mm')==97+case[1])
  assert(value(terminals[1],'z_mm')>97 and value(terminals[1],'t_us')==.001)
  assert(terminals[1].native_splat=='-1' and ion_splat==1)
end
local rejected={
  {1e-7,-48,2}, -- another collision instance
  {1e-7,-48,4,40}, -- wrong direction
  {1e-7,-48,4,-40,'inside_return_p2'}, -- incomplete return
  {1e-7,-37}, -- edge/side, not strict aperture
  {1e-7,-90}, -- outside aperture
  {1e-7,-48,4,-40,nil,25}, -- x side
  {-2,-48,4,-40,nil,0,96}, -- back face without front crossing
  {1e-7,-48,4,-40,nil,0,96}, -- approached from behind front
  {.1,-48}, -- beyond actual step span
  {1e-7,-48,4,-40,nil,0,97.04,.001,4}, -- programmatic stop
}
for _,case in ipairs(rejected) do
  local hits=contact_case(unpack(case,1,9))
  assert(#hits==0 and ion_splat==(case[9] or -1),
    table.concat(records,'\n'))
end
-- Ordinary crossing retains its measured [0,1] interpolation, without contact.
begin(97.04,-40,0,-48,0); set_return_stage('awaiting_static_detector')
step(96.96,-40,.002,0,-48,-3)
local crossing=events('detector')[1]
assert(crossing and value(crossing,'t_us')==.001 and value(crossing,'z_mm')==97)
assert(crossing.localization=='linear_bracket' and crossing.native_splat=='')

-- Immediate rollback retains raw prism candidates, not accepted science.
begin(-4,-1); state(-6,-1,2); ion_splat=2; segment.other_actions()
assert(#events('p1_plane',false)==0 and #events('prism_pass',false)==0)
state(-4,-1,.5); terminated=true; segment.terminate()
local candidates=events('observation_candidate')
assert(#candidates==2 and candidates[1].field=='p1_plane' and candidates[2].field=='prism_pass')
assert(candidates[1].status=='rejected' and candidates[1].reason=='terminal_precedes_candidate_event')
assert(value(candidates[1],'before_t_us')==0 and value(candidates[1],'after_t_us')==2)
assert(value(events('terminal')[1],'t_us')==.5 and #events('p1_plane')==0)

-- A terminal at the candidate END confirms the ordinary interpolation.
begin(-4,-1); step(-6,-1,2); terminated=true; segment.terminate()
assert(#events('p1_plane')==1 and #events('prism_pass')==1 and #events('observation_candidate')==0)

-- A later callback confirms the earlier interval before requesting a delayed stop.
point.full_path_timeout_us=2.5
assert(loadstring(program:gsub('\nadjustable ','\n'),'@virtual/source.lua'))()
begin(-4,-1); step(-6,-1,2); step(-7,-1,3)
assert(ion_splat==2 and #events('p1_plane',false)==1)
state(-6.5,-1,2.5); terminated=true; segment.terminate()
assert(#events('p1_plane')==1 and #events('observation_candidate')==0)
point.full_path_timeout_us=1000
assert(loadstring(program:gsub('\nadjustable ','\n'),'@virtual/source.lua'))()

-- Counter output from an unaccepted trial interval is quarantined too.
begin(-1,-1)
for index=1,100 do
  local name,upvalue=debug.getupvalue(segment.other_actions,index)
  if name=='cycle_counters' then upvalue[1].stage='main_drift'; break end
  assert(name~=nil,'cycle counter upvalue missing')
end
state(1,-1,1); ion_splat=2; segment.other_actions()
assert(#events('central_plane',false)==0)
state(-1,-1,0); terminated=true; segment.terminate()
candidates=events('observation_candidate')
assert(#candidates==2 and candidates[1].field=='central_plane'
  and candidates[2].field=='central_plane_directional' and candidates[1].status=='rejected')
assert(value(events('terminal')[1],'central_crossings')==0)

-- A bare native collision flag does not promote a linear detector bracket.
begin(97.04,-40,0,-48,0); set_return_stage('awaiting_static_detector')
state(96.96,-40,.002,0,-48,-3); ion_splat=-1; segment.other_actions()
assert(#events('detector',false)==0)
state(97.04,-40,.0015,0,-48,0); ion_instance=4; terminated=true; segment.terminate()
candidates=events('observation_candidate')
assert(#candidates==2 and candidates[1].field=='detector_plane' and candidates[2].field=='detector')
assert(candidates[1].status=='unknown' and candidates[1].reason=='terminal_precedes_candidate_interval_end'
  and candidates[1].native_splat=='-1' and #events('detector')==0)
local unknown_terminal=events('terminal')[1]
assert(unknown_terminal.splat=='1' and unknown_terminal.status=='unknown_unconfirmed_detector_stop')
assert(value(unknown_terminal,'t_us')==.0015 and value(unknown_terminal,'z_mm')==97.04)

-- Dynamic prism switching is outside the active static Candidate.
local switched_ok=pcall(function()
  point.prism_switch={enabled=true}
  assert(loadstring(program:gsub('\nadjustable ','\n'),'@virtual/switched.lua'))()
end)
point.prism_switch=nil
assert(not switched_ok)

-- Native callbacks submit only changed channel values, including GUI edits.
local fallback_loadfile=loadfile
loadfile=function(path)
  if path=='virtual/source.priority.lua' then
    return function() return priority end
  end
  return fallback_loadfile(path)
end
local submissions,accelerator_submissions={},{}
local adjustment_flush_start=flush_count
simion.wb.instances={
  {filename='mrtof_analyzer.pa0'},
  {filename='mrtof_analyzer_corridor.pa0',pa={fast_adjust=function(_,values)
    submissions[#submissions+1]=values
  end}},
  {filename='orthogonal_accelerator_focus.pa0',pa={fast_adjust=function(_,values)
    accelerator_submissions[#accelerator_submissions+1]=values
  end}}, {filename='mrtof_detector.pa#'}}
assert(loadstring(program:gsub('\nadjustable ','\n'),'@virtual/source.lua'))()
segment.initialize_run()
for _=1,10 do segment.fast_adjust() end
assert(#submissions==1 and #submissions[1]==8 and #accelerator_submissions==1)
local first_prism=submissions[1][7]
V_prism_1=V_prism_1+1
segment.fast_adjust(); segment.fast_adjust()
assert(#submissions==2 and submissions[2][7]==first_prism+1)
V_prism_1=V_prism_1-1
segment.fast_adjust()
assert(#submissions==3 and submissions[3][7]==first_prism)
V_repeller=V_repeller+1 -- Accelerator changes do not alter corridor channels.
segment.fast_adjust()
assert(#submissions==3 and #accelerator_submissions==2)
segment.initialize_run(); segment.fast_adjust(); segment.fast_adjust()
assert(#submissions==4 and #accelerator_submissions==3)
local adjustment_begins,adjustment_completions=0,0
for _,line in ipairs(records) do
  if line:match('^MRTOF_NATIVE_FAST_ADJUST begin ') then adjustment_begins=adjustment_begins+1 end
  if line:match('^MRTOF_NATIVE_FAST_ADJUST complete ') then adjustment_completions=adjustment_completions+1 end
end
assert(adjustment_begins==6 and adjustment_completions==6,
  string.format('unexpected Fast Adjust log pairs: begin=%d complete=%d',adjustment_begins,adjustment_completions))
assert(flush_count-adjustment_flush_start==10,
  string.format('unexpected Fast Adjust flush count: %d',flush_count-adjustment_flush_start))

segment.terminate_run()
io.open=original_open
assert(os.remove(events_path))
print=original_print
io.flush=original_flush
print('MR_TRANSPORT_PLANE_EVENTS=PASS parameterized_turn_phase_K25p5 switch_rejected')
