-- Cold verification only. This program never creates or refines a PA.
assert(arg[1] == '--regional-reopen', 'expected regional reopen')

local function finite(value, label)
  assert(type(value) == 'number' and value == value and math.abs(value) < math.huge,
    label .. ' must be finite')
  return value
end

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
local raw_sample=assert(loadfile(spec.scalar_adapter))()
for _,level in ipairs(spec.levels) do
  assert(type(level.sources) == 'table' and #level.sources == count)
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
assert(type(spec.inventory_sha256)=='string' and #spec.inventory_sha256==64)
print('SIMION_REGIONAL_FAST_ADJUST_REOPEN=PASS '..spec.inventory_sha256)
