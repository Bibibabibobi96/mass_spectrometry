-- Reconstruct a private native Fast Adjust family from one raw PA# and
-- manifest-bound standalone response objects.  Published .paN members are
-- never accepted by this helper.
--
-- Usage:
--   ... --controller RAW.pa# OUTPUT.pa0 EXPECTED_COUNT
--   ... --append RESPONSE.pa OUTPUT.paN

local mode = assert(arg[1], 'mode is required')

local function exists(path)
  local handle = io.open(path, 'rb')
  if handle then handle:close(); return true end
  return false
end

local function finite(value, label)
  assert(type(value) == 'number' and value == value and math.abs(value) < math.huge,
    label .. ' must be finite')
  return value
end

local function append_response(input, destination, copy_content)
  assert(destination:match('%.[pP][aA][1-9]%d*$'), 'response destination must use a positive .paN suffix')
  assert(not exists(destination), 'native response output already exists')
  local output = assert(simion.pas:open(), 'cannot create native response object')
  output:size(input.nx, input.ny, input.nz)
  output.symmetry = input.symmetry
  output.dx_mm, output.dy_mm, output.dz_mm = input.dx_mm, input.dy_mm, input.dz_mm
  output.potential_type = input.potential_type
  if input.potential_type == 'magnetic' then output.ng = input.ng end
  if copy_content then copy_content(output,input) else output:copy(input) end
  output.refined,output.refinable=true,false
  output:save(destination)
  output:close()
  assert(exists(destination), 'native response output was not written')
end

