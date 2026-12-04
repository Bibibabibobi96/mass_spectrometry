"""Software PA API double only: not native encoding/Refine/Fly evidence."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from msplatform.adapters.simion.resources import native_resource_path

HARNESS = r"""
local exporter,source,output,mask,metadata,expected=unpack(arg)
local original={["0,0,0"]={12.5,true},["1,0,0"]={-2,true},["2,0,0"]={4,false}}
local source_object
local function object(fresh)
  local pa={nx=3,ny=1,nz=1,symmetry='3dplanar',dx_mm=.5,dy_mm=1,dz_mm=2,potential_type='electric',data={}}
  if not fresh then for k,v in pairs(original) do pa.data[k]={v[1],v[2]} end end
  function pa:size(x,y,z) self.nx=x;self.ny=y;self.nz=z end
  function pa:copy(other) for k,v in pairs(other.data) do self.data[k]={v[1],v[2]} end end
  function pa:points() local x=-1;return function() x=x+1;if x<3 then return x,0,0 end end end
  function pa:point(x,y,z,...) local k=x..','..y..','..z;if select('#',...)>0 then local v,e=...;self.data[k]={v,e} end;return unpack(assert(self.data[k])) end
  function pa:surface_info(x,y,z,...) if select('#',...)>0 then local a,b,c=...;assert(a==.25 and b==nil and c==.75);self.surface=true end;if x==0 then return .25,nil,.75 end end
  function pa:close() end
  function pa:save(path)
    assert(fresh and path==output)
    assert(self.dx_mm==.5 and self.dy_mm==1 and self.dz_mm==2 and self.surface)
    for key,v in pairs(original) do
      assert(self.data[key][1]==v[1], 'potential changed')
      assert(self.data[key][2]==(key~='0,0,0' and v[2]), 'wrong flag cleared')
      assert(source_object.data[key][1]==v[1] and source_object.data[key][2]==v[2], 'source mutated')
    end
    local f=assert(io.open(path,'wb'));f:write('CARRIER');f:close()
    f=assert(io.open(path:gsub('%.pa$','.pa-surf'),'wb'));f:write('SURFACE');f:close()
  end
  return pa
end
simion={pas={}};function simion.pas:close() end
function simion.pas:open(path) if path then source_object=object(false);return source_object end;return object(true) end
arg={source,output,'--collision-carrier',mask,metadata}
local ok,err=pcall(assert(loadfile(exporter)))
if expected=='PASS' then assert(ok,err) else assert(not ok and tostring(err):find(expected,1,true),tostring(err)) end
"""


class ProjectionCollisionCarrierTest(unittest.TestCase):
    def test_strict_mask_and_preservation(self) -> None:
        lua = os.environ.get("SIMION_LUA_EXE") or shutil.which("lua") or shutil.which("lua5.1")
        if not lua:
            self.skipTest("standalone Lua unavailable; no native solver launched")
        header = "x_gu,y_gu,z_gu,sheet_native_id,actual_native_id,is_extra_projected_node\n"
        rows = "0,0,0,7,7,true\n1,0,0,7,8,false\n"
        meta = ("return {schema_version=1,role='simion_background_collision_carrier',"
                "source_kind='ordinary_operating_pa',source_sha256='" + "a"*64 + "',mask_sha256='" + "b"*64
                + "',expected_rows=2,expected_extra_nodes=1,allowed_native_ids={7,8}}")
        cases = {
            "valid": (rows, meta, "PASS"),
            "duplicate": (rows+rows.splitlines()[0]+"\n", meta, "duplicate projection node"),
            "unsafe": (rows.replace("0,0,0,", "9007199254740992,0,0,", 1), meta, "exact safe integer"),
            "outside": (rows.replace("0,0,0,", "3,0,0,", 1), meta, "projection index outside PA"),
            "fraction": (rows.replace("0,0,0,", "0.5,0,0,", 1), meta, "invalid typed"),
            "boolean": (rows.replace("true", "True"), meta, "invalid typed"),
            "unknown_id": (rows.replace("7,7,true", "9,9,true"), meta, "undeclared projection"),
            "different_id": (rows.replace("7,7,true", "7,8,true"), meta, "native IDs differ"),
            "count": (rows, meta.replace("expected_extra_nodes=1", "expected_extra_nodes=2"), "observed count differs"),
            "row_count": (rows, meta.replace("expected_rows=2", "expected_rows=3"), "observed count differs"),
            "negative": (rows.replace("0,0,0,", "-1,0,0,", 1), meta, "invalid typed"),
            "extra_metadata": (rows, meta.replace("schema_version=1", "extra=true,schema_version=1"), "unknown collision-carrier metadata field"),
            "unsafe_count": (rows, meta.replace("expected_rows=2", "expected_rows=9007199254740992"), "exact safe integer"),
            "hash": (rows, meta.replace("a"*64, "bad"), "SHA256 identity required"),
            "kind": (rows, meta.replace("ordinary_operating_pa", "response_member"), "invalid collision-carrier metadata"),
            "metadata_id": (rows, meta.replace("{7,8}", "{7,7}"), "duplicate allowed native ID"),
            "unflagged": (rows.replace("0,0,0,", "2,0,0,", 1), meta, "not an electrode"),
        }
        for name, (payload, metadata, expected) in cases.items():
            with self.subTest(name=name), tempfile.TemporaryDirectory() as temporary:
                root=Path(temporary)
                source=root/"source.pa0"; source.write_bytes(b"SOURCE")
                companion=root/"source.pa-surf"; companion.write_bytes(b"SOURCE-SURFACE")
                output=root/"carrier.pa"
                mask=root/"mask.csv"; mask.write_text(header+payload,encoding="utf8",newline="\n")
                spec=root/"verified.lua"; spec.write_text(metadata,encoding="utf8")
                harness=root/"harness.lua"; harness.write_text(HARNESS,encoding="utf8")
                result=subprocess.run([lua,str(harness),str(native_resource_path("export_detached_standalone_pa.lua")),str(source),str(output),str(mask),str(spec),expected],cwd=root,capture_output=True,text=True,timeout=10)
                self.assertEqual(result.returncode,0,result.stderr)
                self.assertEqual(source.read_bytes(),b"SOURCE")
                self.assertEqual(companion.read_bytes(),b"SOURCE-SURFACE")
                self.assertEqual(output.exists(),expected=="PASS")
                if expected=="PASS": self.assertIn("CLEARED_NODES=1",result.stdout)
