-- Detach one already-solved ordinary/controller PA into a fresh standalone PA.
--
-- This is a build-stage migration tool for a retained operating PA whose
-- historical filename ends in .pa0. It must never be used to disguise a
-- native response member (.paN, N > 0) as standalone.
--
-- Usage:
--   simion --nogui --noprompt lua export_detached_standalone_pa.lua \
--     SOURCE.pa0 OUTPUT.pa [WORKPOINT.lua]
--   or SOURCE.pa0 CARRIER.pa --collision-carrier MASK.csv VERIFIED_MASK.lua
-- CARRIER is collision geometry only; never use it as field authority.
-- Official SIMION 8.1+ point()/surface_info() access (also in 2020 help):
-- https://simion.com/info/lua_simion.pas.html (checked 2026-12-03).
-- Save/readback encoding and native flight are qualified separately by caller.

local source = assert(arg[1], 'solved source PA required')
local output = assert(arg[2], 'new standalone output PA required')
-- The managed caller authenticates source/mask bytes against these frozen
-- identities before launching. This leaf does not hash files or serve fields.
local collision_carrier = arg[3] == '--collision-carrier'
local mask_path = collision_carrier and assert(arg[4], 'projection mask required') or nil
local metadata_path = collision_carrier and assert(arg[5], 'verified mask metadata required') or nil
assert(not collision_carrier or arg[6] == nil, 'unexpected collision-carrier arguments')
local workpoint_path = not collision_carrier and arg[3] or nil

local function file_exists(path)
  local handle = io.open(path, 'rb')
  if handle then handle:close(); return true end
  return false
end

local function surface_path(path)
  return path:gsub('%.[pP][aA]0?$', '.pa-surf')
end

assert(source ~= output, 'standalone detachment must not overwrite its source')
assert(source:match('%.[pP][aA]0?$'),
       'source must be an ordinary .pa or controller-form .pa0, never .paN')
assert(not source:match('%.[pP][aA][1-9]%d*$'),
       'native PA-family response members are forbidden')
assert(output:match('%.[pP][aA]$'), 'output must use the standalone .pa suffix')
if workpoint_path then
  assert(source:match('%.[pP][aA]0$'), 'workpoint requires controller .pa0 source')
end
assert(file_exists(source), 'source PA does not exist')
assert(not file_exists(output), 'standalone output already exists')
local source_has_surface = file_exists(surface_path(source))
assert(not file_exists(surface_path(output)),
       'standalone output surface companion already exists')

local mask_metadata
if collision_carrier then
  assert(source:match('%.[pP][aA]0$'), 'collision carrier requires ordinary operating .pa0 source')
  mask_metadata = assert(loadfile(metadata_path), 'cannot load verified mask metadata')()
  assert(type(mask_metadata) == 'table' and mask_metadata.schema_version == 1
    and mask_metadata.role == 'simion_background_collision_carrier'
    and mask_metadata.source_kind == 'ordinary_operating_pa', 'invalid collision-carrier metadata')
  local keys = {schema_version=true,role=true,source_kind=true,source_sha256=true,
    mask_sha256=true,expected_rows=true,expected_extra_nodes=true,allowed_native_ids=true}
  for key in pairs(mask_metadata) do assert(keys[key], 'unknown collision-carrier metadata field') end
  for _, key in ipairs({'source_sha256','mask_sha256'}) do
    local digest=mask_metadata[key]
    assert(type(digest)=='string' and #digest==64 and digest:match('^[0-9a-fA-F]+$'),
      'verified SHA256 identity required')
  end
end

simion.pas:close()
local source_pa = assert(simion.pas:open(source), 'cannot open source PA')
if workpoint_path then
  local workpoint = assert(loadfile(workpoint_path), 'cannot load frozen workpoint')()
  assert(type(workpoint) == 'table' and type(workpoint.native_voltages) == 'table', 'workpoint native_voltages required')
  for key in pairs(workpoint) do assert(key == 'native_voltages', 'workpoint has unknown fields') end
  local count = 0
  for id, value in pairs(workpoint.native_voltages) do
    assert(type(id) == 'number' and id > 0 and id < math.huge and id % 1 == 0, 'workpoint native electrode ID must be a positive integer')
    assert(type(value) == 'number' and value == value and math.abs(value) < math.huge, 'workpoint voltage must be finite')
    count = count + 1
  end
  assert(count > 0, 'workpoint native_voltages must be nonempty')
  -- The producer has already checked exact family/model coverage. Lua table
  -- keys are unique after evaluation; overwritten duplicate literals cannot be detected here.
  source_pa:fast_adjust(workpoint.native_voltages)
end
local output_pa = assert(simion.pas:open(), 'cannot create standalone output PA')
output_pa:size(source_pa.nx, source_pa.ny, source_pa.nz)
output_pa.symmetry = source_pa.symmetry
output_pa.dx_mm, output_pa.dy_mm, output_pa.dz_mm =
  source_pa.dx_mm, source_pa.dy_mm, source_pa.dz_mm
output_pa.potential_type = source_pa.potential_type
if source_pa.potential_type == 'magnetic' then output_pa.ng = source_pa.ng end