-- Both variants are existing managed artifacts: detached corridor input above,
-- and exact already-solved ordinary regional input in these whole-family operations.
if mode == '--regional-build' or mode == '--regional-reopen' then
  assert(#arg == 2, 'regional operation requires one managed control')
  local spec = assert(loadfile(arg[2]))()
  assert(type(spec.levels) == 'table' and #spec.levels > 0, 'regional basis requires an ordered nonempty grid inventory')
  local count=assert(spec.response_count)
  assert(count>=2 and count<=127 and count==math.floor(count),'unsupported response count')
  local function shape(pa, level)
    local n, d = level.dimensions, level.pitch_mm
    assert(pa.nx == n[1] and pa.ny == n[2] and pa.nz == n[3]
      and pa.dx_mm == d[1] and pa.dy_mm == d[2] and pa.dz_mm == d[3]
      and pa.symmetry == '3dplanar[x]' and pa.potential_type == 'electric', 'regional electric grid differs')
  end
  local raw_sample
  if mode == '--regional-reopen' then raw_sample=assert(loadfile(spec.scalar_adapter))() end
  for _,level in ipairs(spec.levels) do
    assert(type(level.sources) == 'table' and #level.sources == count)
    if mode == '--regional-build' then
      for i=0,count do assert(not exists(level.stem..'.pa'..i), 'regional output already exists') end
      assert(not exists(level.stem..'.pa#'), 'regional raw seed output already exists')
      local anchor = assert(simion.pas:open(level.sources[1]))
      shape(anchor, level)
      local seed = assert(simion.open_gem(level.seed_gem):to_pa())
      shape(seed, level)
      seed.filename = level.stem..'.pa#'
      local slot = 0
      for x,y,z in seed:points() do
        if seed:electrode(x,y,z) then
          assert(anchor:electrode(x,y,z), 'regional virtual palette escapes physical metal')
          slot = slot + 1
          seed:point(x,y,z,slot,true)
          if slot == count then break end
        end
      end
      assert(slot==count, 'regional virtual palette lacks physical sites')
      seed:refine{solutions={0},disk=false}
      seed:save(level.stem..'.pa0')
      seed:close()
      assert(not exists(level.stem..'.pa#'), 'regional raw seed must not be persisted')
      for i,path in ipairs(level.sources) do
        assert(path:lower():match('%.pa$'), 'region requires its admitted ordinary field')
        local source = assert(simion.pas:open(path))
        shape(source,level)
        append_response(source,level.stem..'.pa'..i)
        if source ~= anchor then source:close() end
      end
      anchor:close()
    else
      -- Reopen indexed files cold before the runtime's exact baseline load.
      local center = {}
      for axis,n in ipairs(level.dimensions) do center[axis]=math.floor((n-1)/2) end
      local pos, sample_grid = {}, {}
      for axis,index in ipairs(center) do
        local origin, pitch = level.origin_mm[axis], level.pitch_mm[axis]
        pos[axis] = origin + index*pitch
        sample_grid[axis] = (pos[axis]-origin)/pitch
      end
      local baseline, encoding_roundoff
      for i,path in ipairs(level.sources) do
        local source = assert(simion.pas:open(path))
        local indexed = assert(simion.pas:open(level.stem..'.pa'..i))
        shape(source,level);shape(indexed,level)
        local v,metal = source:point(unpack(center))
        local w,flag = indexed:point(unpack(center))
        assert(v==w and metal==flag,'indexed regional response changed a native sample')
        if i==1 then
          -- Indexed bytes use point above; runtime equivalence uses the same native lookup on both fields.
          baseline=finite(source:potential_vc(unpack(sample_grid)),'regional baseline potential')
          -- Same binary64 PA electrode-bit encoding rule as scalar_field_adapter.
          encoding_roundoff=8*2^-52*math.max(1,math.abs(2*finite(source.debug_max_voltage,'PA header maximum')+baseline))
        end
        source:close();indexed:close()
      end
      local settings={10000}; for i=2,count do settings[i]=0 end
      local binding = {mode='native_static_pa',scalar_pa=level.stem..'.pa0',symmetry='x',
        origin_mm=level.origin_mm,pitch_mm=level.pitch_mm,dimensions=level.dimensions,
        fast_adjust_voltages_v=settings,fast_adjust_boundary_pa=level.sources[1]}
      local v,x,y,z=raw_sample(binding,'raw_sample')(unpack(pos))
      v=finite(v,'combined regional baseline')
      assert(math.abs(v-baseline)<=encoding_roundoff,
        string.format('combined regional baseline differs from original native sample (%s): %.17g vs %.17g V',
          level.label,v,baseline))
      finite(x,'regional Ex');finite(y,'regional Ey');finite(z,'regional Ez')
      print(string.format('SIMION_REGIONAL_RUNTIME_BASELINE %s %.17g %.17g %.17g %.17g',level.label,v,x,y,z))
    end
  end
  if mode == '--regional-reopen' then
    assert(type(spec.inventory_sha256)=='string' and #spec.inventory_sha256==64)
    print('SIMION_REGIONAL_FAST_ADJUST_REOPEN=PASS '..spec.inventory_sha256)
  end
  return
end

if mode == '--append' then
  assert(#arg == 3, 'append requires one standalone source and one native destination')
  local source = assert(arg[2])
  assert(source:match('%.[pP][aA]$'), 'response source must be a standalone .pa')
  local input = assert(simion.pas:open(source), 'cannot open standalone response: ' .. source)
  assert(input.refinable ~= true, 'standalone response must not be refinable')
  append_response(input,assert(arg[3]),function(output,detached)
    if pcall(function() output:copy(detached) end) then return end
    for x,y,z in detached:points() do
      local potential,electrode=detached:point(x,y,z)
      output:point(x,y,z,finite(potential,'response potential'),electrode)
    end
  end)
  input:close()
  print('NATIVE_FAST_ADJUST_RESPONSE_APPEND=PASS destination=' .. arg[3])
  return
end

assert(mode == '--controller', 'mode must be --controller or --append')
local raw_path = assert(arg[2], 'raw PA# is required')
local output = assert(arg[3], 'controller PA0 is required')
local expected_count = assert(tonumber(arg[4]), 'expected response count is required')
assert(expected_count == math.floor(expected_count) and expected_count > 0,
  'expected response count must be a positive integer')
assert(raw_path:match('%.[pP][aA]#$'), 'raw input must end in .pa#')
assert(output:match('%.[pP][aA]0$'), 'controller output must end in .pa0')
assert(raw_path == output:gsub('%.[pP][aA]0$', '.pa#'),
  'raw and controller must share one private family prefix')
assert(not exists(output), 'controller output already exists')
local raw = assert(simion.pas:open(raw_path), 'cannot open private raw PA#')
assert(raw.nx >= 3 and raw.ny >= 3 and (raw.nz >= 3 or
  (raw.nz == 1 and raw.symmetry_type == '2dcylindrical')),
  'native family grid must be 3D or a 2D cylindrical plane')
raw:refine{solutions={0}}
raw:close()
assert(exists(output), 'solutions={0} did not create the controller')
local controller = assert(simion.pas:open(output), 'cannot reopen private controller')
local inventory = controller.electrode_numbers
assert(type(inventory) == 'table' and #inventory == expected_count,
  'controller adjustable inventory count differs')
local seen = {}
for _, identifier in ipairs(inventory) do
  assert(type(identifier) == 'number' and identifier == math.floor(identifier)
    and identifier >= 1 and identifier <= expected_count,
    'controller adjustable inventory is invalid')
  assert(not seen[identifier], 'controller adjustable inventory contains duplicates')
  seen[identifier] = true
end
for identifier = 1, expected_count do
  assert(seen[identifier], 'controller is missing adjustable electrode ' .. identifier)
end
controller:close()
print(string.format('NATIVE_FAST_ADJUST_CONTROLLER=PASS responses=%d', expected_count))
