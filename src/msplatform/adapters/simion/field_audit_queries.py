"""Compile read-only SIMION field queries from already admitted audit inputs."""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from msplatform.contracts.particle_physics import kinetic_energy_ev
from msplatform.io.manifest_records import file_record

def _lua(value: Any) -> str:
    """Serialize the finite generated workbench contract, never executable user text."""
    if value is None:
        return "nil"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, (int, float)):
        return json.dumps(value, allow_nan=False)
    if isinstance(value, list):
        return "{" + ",".join(_lua(item) for item in value) + "}"
    if isinstance(value, dict):
        return "{" + ",".join("[" + _lua(key) + "]=" + _lua(item) for key, item in value.items()) + "}"
    raise TypeError(f"Unsupported workbench contract value {type(value).__name__}")


INTERFACE_AUDIT_LUA = r'''-- Read-only field queries; no workbench Fly, PA save, or Refine.
local offset=(arg[1]=='--') and 1 or 0
local r=assert(loadfile(assert(arg[1+offset])))()
if r.role=='mrtof_event_field_query' then
 local sample=assert(loadfile(r.adapter))()(r.joint_level,'raw_sample')
 local out=assert(io.open(r.output,'w'))
 out:write('sample_id,phi_v,ex_v_mm,ey_v_mm,ez_v_mm\n')
 for _,p in ipairs(r.points) do
  local values={sample(unpack(p.position_mm))}
  assert(#values==4,'complete actual scalar V/E required')
  out:write(p.sample_id)
  for _,value in ipairs(values) do
   assert(type(value)=='number' and value==value and math.abs(value)<math.huge,'nonfinite event field')
   out:write(string.format(',%.17g',value))
  end
  out:write('\n')
 end
 out:close()
 print('MRTOF_EVENT_FIELD_AUDIT=PASS samples='..#r.points)
 return
end
local c=assert(loadfile(r.config))()
local b=c.baseline
local waveforms=assert(loadfile(r.waveforms))()
local drive=assert(loadfile(r.drive))(waveforms)
local rf=assert(loadfile(r.kernel))().new{
 waveform='cosine',frequency_hz=b.electric.rf_frequency_hz,
 phase_rad=b.clock.rf_phase_rad,rf_amplitude_v=b.electric.rf_peak_to_peak_v/2,
 rf_scale=1,common_mode_scale=1,group_dc_v={0,0},rf_steps_per_period=c.numerics.rf_steps_per_period,
 electrodes={{electrode_id=1,electrode_group=1,polarity=1,common_mode_v=0}}}
-- Same explicit native voltage basis APIs as frozen probe_native_field.lua.
local pa=simion.pas:open(r.source_pa0)
for a,key in ipairs({'nx','ny','nz'}) do
 local expected=math.floor((c.native_projection.maximum_mm[a]-c.native_projection.origin_mm[a])/c.native_projection.grid_mm+0.5)+1
 assert(pa[key]==expected,'native source basis dimensions differ from frozen projection')
end
local sample=assert(loadfile(r.adapter))()(r.joint_level,'raw_sample')
local out=assert(io.open(r.output,'w'))
out:write('sample_id,source_phi_v,source_ex_local_v_mm,source_ey_local_v_mm,source_ez_local_v_mm,joint_phi_v,joint_ex_v_mm,joint_ey_v_mm,joint_ez_v_mm,source_elapsed_us,source_rf_differential_v')
for id=1,15 do out:write(',source_electrode_'..id..'_v') end
out:write('\n')
for _,p in ipairs(r.points) do
 local t=p.instrument_time_us-b.clock.epoch_us
 assert(t>=0,'source query precedes component epoch')
 local rf_value=rf.differential_at(p.instrument_time_us)
 local v=drive.voltages(c,t,rf_value)
 assert(#v==15,'source voltage basis must contain 15 electrodes')
 local q={}
 for a=1,3 do q[a]=(p.local_mm[a]-c.native_projection.origin_mm[a])/c.native_projection.grid_mm end
 for a,key in ipairs({'nx','ny','nz'}) do
  assert(math.floor(q[a])-1>=0 and math.ceil(q[a])+1<pa[key],'native source query lacks gradient halo')
 end
 assert(pa:inside_vc(unpack(q)),'native interface query outside source PA')
 local phi=pa:potential_vc(q[1],q[2],q[3],v)
 local ex,ey,ez=pa:field_vc(q[1],q[2],q[3],v)
 local j,jx,jy,jz=sample(unpack(p.position_mm))
 local values={phi,ex/c.native_projection.grid_mm,ey/c.native_projection.grid_mm,ez/c.native_projection.grid_mm,j,jx,jy,jz,t,rf_value}
 for id=1,15 do values[#values+1]=v[id] end
 for _,value in ipairs(values) do assert(type(value)=='number' and value==value and math.abs(value)<math.huge,'nonfinite interface field') end
 out:write(p.sample_id)
 for _,value in ipairs(values) do out:write(string.format(',%.17g',value)) end
 out:write('\n')
end
out:close()
print('MRTOF_INTERFACE_FIELD_AUDIT=PASS samples='..#r.points)
'''


