-- Build one actual frontend raw geometry; no fields, particles or flight.
local directory=assert(debug.getinfo(1,'S').source:sub(2):gsub('\\','/'):match('^(.*)/'))
local geometry=assert(loadfile(directory..'/gem2pa_geometry.lua'))()
local spec=dofile(assert(arg[1],'raw geometry specification required'))
assert(spec.role=='simion_frontend_raw_geometry' and spec.schema_version==1,'unsupported raw geometry spec')
local prior=io.open(spec.output,'rb')
if prior then prior:close();error('refusing to overwrite raw geometry') end
geometry.gem2pa(spec.gem,spec.output,nil)
simion.pas:close()
local pa=assert(simion.pas:open(spec.output))
for key,value in pairs(spec.grid) do assert(pa[key]==value,'raw geometry grid differs: '..key) end
assert(pa.potential_type=='electric','raw geometry must be electric')
if spec.ideal_surface_projection then
  -- The coarse constraints change the electrostatic solve only. This raw PA
  -- is never a workbench collision carrier; the physical grid is separate.
  assert(spec.raw_purpose=='field_constraints' and #spec.ideal_surface_projection>0,
    'projected sheets are permitted only on a field-constraints PA')
  local origin=assert(spec.origin_mm,'field-constraints PA origin required')
  local pitch={pa.dx_mm,pa.dy_mm,pa.dz_mm}
  assert(#origin==3,'projected sheets require an explicit world origin')
  for i=1,3 do
    assert(type(pitch[i])=='number' and pitch[i]>0 and pitch[i]<math.huge,
      'projected sheets require finite positive axis pitches')
  end
  local dimensions={pa.nx,pa.ny,pa.nz}
  local voltages={}
  for _,binding in ipairs(assert(spec.static_electrode_voltages,'static voltage bindings required')) do
    assert(type(binding.native_id)=='number' and binding.native_id>0
      and binding.native_id==math.floor(binding.native_id) and voltages[binding.native_id]==nil,
      'invalid or duplicate static electrode binding')
    assert(type(binding.voltage_v)=='number' and binding.voltage_v==binding.voltage_v
      and math.abs(binding.voltage_v)<math.huge,'finite static voltage required')
    voltages[binding.native_id]=binding.voltage_v
  end
  local mask_path=assert(spec.projected_node_mask,'projected node mask required')
  local existing=io.open(mask_path,'rb')
  if existing then existing:close();error('refusing to overwrite projected node mask') end
  local mask=assert(io.open(mask_path,'wb'))
  assert(mask:write('x_gu,y_gu,z_gu,sheet_native_id,actual_native_id,is_extra_projected_node\n'))
  for _,sheet in ipairs(spec.ideal_surface_projection) do
    local axis=sheet.axis+1
    local lo,hi=sheet.gu_start,sheet.gu_end
    assert(axis>=1 and axis<=3 and lo[axis]==sheet.row_index and hi[axis]==sheet.row_index,
      'projected sheet must occupy one grid row')
    assert(origin[axis]+sheet.row_index*pitch[axis]==sheet.projected_coordinate_mm,
      'projected sheet plane differs from its grid row')
    if spec.exact_physical_sheet_rows then
      assert(sheet.projected_coordinate_mm==sheet.world_coordinate_mm,
        'local physical sheet was moved from its original plane')
    end
    for i=1,3 do
      assert(lo[i]==math.floor(lo[i]) and hi[i]==math.floor(hi[i])
        and lo[i]>=0 and lo[i]<=hi[i] and hi[i]<dimensions[i], 'projected sheet outside its grid')
    end
    local inclusion=sheet.inclusion
    assert(inclusion.kind=='rectangle' or inclusion.kind=='disk','unsupported projected sheet shape')
    local count=0
    for z=lo[3],hi[3] do for y=lo[2],hi[2] do for x=lo[1],hi[1] do
      local inside=true
      if inclusion.kind=='disk' then
        local position={x,y,z}
        local distance2=0
        for i=1,3 do
          if i~=axis then
            local delta=origin[i]+position[i]*pitch[i]-inclusion.center_mm[i]
            distance2=distance2+delta*delta
          end
        end
        inside=distance2<=inclusion.radius_mm*inclusion.radius_mm
      end
      if inside then
        local eid,metal=pa:point(x,y,z)
        if metal then
          assert(eid==sheet.native_id or (voltages[eid]~=nil and voltages[sheet.native_id]~=nil
            and voltages[eid]==voltages[sheet.native_id]),
            'projected sheet intersects a different or unbound voltage: '..sheet.member_id)
        else
          pa:point(x,y,z,sheet.native_id,true)
          eid=sheet.native_id
        end
        assert(mask:write(string.format('%d,%d,%d,%d,%d,%s\n',x,y,z,sheet.native_id,eid,
          metal and 'false' or 'true')))
        count=count+1
      end
    end end end
    assert(count>0 and count==sheet.node_count,'projected sheet node count differs: '..sheet.member_id)
    print(string.format('FIELD_SHEET_CONSTRAINT %s %d %d %d',sheet.member_id,sheet.native_id,sheet.row_index,count))
  end
  assert(mask:close())
  pa:save(spec.output)
  pa:close()
  -- Authenticate the cold raw PA against the full sparse projection mask.
  pa=assert(simion.pas:open(spec.output))
  local cold_mask=assert(io.open(mask_path,'rb'))
  assert(cold_mask:read('*l')=='x_gu,y_gu,z_gu,sheet_native_id,actual_native_id,is_extra_projected_node')
  for line in cold_mask:lines() do
    local x,y,z,sheet,eid,extra=line:match('^(%d+),(%d+),(%d+),(%d+),(%d+),(%a+)$')
    assert(x and (extra=='true' or extra=='false'),'invalid projected node mask')
    local actual,metal=pa:point(tonumber(x),tonumber(y),tonumber(z))
    assert(metal and actual==tonumber(eid) and (actual==tonumber(sheet)
      or (voltages[tonumber(sheet)]~=nil and voltages[actual]~=nil
      and voltages[tonumber(sheet)]==voltages[actual])),
      'cold projected node constraint differs')
  end
  assert(cold_mask:close())
  print('FIELD_CONSTRAINT_COLD_REOPEN=PASS')
end
-- Optional namespace witnesses use the native raw PA, never duplicate GEM/CSG.
-- Official SIMION2020 integer point() describes RAW metal/potential values.
-- electrode_numbers is fast-adjustable metadata, not a raw PA# namespace.
local samples={}
for _,sample in ipairs(spec.physical_samples) do samples[#samples+1]=sample end
if spec.electrode_witness_ids then
  local expected,remaining={},0
  for _,eid in ipairs(spec.electrode_witness_ids) do
    assert(type(eid)=='number' and eid==math.floor(eid) and eid>0 and not expected[eid],
      'electrode witness IDs must be distinct positive integers')
    expected[eid]=true;remaining=remaining+1
  end
  assert(remaining>0,'electrode witness IDs must not be empty')
  local actual={}
  local scanned,started=0,os.clock()
  for z=0,pa.nz-1 do
    for y=0,pa.ny-1 do
      for x=0,pa.nx-1 do
        local eid,metal=pa:point(x,y,z);scanned=scanned+1
        if metal then
          assert(expected[eid],'raw geometry has an undeclared electrode')
          if not actual[eid] then
            samples[#samples+1]={gu={x,y,z},electrode_id=eid,label='native-electrode-'..eid}
            actual[eid]=true;remaining=remaining-1
          end
        end
      end
    end
  end
  assert(remaining==0,'raw geometry has no integer witness for a declared electrode')
  print(string.format('GEOMETRY_NAMESPACE_SCAN=PASS NODES=%d CPU_SECONDS=%.17g',scanned,os.clock()-started))
end
if spec.mirror_x then
  assert(pa.symmetry=='3dplanar[x]' and pa.mirror_x and not pa.mirror_y and not pa.mirror_z,'OA mirror axes differ')
end
for _,sample in ipairs(samples) do
  local potential,metal=pa:point(unpack(sample.gu))
  local expected=sample.metal~=false
  assert(metal==expected and (not expected or potential==sample.electrode_id),'raw physical electrode sample differs: '..sample.label)
end
if spec.fractional_surface then
  local companion=io.open(spec.fractional_surface,'rb')
  local empty=companion==nil
  if companion then local first=companion:read(1);companion:close();assert(first~=nil,'fractional surface companion empty') end
  local scanned,offsets=0,0
  if empty then
    assert(spec.surface_state,'fractional surface companion missing')
    for x,y,z in pa:points() do
      local sx,sy,sz=pa:surface_info(x,y,z)
      scanned=scanned+1
      if sx~=nil or sy~=nil or sz~=nil then offsets=offsets+1 end
    end
    assert(scanned==pa.nx*pa.ny*pa.nz and offsets==0,'missing companion with nonempty or incomplete fractional surface')
  end
  local output=assert(io.open(spec.surface_witnesses,'wb'))
  local witnessed=0
  for _,sample in ipairs(samples) do
    if sample.metal~=false then
      for axis=1,3 do
        for _,direction in ipairs({-1,1}) do
          local q={sample.gu[1],sample.gu[2],sample.gu[3]}
          local dimensions={pa.nx,pa.ny,pa.nz}
          while q[axis]+direction>=0 and q[axis]+direction<dimensions[axis] do
            local nextq={q[1],q[2],q[3]};nextq[axis]=nextq[axis]+direction
            local _,metal=pa:point(unpack(nextq))
            if metal~=true then
              if direction<0 then q=nextq end
              local sx,sy,sz=pa:surface_info(unpack(q))
              output:write(string.format('%d,%d,%d,%s,%s,%s\n',q[1],q[2],q[3],
                sx and string.format('%.17g',sx) or 'nil',sy and string.format('%.17g',sy) or 'nil',sz and string.format('%.17g',sz) or 'nil'))
              witnessed=witnessed+1;break
            end
            q=nextq
          end
        end
      end
    end
  end
  assert(witnessed>0);assert(output:close())
  if spec.surface_state then
    local report=assert(io.open(spec.surface_state,'wb'))
    local scan_value=empty and tostring(scanned) or 'null'
    local offset_value=empty and '0' or 'null'
    assert(report:write(string.format('{"schema_version":1,"mode":"%s","grid":[%d,%d,%d],"pitch":[%.17g,%.17g,%.17g],"scanned_nodes":%s,"offset_nodes":%s}\n',
      empty and 'empty' or 'present',pa.nx,pa.ny,pa.nz,pa.dx_mm,pa.dy_mm,pa.dz_mm,scan_value,offset_value)))
    assert(report:close())
  end
end
pa:close()
print('BUILD_GEOMETRY=PASS ROLE='..spec.domain_id)
