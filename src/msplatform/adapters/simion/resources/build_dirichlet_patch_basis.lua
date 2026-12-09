-- Refine one pre-biased local electrostatic response with boundary values
-- sampled from one or more coarse response arrays.  The GEM compiler has
-- already written the physical electrodes at their final basis voltages.
-- Only the six boundary faces need Lua work; interior nodes remain untouched.
--
-- Usage:
-- simion --nogui lua build_dirichlet_patch_basis.lua PREBIASED_PA
--   SOURCE_PA_PATHS_OR_PATH_COEFFICIENTS_PIPE_SEPARATED SOURCE_PROJECT_ORIGIN_X,Y,Z
--   PATCH_PROJECT_ORIGIN_X,Y,Z
--   [BOUNDARY_MODE [REFINE_CONVERGENCE_V [REFINE_SKIPPED_POINT_0_OR_1_OR_DEFAULT
--   [verify_empty_fractional_surface]]]]

local output_path=assert(arg[1], 'pre-biased local PA required')
local source_text=assert(arg[2], 'coarse response PA path list required')
local source_origin_text=assert(arg[3], 'coarse project origin required')
local patch_origin_text=assert(arg[4], 'patch project origin required')
local boundary_mode=arg[5] or 'six_faces'
assert(boundary_mode=='six_faces' or boundary_mode=='x_mirror_five_faces', 'invalid boundary mode')
local convergence
if arg[6]~=nil then
  convergence=assert(tonumber(arg[6]), 'Refine convergence must be a number')
  assert(convergence==convergence and convergence>0 and convergence<math.huge,
    'Refine convergence must be finite and positive')
end
local skipped_point
if arg[7]~=nil then
  assert(convergence~=nil, 'explicit skipped point policy requires convergence')
  assert(arg[7]=='0' or arg[7]=='1' or arg[7]=='default', 'Refine skipped point must be 0 or 1 (or explicit default)')
  if arg[7]~='default' then skipped_point=arg[7]=='1' end
end
local verify_empty=arg[8]=='verify_empty_fractional_surface'
assert((arg[8]==nil or verify_empty) and arg[9]==nil, 'unexpected extra argument')

local function verify_empty_surface(pa)
  local companion=io.open(output_path..'-surf','rb')
  if companion then companion:close(); error('empty fractional surface has a companion') end
  local scanned=0
  for x,y,z in pa:points() do
    local sx,sy,sz=pa:surface_info(x,y,z)
    assert(sx==nil and sy==nil and sz==nil,'missing companion with fractional surface offsets')
    scanned=scanned+1
  end
  assert(scanned==pa.nx*pa.ny*pa.nz,'fractional surface scan incomplete')
  return scanned
end

local function split(text, separator_pattern)
  local values={}
  for value in text:gmatch(separator_pattern) do values[#values+1]=value end
  return values
end

local function triple(text, label)
  local values={}
  for value in text:gmatch('[^,]+') do
    local number=assert(tonumber(value), label..' contains a non-number')
    values[#values+1]=number
  end
  assert(#values==3, label..' must contain three values')
  return values
end

local source_paths=split(source_text, '[^|]+')
assert(#source_paths>0, 'at least one coarse response PA is required')
local source_origin=triple(source_origin_text, 'coarse project origin')
local patch_origin=triple(patch_origin_text, 'patch project origin')

local sources={}
for _,entry in ipairs(source_paths) do
  local path,coefficient_text=entry:match('^(.*),([^,]+)$')
  local coefficient=coefficient_text and tonumber(coefficient_text) or nil
  if coefficient==nil then path,coefficient=entry,1 end
  assert(coefficient==coefficient and math.abs(coefficient)<math.huge,
    'coarse response coefficient must be finite')
  local pa=assert(simion.pas:open(path), 'cannot open coarse response PA: '..path)
  assert(pa.dx_mm>0 and pa.dy_mm>0 and pa.dz_mm>0, 'coarse PA scale must be positive')
  sources[#sources+1]={pa=pa,coefficient=coefficient}
end

local target=assert(simion.pas:open(output_path), 'cannot open pre-biased local response PA')
assert(target.dx_mm>0 and target.dy_mm>0 and target.dz_mm>0,
  'local PA scale must be positive')
local scanned_before=verify_empty and verify_empty_surface(target)
target.refined=false
target.refinable=true

local boundary_count,physical_count=0,0
local function set_boundary(x,y,z)
  local _,is_physical=target:point(x,y,z)
  if is_physical then
    physical_count=physical_count+1
  else
    local px=patch_origin[1]+x*target.dx_mm
    local py=patch_origin[2]+y*target.dy_mm
    local pz=patch_origin[3]+z*target.dz_mm
    local potential=0
    for _,source in ipairs(sources) do
      local sx=(px-source_origin[1])/source.pa.dx_mm
      local sy=(py-source_origin[2])/source.pa.dy_mm
      local sz=(pz-source_origin[3])/source.pa.dz_mm
      assert(source.pa:inside_vc(sx,sy,sz), 'local boundary lies outside a coarse response PA')
      potential=potential+source.coefficient*source.pa:potential_vc(sx,sy,sz)
    end
    target:point(x,y,z,potential,true)
    boundary_count=boundary_count+1
  end
end
for z=0,target.nz-1 do for y=0,target.ny-1 do
  if boundary_mode=='six_faces' then set_boundary(0,y,z) end
  set_boundary(target.nx-1,y,z)
end end
local open_x_start = boundary_mode=='x_mirror_five_faces' and 0 or 1
for z=0,target.nz-1 do for x=open_x_start,target.nx-2 do
  set_boundary(x,0,z); set_boundary(x,target.ny-1,z)
end end
for y=1,target.ny-2 do for x=open_x_start,target.nx-2 do
  set_boundary(x,y,0); set_boundary(x,y,target.nz-1)
end end
target:save(output_path)
for _,source in ipairs(sources) do source.pa:close() end
-- Official SIMION pa:refine skipped_point option; omission retains installed defaults.
if skipped_point~=nil then target:refine{convergence=convergence,skipped_point=skipped_point}
elseif convergence then target:refine{convergence=convergence} else target:refine() end
target:save(output_path)
target:close()
if verify_empty then
  local reloaded=assert(simion.pas:open(output_path),'cannot reopen refined local response PA')
  local scanned_after=verify_empty_surface(reloaded)
  reloaded:close()
  assert(scanned_before==scanned_after,'empty fractional surface grid changed')
  print(string.format('DIRICHLET_PATCH_EMPTY_SURFACE=PASS before=%d after=%d',scanned_before,scanned_after))
end
print(string.format('DIRICHLET_PATCH_BASIS=PASS boundary_points=%d physical_boundary_points=%d boundary_mode=%s native_basis_voltage=10000 refine_convergence=%s refine_skipped_point=%s output=%s',
  boundary_count,physical_count,boundary_mode,convergence and tostring(convergence) or 'installed_default',
  skipped_point~=nil and tostring(skipped_point) or 'installed_default',output_path))