def write_interface_field_query(audit: Path, execution: dict) -> None:
    """Emit the same-point actual-clock request and read-only native program."""
    (audit / "request.lua").write_text("return " + _lua(execution) + "\n", encoding="utf-8", newline="\n")
    (audit / "query.lua").write_text(INTERFACE_AUDIT_LUA, encoding="utf-8", newline="\n")


def route_event_field_queries(points: list[dict], binding: dict, *, mass: float, charge: int) -> dict:
    """Select the actual first-match native level and preserve its gradient halo."""
    levels = [*binding["refinement_windows"], binding]
    jobs: dict[int, dict] = {}
    for point in points:
        if not all(math.isfinite(v) for v in [point["instrument_time_us"], *point["position_mm"], *point["velocity_m_s"]]):
            raise ValueError("nonfinite actual event state")
        if point["instrument_time_us"] < points[0]["instrument_time_us"]:
            raise ValueError("observed event precedes canonical probe birth")
        selected = next(((rank, level) for rank, level in enumerate(levels[:-1])
            if all(lo <= x <= hi for x, (lo, hi) in zip(point["position_mm"], level["active_box_mm"]))),
            (len(levels)-1, binding))
        rank, level = selected
        grid = level["grid"]
        for axis, x in enumerate(point["position_mm"]):
            q = (x-grid["origin_mm"][axis])/grid["pitch_mm"][axis]
            if axis == 0:
                if grid["symmetry"] != "x" or grid["origin_mm"][0] != 0:
                    raise ValueError("event audit requires declared native x symmetry")
                q = abs(q)
            if (axis != 0 and math.floor(q)-1 < 0) or math.ceil(q)+1 >= grid["dimensions"][axis]:
                raise ValueError("event field query lacks the actual native gradient halo")
        point["kinetic_energy_per_charge_ev"] = kinetic_energy_ev(mass,*point["velocity_m_s"])/charge
        point["field_rank_zero_based"] = rank
        point["field_name"] = level.get("name", "global_fallback")
        jobs.setdefault(rank,dict(level=level,points=[]))["points"].append(point)
    return jobs


def write_event_field_queries(jobs: dict, output_directory: Path, *, scalar_adapter_path: str) -> list[dict]:
    """Emit only read-only scalar query jobs; never launch a native process."""
    (output_directory / "query.lua").write_text(INTERFACE_AUDIT_LUA,encoding="utf-8",newline="\n")
    compiled = []
    for rank, job in jobs.items():
        level = job["level"]
        grid = level["grid"]
        descriptor = dict(mode="native_static_pa",scalar_pa=level["sources"]["scalar_pa"],**grid)
        lua_path = output_directory / f"field_{rank:02d}.lua"
        raw = output_directory / f"field_{rank:02d}_samples.csv"
        lua_path.write_text("return " + _lua(dict(role="mrtof_event_field_query",adapter=scalar_adapter_path,
            joint_level=descriptor,points=job["points"],output=str(raw.resolve())))+"\n",encoding="utf-8",newline="\n")
        compiled.append(dict(rank_zero_based=rank,name=job["points"][0]["field_name"],
            scalar_field_identity=level["records"]["scalar_pa"], active_box_mm=level.get("active_box_mm"), grid=grid,
            point_ids=[point["sample_id"] for point in job["points"]], request=file_record(lua_path),
            program=str((output_directory / "query.lua").resolve()),raw_output=str(raw.resolve()),
            guard_path=descriptor["scalar_pa"]))
    return compiled
