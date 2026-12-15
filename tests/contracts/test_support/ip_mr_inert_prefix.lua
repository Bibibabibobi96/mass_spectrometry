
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
