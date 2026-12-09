-- Sample the frozen B--E mirror responses on one regional PA lattice.
-- potential_vc returns V, field_vc returns V/gu; publish the private wire in mm and V/mm.
local spec=assert(dofile(assert(arg[1],'mirror sampling spec required')))
local function finite(v) return type(v)=='number' and v==v and math.abs(v)<math.huge end
local function closed(path)
  local prior=io.open(path,'rb')
  if prior then prior:close(); error('refusing to overwrite mirror samples') end
end
local function row(stream,values)
  for i,v in ipairs(values) do values[i]=string.format('%.17g',v) end
  assert(stream:write(table.concat(values,',')..'\n'))
end
assert(spec.schema_version==1 and spec.role=='mr_mirror_response_sampling','mirror sampling spec differs')
assert(#spec.responses==4 and table.concat(spec.groups,',')=='mirror_B,mirror_C,mirror_D,mirror_E',
  'four ordered mirror responses required')
assert(spec.symmetry=='3dplanar[x]' and spec.mirror_axes=='x','mirror symmetry required')
assert(spec.axis_output~=spec.field_output,'mirror sample outputs alias')
closed(spec.axis_output); closed(spec.field_output)
local grid,pitch,origin=spec.grid,spec.pitch_mm,spec.origin_mm
local y=(spec.axis_y_mm-origin[2])/pitch[2]
local gy=math.floor(y+0.5)
assert(math.abs(y-gy)<1e-8 and 0<=gy and gy<grid.ny,'mirror axis outside PA')
simion.pas:close()
local arrays={}
for i,path in ipairs(spec.responses) do
  assert(type(path)=='string' and path:lower():match('%.pa$'),'ordinary mirror PA required')
  local pa=assert(simion.pas:open(path),'cannot open mirror response')
  assert(pa.refinable==false and pa.potential_type=='electric' and pa.symmetry==spec.symmetry,
    'ordinary mirror electric PA differs')
  for key,value in pairs(grid) do assert(pa[key]==value,'mirror PA lattice differs: '..key) end
  arrays[i]=pa
end
local axis,field=assert(io.open(spec.axis_output,'w')),assert(io.open(spec.field_output,'w'))
local axis_header,field_header={'z_mm'},{'x_mm','z_mm','is_electrode'}
for _,name in ipairs(spec.groups) do
  for _,key in ipairs({'potential_v','ez_v_per_mm'}) do axis_header[#axis_header+1]=name..'_'..key end
  for _,key in ipairs({'potential_v','ex_v_per_mm','ey_v_per_mm','ez_v_per_mm'}) do
    field_header[#field_header+1]=name..'_'..key
  end
end
assert(axis:write(table.concat(axis_header,',')..'\n'))
assert(field:write(table.concat(field_header,',')..'\n'))
local xs,zs=spec.x_grid,spec.z_grid
local axis_count=0
for ix=0,xs.count-1 do
  local gx=xs.start+ix*xs.step
  local node_x=math.abs(gx)
  assert(gx==math.floor(gx) and node_x<grid.nx,'mirror x node outside PA')
  for iz=0,zs.count-1 do
    local gz=zs.start+iz*zs.step
    assert(gz==math.floor(gz) and 0<=gz and gz<grid.nz,'mirror z node outside PA')
    local z=origin[3]+gz*pitch[3]
    local line={origin[1]+gx*pitch[1],z}
    local center=gx==0 and {z} or nil
    local electrode=arrays[1]:electrode(node_x,gy,gz)
    assert(type(electrode)=='boolean','missing native mirror electrode flag')
    line[3]=electrode and 1 or 0
    for _,pa in ipairs(arrays) do
      assert(pa:electrode(node_x,gy,gz)==electrode,'mirror response electrode geometry differs')
      local v=pa:potential_vc(gx,gy,gz)
      local ex,ey,ez=pa:field_vc(gx,gy,gz)
      assert(finite(v) and finite(ex) and finite(ey) and finite(ez),'nonfinite mirror response sample')
      line[#line+1]=v; line[#line+1]=ex/pitch[1]; line[#line+1]=ey/pitch[2]; line[#line+1]=ez/pitch[3]
      if center then center[#center+1]=v; center[#center+1]=line[#line] end
    end
    row(field,line)
    if center then row(axis,center); axis_count=axis_count+1 end
  end
end
assert(axis_count==zs.count,'mirror response has no unique x=0 slice')
assert(axis:close()); assert(field:close())
simion.pas:close()
print('MIRROR_RESPONSE_SAMPLE=PASS')