local copy_mode
if output_pa.copy then
  output_pa:copy(source_pa)
  copy_mode = 'native_copy'
else
  copy_mode = 'point_fallback'
  for x, y, z in source_pa:points() do
    local potential, is_electrode = source_pa:point(x, y, z)
    output_pa:point(x, y, z, potential, is_electrode)
  end
end

-- Remove numerical projection flags only in the separate collision product.
-- False rows are physical coincident electrodes and must remain untouched.
local cleared_nodes = 0
if collision_carrier then
  assert(source_pa.potential_type == 'electric', 'collision carrier requires electric operating PA')
  local function integer(value, minimum)
    assert(type(value)=='number' and value==value and value>=minimum
      and value<=9007199254740991 and value%1==0, 'exact safe integer required')
    return value
  end
  local expected_rows=integer(mask_metadata.expected_rows,1)
  local expected_extra=integer(mask_metadata.expected_extra_nodes,1)
  assert(expected_extra<=expected_rows, 'extra count exceeds mask rows')
  local allowed={}
  assert(type(mask_metadata.allowed_native_ids)=='table', 'allowed native IDs required')
  for key,id in pairs(mask_metadata.allowed_native_ids) do
    integer(key,1);integer(id,1)
    assert(not allowed[id], 'duplicate allowed native ID')
    allowed[id]=true
  end
  assert(next(allowed), 'allowed native IDs must be nonempty')
  local mask=assert(io.open(mask_path,'rb'), 'cannot open projection mask')
  assert(mask:read('*l')=='x_gu,y_gu,z_gu,sheet_native_id,actual_native_id,is_extra_projected_node',
    'invalid projection mask header')
  local seen,rows={},0
  for line in mask:lines() do
    local x,y,z,sheet,actual,extra=line:match('^(%d+),(%d+),(%d+),(%d+),(%d+),(%a+)$')
    assert(x and (extra=='true' or extra=='false'), 'invalid typed projection mask row')
    x,y,z=integer(tonumber(x),0),integer(tonumber(y),0),integer(tonumber(z),0)
    sheet,actual=integer(tonumber(sheet),1),integer(tonumber(actual),1)
    assert(x<source_pa.nx and y<source_pa.ny and z<source_pa.nz, 'projection index outside PA')
    assert(allowed[sheet] and allowed[actual], 'undeclared projection native ID')
    local key=string.format('%.0f,%.0f,%.0f',x,y,z)
    assert(not seen[key], 'duplicate projection node');seen[key]=true
    local potential,metal=source_pa:point(x,y,z)
    assert(metal, 'projection mask node is not an electrode')
    local copied,copied_metal=output_pa:point(x,y,z)
    assert(copied==potential and copied_metal==metal, 'projection source copy differs')
    if extra=='true' then
      assert(sheet==actual, 'extra projection native IDs differ')
      output_pa:point(x,y,z,potential,false)
      local retained,flag=output_pa:point(x,y,z)
      assert(retained==potential and flag==false, 'collision carrier changed numerical potential')
      cleared_nodes=cleared_nodes+1
    end
    rows=rows+1
  end
  assert(mask:close())
  assert(rows==expected_rows and cleared_nodes==expected_extra, 'projection mask observed count differs')
end

-- A saved enhanced source carries a companion. Transfer each actual nonempty
-- offset tuple after the full node copy; nil components stay nil. SIMION 2020
-- documents each nonnil component in the open interval (0,1).
local surface_nodes = 0
if source_has_surface then
  assert(source_pa.surface_info and output_pa.surface_info, 'surface_info API required for enhanced source')
  local function valid_offset(value)
    return value == nil or (type(value) == 'number' and value == value and value > 0 and value < 1)
  end
  for x, y, z in source_pa:points() do
    local sx, sy, sz = source_pa:surface_info(x, y, z)
    assert(valid_offset(sx) and valid_offset(sy) and valid_offset(sz), 'invalid surface offset')
    if sx ~= nil or sy ~= nil or sz ~= nil then
      output_pa:surface_info(x, y, z, sx, sy, sz)
      surface_nodes = surface_nodes + 1
    end
    local ax, ay, az = output_pa:surface_info(x, y, z)
    assert(ax == sx and ay == sy and az == sz, 'surface offset transfer differs')
  end
end

-- These in-memory flags document intent, but SIMION 2020 does not persist
-- pa.refined reliably. Persistent qualification comes from the owning build
-- receipt, byte manifest, and independent reopen/node checks.
output_pa.refined = true
output_pa.refinable = false
output_pa:save(output)
output_pa:close()
source_pa:close()
assert(file_exists(output), 'standalone output was not written')
if source_has_surface and surface_nodes > 0 then
  assert(file_exists(surface_path(output)), 'standalone surface companion was not written')
end

print(string.format(
  'DETACHED_STANDALONE_PA_EXPORT=PASS copy_mode=%s source=%s output=%s',
  copy_mode, source, output))
if collision_carrier then print('COLLISION_CARRIER_CLEARED_NODES='..cleared_nodes) end
