"""Five-slot IOB Lua readback against inert API doubles; no native claim."""
import copy
import os
import shutil
import pathlib
import subprocess
import tempfile
import unittest
from msplatform.adapters.simion.lua_serialization import lua_value
from msplatform.adapters.simion.resources import native_resource_path
from tests.contracts.test_support.dual_cone_transport import HARNESS

class SampledTracingIobTests(unittest.TestCase):
 def test_saved_iob_inert_build_reopen_and_refusals(self):
  lua=os.environ.get('SIMION_LUA_EXE') or shutil.which('lua') or shutil.which('lua5.1')
  if not lua:self.skipTest('standalone Lua not available')
  with tempfile.TemporaryDirectory() as d:
   root=pathlib.Path(d);seed=root/'seed.iob';seed.write_bytes(b'inert');out=root/'out.iob';control=root/'empty.fly2';control.write_text('particles{coordinates=0,}')
   out.with_suffix('.lua').write_text('-- inert Program');out.with_suffix('.fly2').write_text('particles{coordinates=0,}');binding=root/'basis.json';binding.write_text('{}');names=['vacuum','rf','ip','analyzer','detector'];rows=[]
   for i,name in enumerate(names,1):
    pa=root/(name+'.pa');pa.write_bytes(b'inert');r=dict(role=name,instance_index=i,priority_number=i,path=str(pa),grid=dict(nx=3,ny=3,nz=3,dx_mm=1,dy_mm=1,dz_mm=1),rotation=[[1,0,0],[0,1,0],[0,0,1]],placement=dict(x_mm=0,y_mm=0,z_mm=0,az_deg=0,el_deg=0,rt_deg=0,scale=1),physical_samples=[dict(gu=[0,0,0],metal=True,electrode_id=1),dict(gu=[1,0,0],metal=False)])
    if i>1:
     side=pa.with_suffix('.pa-surf');side.write_bytes(b'inert');w=root/(name+'.csv');w.write_text('0,0,0,.25,nil,nil\n');r.update(fractional_surface=str(side),surface_witnesses=str(w))
    rows.append(r)
   spec=dict(schema_version=1,role='ip_mr_sampled_tracing_iob',field_representation='assembly_sampled_basis_with_collision_geometry',scalar_binding=str(binding),response_fields=[],collision_roles=dict(zip(('background','rf','ip','analyzer','detector'),names)),instances=rows,seed_iob=str(seed),output_iob=str(out),empty_particle_control=str(control),bootstrap_paths=[str(root/f'iob_seed_placeholder_{i:02d}.pa0') for i in range(1,6)])
   code=(HARNESS.replace("electrode_numbers=spec.instances[1].response_ids}","electrode_numbers={},refinable=false}")
    .replace('function result:point(x,y,z)return 1,x==0 end',"function result:point(x,y,z)if (self.path or self.filename or ''):find('vacuum',1,true) then if failure=='background' then return 0,true end;return 0,false end;return 1,x==0 end\n function result:points()local i=-1;return function() i=i+1;if i<27 then return i%3,math.floor(i/3)%3,math.floor(i/9) end end end")
    .replace('getmetatable(instances).__len=function()return 1 end','getmetatable(instances).__len=function()return #spec.instances end')
    .replace(" local row=spec.instances[1]\n local path=mode:match('^verify')and row.path or spec.bootstrap_paths[1]", " for i,row in ipairs(spec.instances) do\n local path=mode:match('^verify')and row.path or spec.bootstrap_paths[i]")
    .replace(' slots[1]=item\nend'," if failure=='foreign_path' and i==3 then item.pa.path=item.pa.path..'.foreign' end\n slots[i]=item\n end\nend")
    .replace("arg={arg[1],mode,arg[5]}","arg={arg[1],mode,arg[5]}")
    .replace('function result:surface_info()if failure==\'surface\' then return .5,nil,nil end;return .25,nil,nil end',"function result:surface_info()if failure=='surface' then return .5,nil,nil end;if spec.instances[2].surface_state and norm(self.path or self.filename)==norm(spec.instances[2].path) then return nil end;return .25,nil,nil end")
    .replace("arg[3]..'/iob_core.lua'", "arg[3]..'/iob_core.lua'"))
   code=code[:code.index('arg={arg[1],mode,arg[5]}')]+"assert(loadfile(arg[5]..'/iob_core.lua'))()(spec,mode,function(path)return path end)\n"
   script=root/'harness.lua';script.write_text(code,encoding='utf8',newline='\n');request=root/'spec.lua'
   def run(mode,value,failure='valid'):
    request.write_text('return '+lua_value(value),encoding='utf8')
    return subprocess.run([str(lua),str(script),str(request),mode,failure,'unused',str(native_resource_path('iob_core.lua').parent)],cwd=root,capture_output=True,text=True,encoding='utf8',timeout=30)
   for mode,marker in [('build','SINGLE_REFLECTION_IOB=PASS'),('verify','IP_MR_SAMPLED_TRACING_COLD=PASS')]:
    p=run(mode,spec);self.assertEqual(p.returncode,0,p.stderr);self.assertIn(marker,p.stdout)
   bad=copy.deepcopy(spec);bad['instances'].pop(2)
   p=run('verify',bad);self.assertNotEqual(p.returncode,0);self.assertIn('requires five actual slots',p.stderr)
   bad=copy.deepcopy(spec);bad['instances'][0]['priority_number']=5
   p=run('verify',bad);self.assertNotEqual(p.returncode,0);self.assertIn('actual slot order differs',p.stderr)
   p=run('verify',spec,'foreign_path');self.assertNotEqual(p.returncode,0);self.assertIn('saved PA path differs',p.stderr)
   p=run('verify',spec,'background');self.assertNotEqual(p.returncode,0);self.assertIn('only zero vacuum nodes',p.stderr)
   p=run('verify',spec,'surface');self.assertNotEqual(p.returncode,0);self.assertIn('fractional surface readback differs',p.stderr)
   bad=copy.deepcopy(spec);bad['collision_roles']['rf']='foreign'
   p=run('verify',bad);self.assertNotEqual(p.returncode,0);self.assertIn('actual slot order differs',p.stderr)
   bad=copy.deepcopy(spec);bad['field_representation']='independent'
   p=run('verify',bad);self.assertNotEqual(p.returncode,0);self.assertIn('explicit field representation',p.stderr)
   bad=copy.deepcopy(spec);bad['scalar_binding']=str(root/'missing-basis.json')
   p=run('verify',bad);self.assertNotEqual(p.returncode,0);self.assertIn('scalar binding missing',p.stderr)
   bad=copy.deepcopy(spec);bad['instances'][1]['path']=str(root/'missing.pa')
   p=run('verify',bad);self.assertNotEqual(p.returncode,0);self.assertIn('input missing',p.stderr)
   companion=out.with_suffix('.lua');saved=companion.read_bytes();companion.unlink()
   p=run('verify',spec);self.assertNotEqual(p.returncode,0);self.assertIn('prepared companion is missing',p.stderr);companion.write_bytes(saved)
   empty=copy.deepcopy(spec);row=empty['instances'][1];local_surface=pathlib.Path(row['fractional_surface']);local_surface.unlink()
   row.pop('fractional_surface');row['fractional_surface']=str(pathlib.Path(row['path']).with_suffix('.pa-surf'))
   row['surface_state']=str(root/'empty-surface.json');pathlib.Path(row['surface_state']).write_text('{"schema_version":1,"mode":"empty","grid":[3,3,3],"pitch":[1,1,1],"scanned_nodes":27,"offset_nodes":0}',encoding='utf8')
   pathlib.Path(row['surface_witnesses']).write_text('0,0,0,nil,nil,nil\n',encoding='utf8')
   p=run('verify',empty);self.assertEqual(p.returncode,0,p.stderr)
   local_surface.write_bytes(b'unexpected')
   p=run('verify',empty);self.assertNotEqual(p.returncode,0);self.assertIn('empty surface has unexpected companion',p.stderr)
