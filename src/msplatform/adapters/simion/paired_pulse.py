"""SIMION finite-pulse native controls and actual event evidence decoding."""
from __future__ import annotations
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from typing import Any
import json
from pathlib import Path
from msplatform.io.manifest_records import file_record, record_path
import csv
import math
from msplatform.adapters.simion import trajectory_quality
from msplatform.execution.resources import resource_path
from msplatform.adapters.simion.native_completion import require_one_fly_completion
from msplatform.contracts.particle_state import binary64_serialization_close
from msplatform.adapters.simion.lua_serialization import lua_value
from msplatform.adapters.simion.particle_source_wire import canonical_clock_lua, render_restart_fly2
from msplatform.contracts.paired_pulse_identity import (
    pulse_source_identity, record_fingerprint, simion_field_identity, simion_numerical_identity,
)
from msplatform.io import paired_pulse_observation_table as _observation_table

def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _write(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8", newline="\n")


_IOB_TASK = r'''-- One-slot OA container preparation/reopen only; no PA save or adjustment.
local s=dofile(native_path(assert(arg[1])));local mode=assert(arg[2])
assert(s.schema_version==1 and s.role=='paired_accelerator_pulse_iob_build','invalid OA IOB spec')
assert(mode=='build' or mode=='verify','unsupported OA IOB task')
local originals={}
for _,path in ipairs({s.program,s.fly2}) do
 local f=assert(io.open(native_path(path),'rb'));originals[path]=f:read('*a');f:close()
end
-- Numerical quality belongs to the frozen workbench Program callbacks. A
-- command-script global is neither the Program context nor a saved IOB fact.
local program=originals[s.program]
assert(tonumber(program:match('trajectory_quality%s*=%s*([+-]?%d+)%s*[,}]'))==s.trajectory_quality,
 'frozen OA Program trajectory quality differs')
assert(program:find('function callbacks.load() sim_trajectory_quality=cfg.trajectory_quality end',1,true) and
 program:find('segment.load=callbacks.load',1,true) and
 program:find('segment.initialize_run=callbacks.initialize_run',1,true),
 'frozen OA Program must apply quality on load and initialize_run')
if mode=='build' then
 simion.command('"'..native_path(s.seed_iob)..'"')
 assert(#simion.wb.instances==1,'one-slot public seed required')
 local item=simion.wb.instances[1]
 item.pa.filename=native_path(s.field_pa);item.pa:load();item:_debug_update_size()
 item.x,item.y,item.z=s.origin.x,s.origin.y,s.origin.z
 item.az,item.el,item.rt,item.scale=0,0,0,1
 simion.wb:load_particles(native_path(s.fly2))
 local ok,err=pcall(function() simion.wb:save(native_path(s.iob)) end)
 for path,data in pairs(originals) do local f=assert(io.open(native_path(path),'wb'));f:write(data);f:close() end
 assert(ok,err)
else
 simion.command('"'..native_path(s.iob)..'"')
end
assert(#simion.wb.instances==1,'saved OA workbench instance count differs')
local item=simion.wb.instances[1]
local function key(path) return path:gsub('\\','/'):lower() end
assert(key(native_path(item.pa.path))==key(native_path(s.field_pa)),'saved OA field path differs')
for _,name in ipairs({'nx','ny','nz','dx_mm','dy_mm','dz_mm'}) do
 assert(item.pa[name]==s.grid[name],'saved OA grid differs: '..name)
end
assert(item.x==s.origin.x and item.y==s.origin.y and item.z==s.origin.z and
 item.az==0 and item.el==0 and item.rt==0 and item.scale==1,'saved OA pose differs')
for path,data in pairs(originals) do
 local f=assert(io.open(native_path(path),'rb'));local actual=f:read('*a');f:close()
 assert(actual==data,'IOB task altered prepared companion: '..path)
end
print('PAIRED_ACCELERATOR_PULSE_IOB_'..mode:upper()..'=PASS INSTANCES=1 FLY=False')
'''


def _program(config: dict, particle_ids: list[int], source_time: float, code_root: Path) -> str:
    components = {
        "pulse_math": code_root / "src/msplatform/adapters/simion/resources/voltage_waveforms.lua",
        "pulse_hook": code_root / "src/msplatform/adapters/simion/resources/pulse_timing_hook.lua",
        "oa_adapter": code_root / "src/msplatform/adapters/simion/resources/paired_accelerator_pulse.lua",
    }
    embedded = "\n".join(f"local {name}=(function()\n{path.read_text(encoding='utf-8')}\nend)()"
                         for name, path in components.items())
    return f'''simion.workbench_program()
sim_segment_global=1
{embedded}
local single_flight_source_particle_id={lua_value(particle_ids)}
local single_flight_particle_id_offset=0
local single_flight_time_origin_us={lua_value([source_time]*len(particle_ids))}
{canonical_clock_lua()}
local cfg={lua_value(config)}
local columns={lua_value(list(_observation_table.COLUMNS))}
local function emit(row)
 local values={{}}
 for i,key in ipairs(columns) do
  local value=row[key]
  if value==nil then values[i]=''
  elseif type(value)=='number' then values[i]=string.format('%.17g',value)
  else values[i]=value end
 end
 print('PAIRED_ACCELERATOR_PULSE_ROW='..table.concat(values,','))
end
local pulse=pulse_hook.new{{canonical_clock=single_flight_instrument_time_us,voltage_waveforms=pulse_math,
 pulse_time_us=cfg.on_us,pulse_width_us=cfg.off_us-cfg.on_us,pulse_mode=function() return 1 end}}
local callbacks=oa_adapter.new(cfg,{{clock=single_flight_instrument_time_us,
 row_index=single_flight_source_row_index,particle_id=single_flight_canonical_particle_id,
 restore_velocity=single_flight_restore_source_velocity,pulse=pulse,waveforms=pulse_math,emit=emit}})
segment.load=callbacks.load
segment.initialize_run=callbacks.initialize_run
segment.initialize=callbacks.initialize
segment.efield_adjust=callbacks.efield_adjust
segment.tstep_adjust=callbacks.tstep_adjust
segment.other_actions=callbacks.other_actions
segment.terminate=callbacks.terminate
segment.terminate_run=callbacks.terminate_run
'''


def render_simion_batches(
    plan: dict, static: dict, selection: dict, source: dict, output_dir: Path,
    batches: list[list[int]], *, field_pa: Path, code_root: Path, seed_iob: Path,
    batch_indices: list[int] | None = None,
) -> list[dict]:
    """Render admitted explicit source slices into native Program/FLY2/IOB tasks."""
    baseline = field_pa.resolve()
    recorded = {int(row["particle_id"]): row for row in selection["selected_rows"]}
    quality = plan["numerics"]["simion_trajectory_quality"]
    trajectory_quality.validate_program_trajectory_quality(quality)
    if plan["pulse"]["on_us"]+(plan["pulse"]["off_us"]-plan["pulse"]["on_us"]) != plan["pulse"]["off_us"]:
        raise ValueError("shared pulse hook cannot represent the exact declared OFF edge")
    grid = static["native_geometry_compilation"]["grid"]
    shape = dict(grid["dimensions"], **{axis+"_mm":value for axis,value in zip(("dx","dy","dz"),
                 (grid["cell_mm_xyz"][a] for a in "xyz"), strict=True)})
    output_dir = output_dir.resolve()
    tasks = []
    indices = list(range(1,len(batches)+1)) if batch_indices is None else batch_indices
    if len(indices)!=len(batches) or len(set(indices))!=len(indices) or any(type(i) is not int or i<1 for i in indices):
        raise ValueError("batch indices must be distinct positive integers")
    for index, ids in zip(indices,batches,strict=True):
        directory = output_dir/f"batch_{index:04d}"
        directory.mkdir(parents=True)
        paths = {name:(directory/name).resolve() for name in ("paired_pulse.lua","paired_pulse.fly2","paired_pulse.iob","build_iob.lua","build_spec.lua")}
        fly_rows = [dict(particle_id=str(pid),instrument_time_us=str(plan["source_time_us"]),
                        mass_amu=format(source[pid]["mass_amu"], ".17g"),charge_state=str(source[pid]["charge_state"]),
                        **{f"position_{a}_mm":format(source[pid][f"{a}_mm"], ".17g") for a in "xyz"},
                        **{f"velocity_{a}_m_s":format(source[pid][f"v{a}_m_per_s"], ".17g") for a in "xyz"}) for pid in ids]
        velocities = [[float(recorded[pid][f"v{a}_mm_per_us"]) for a in "xyz"] for pid in ids]
        if any(not math.isfinite(v) for vector in velocities for v in vector):
            raise ValueError("nonfinite original source velocity")
        config = dict(field_pa=baseline.as_posix(),grid=shape,origin=grid["instance_origin_mm"],
                      trajectory_quality=quality,maximum_step_us=plan["numerics"]["maximum_step_us"],
                      source_time_us=plan["source_time_us"],on_us=plan["pulse"]["on_us"],off_us=plan["pulse"]["off_us"],
                      observation_times_us=plan["observation_times_us"],particle_count=len(ids),
                      velocities_mm_per_us=velocities,
                      birth_times_us=[selection["original_birth_times_us"][pid] for pid in ids])
        _write(paths["paired_pulse.lua"],_program(config,ids,plan["source_time_us"],code_root))
        _write(paths["paired_pulse.fly2"],render_restart_fly2(fly_rows))
        spec = dict(schema_version=1,role="paired_accelerator_pulse_iob_build",field_pa=baseline.as_posix(),
                    grid=shape,origin=grid["instance_origin_mm"],trajectory_quality=quality,seed_iob=seed_iob.resolve().as_posix(),
                    program=paths["paired_pulse.lua"].as_posix(),fly2=paths["paired_pulse.fly2"].as_posix(),iob=paths["paired_pulse.iob"].as_posix())
        _write(paths["build_spec.lua"],"return "+lua_value(spec)+"\n")
        native_path_source = resource_path("native_run_path.lua").read_text(encoding="utf-8-sig")
        _write(paths["build_iob.lua"], "local native_path=(function()\n"+native_path_source+"\nend)()\n"+_IOB_TASK)
        tasks.append(dict(batch_index=index,particle_ids=ids,particle_count=len(ids),
                          paths={key:str(value) for key,value in paths.items()},
                          original_mother_particle_ids=plan["original_mother_particle_ids"],
                          original_birth_times_us=plan["original_birth_times_us"],
                          clock_epoch_id=plan["clock_epoch_id"],instrument_epoch_us=plan["instrument_epoch_us"],
                          source_time_us=plan["source_time_us"],field_pa=str(baseline)))
    return tasks


def _json_once(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True,exist_ok=True)
    if path.exists():
        if _read(path)!=value:
            raise ValueError(f"refuse to replace frozen preparation: {path}")
        return
    _write(path,json.dumps(value,indent=2,allow_nan=False)+"\n")


def verify_case_records(case: dict,bound, *,verify: bool=True) -> list[dict]:
    controls=[]
    for declared in case["control_records"]:
        actual=bound(record_path(declared),verify=verify)
        if record_fingerprint(actual)!=record_fingerprint(declared):
            raise ValueError("saved pulse controls differ from published identity")
        controls.append(actual)
    if Path(case["iob_path"]).resolve() not in {record_path(r) for r in controls}:
        raise ValueError("completed pulse batch lacks its bound saved IOB")
    declared=case["iob_reopen_record"]
    reopened=bound(record_path(declared),verify=verify)
    if record_fingerprint(reopened)!=record_fingerprint(declared):
        raise ValueError("saved pulse independent reopen fact identity differs")
    with record_path(reopened).open(encoding="utf-8-sig") as stream:
        facts=[line for line in stream if line.startswith("PAIRED_ACCELERATOR_PULSE_IOB_VERIFY=PASS")]
    if len(facts)!=1:
        raise ValueError("one published independent IOB reopen fact required")
    return [*controls,reopened]


ROW_PREFIX="PAIRED_ACCELERATOR_PULSE_ROW="


def _group_replay_particle_events(
    rows: Iterable[Mapping[str, Any]], particle_ids: Iterable[int], *,
    key: Callable[[Mapping[str, Any]], int] | None = None,
) -> dict[int, list[Mapping[str, Any]]]:
    """Group once in supplied cohort order; unknown IDs cannot be discarded.

    The key only adapts an existing row's ID representation. Cohort/event
    validation stays with the native collector.
    """
    grouped: dict[int, list[Mapping[str, Any]]] = {pid: [] for pid in particle_ids}
    for row in rows:
        grouped[row['particle_id'] if key is None else key(row)].append(row)
    return grouped


def _iter_replay_event_fields(
    left: Mapping[int, Sequence[Mapping[str, Any]]],
    right: Mapping[int, Sequence[Mapping[str, Any]]], *,
    particle_ids: Iterable[int], fields: Sequence[str],
) -> Iterator[tuple[int, int, str, Any, Any]]:
    """Yield cohort/event/field pairs; (-1, event_count) precedes unequal lists.

    Only overlapping events have field pairs. The caller retains the count
    mismatch and decides equality for every scalar pair.
    """
    for pid in particle_ids:
        before, after = left[pid], right[pid]
        if len(before) != len(after):
            yield pid, -1, 'event_count', len(before), len(after)
        for index, (a, b) in enumerate(zip(before, after)):
            for field in fields:
                yield pid, index, field, a[field], b[field]


def _saved_default_replay_differences(baseline, replay, ids):
    """Compare only original SIMION replay events, not cross-solver physics."""
    left=_group_replay_particle_events(baseline,ids,key=lambda row:int(row["particle_id"]))
    right=_group_replay_particle_events(replay,ids,key=lambda row:int(row["particle_id"]))
    differences=[]
    fields=[key for key in _observation_table.COLUMNS if key!="native_particle_index"]
    for pid,index,key,a,b in _iter_replay_event_fields(left,right,particle_ids=ids,fields=fields):
        if index==-1:
            differences.append(dict(particle_id=pid,field="event_count"))
            continue
        if a==b or (isinstance(a, float) and isinstance(b, float) and math.isnan(a) and math.isnan(b)):
            continue
        try:
            close=binary64_serialization_close(float(a),float(b))
        except (TypeError, ValueError):
            close=False
        if not close:
            differences.append(dict(particle_id=pid,event_index=index,field=key,before=a,after=b))
    return differences


def collect_simion_batches(plan_path: Path,workbench_receipt_path: Path,run: Path, *,phase: str="baseline") -> dict:
    """Collect actual native rows once; preserve unknown stops and original IDs.

    Only declared observation-window stopping is classified. This is neither
    collision-entity inference nor a COMSOL/SIMION equivalence verdict.
    """
    if phase not in ("baseline","default_replay"):
        raise ValueError("unsupported pulse collection phase")
    plan=_read(plan_path);workbench=_read(workbench_receipt_path);run=run.resolve()
    from msplatform.io.paired_pulse_source_table import read_source_table
    rows = read_source_table(plan["source_table"], frame_id=plan["frame_id"],
        clock_epoch_id=plan["clock_epoch_id"], source_time_us=plan["source_time_us"],
        expected_particle_ids=plan["selected_particle_ids"], base_dir=plan_path.parent)
    source = {r["particle_id"]: r for r in rows}
    all_rows=[];logs=[];seen=set();unknown=[]
    for case in workbench["batches"]:
        ids=case["expected_particle_ids"]
        if seen.intersection(ids):
            raise ValueError("pulse batch populations overlap")
        seen.update(ids)
        log=Path(case["stdout"] if phase=="baseline" else case["default_replay_stdout"])
        with log.open(encoding="utf-8-sig") as stream:
            lines=list(stream)
        native=require_one_fly_completion(lines)
        marker=f"PAIRED_ACCELERATOR_PULSE_CALLBACKS_COMPLETE particles={len(ids)}"
        if native.splats!=len(ids) or sum(line.strip()==marker for line in lines)!=1:
            raise ValueError("pulse native completion does not cover the explicit batch")
        rows=[next(csv.reader([line[len(ROW_PREFIX):].rstrip("\r\n")])) for line in lines if line.startswith(ROW_PREFIX)]
        if any(len(row)!=len(_observation_table.COLUMNS) for row in rows):
            raise ValueError("pulse native row columns differ")
        records=[dict(zip(_observation_table.COLUMNS,row,strict=True)) for row in rows]
        grouped={pid:[] for pid in ids}
        for row in records:
            pid=int(row["particle_id"]);index=int(row["native_particle_index"])
            if not 1<=index<=len(ids) or ids[index-1]!=pid or pid not in grouped:
                raise ValueError("pulse native row changed source identity")
            if row["event"] not in ("source_state","observation","terminal"):
                raise ValueError("unsupported native pulse event")
            grouped[pid].append(row)
        for pid,events in grouped.items():
            if (not events or events[0]["event"]!="source_state" or events[-1]["event"]!="terminal"
                    or sum(r["event"]=="source_state" for r in events)!=1 or sum(r["event"]=="terminal" for r in events)!=1):
                raise ValueError("pulse source/terminal census is incomplete")
            start,terminal=events[0],events[-1]
            expected={"instrument_time_us":plan["source_time_us"],"original_birth_time_us":plan["original_birth_times_us"][str(pid)],
                      **{a+"_mm":float(source[pid][a+"_mm"]) for a in "xyz"},
                      **{"v"+a+"_m_per_s":float(source[pid]["v"+a+"_m_per_s"]) for a in "xyz"}}
            if any(not binary64_serialization_close(float(start[key]),value) for key,value in expected.items()):
                raise ValueError("native pulse initial6D/time/birth differs from the frozen source")
            if terminal["terminal_reason"] not in ("unknown","observation_window_complete"):
                raise ValueError("pulse terminal invented a physical stop classification")
            if terminal["terminal_reason"]=="unknown":
                unknown.append(pid)
            observations=[row for row in events if row["event"]=="observation"]
            requested=[float(row["requested_time_us"]) for row in observations]
            if (len(set(requested))!=len(requested) or not set(requested)<=set(plan["observation_times_us"])
                    or any(not binary64_serialization_close(float(row["instrument_time_us"]),float(row["requested_time_us"])) for row in observations)
                    or terminal["terminal_reason"]=="observation_window_complete" and requested!=plan["observation_times_us"]):
                raise ValueError("native pulse observations missed or duplicated declared absolute times")
        logs.append(file_record(log));all_rows.extend(records)
    if seen!=set(plan["selected_particle_ids"]):
        raise ValueError("native pulse batches do not cover the frozen selected population")
    output=run/f"results/simion_pulse_{phase}.parquet"
    output.parent.mkdir(parents=True,exist_ok=True)
    samples=_observation_table.write_observations(output,all_rows)
    result=dict(schema_version=2,role="paired_accelerator_pulse_simion_collection",phase=phase,native_complete=True,
        particle_count=len(seen),particle_ids=plan["selected_particle_ids"],physical_identity=pulse_source_identity(plan),
        simion_numerics=simion_numerical_identity(plan),
        simion_field_identity=simion_field_identity(plan),
        unknown_stop_particle_ids=sorted(unknown),logs=logs,samples=samples,
        claim="native pulse callback/census only; no numerical-equivalence or collision-entity qualification")
    if phase=="baseline":
        _json_once(run/"results/simion_pulse_baseline.json",result)
        return result
    original=_read(run/"results/simion_pulse_baseline.json")
    if (original["physical_identity"]!=result["physical_identity"] or original["simion_field_identity"]!=result["simion_field_identity"]
            or original["simion_numerics"]!=result["simion_numerics"]):
        raise ValueError("saved-default replay source or SIMION field differs from baseline")
    if original.get("schema_version") != 2:
        raise ValueError("historical pulse CSV cannot seed a new replay")
    baseline=_observation_table.read_observations(original["samples"])
    all_rows=_observation_table.read_observations(result["samples"])
    ids=plan["selected_particle_ids"]
    differences=_saved_default_replay_differences(baseline,all_rows,ids)
    comparison=dict(schema_version=2,role="paired_accelerator_pulse_saved_default_comparison",passed=not differences,
        physical_identity=pulse_source_identity(plan),simion_numerics=result["simion_numerics"],simion_field_identity=result["simion_field_identity"],replay_samples=result["samples"],logs=logs,differences=differences,
        numerical_allowance="existing32ULP binary64 serialization only",claim="deterministic saved-default parity only; no field equivalence")
    _json_once(run/"results/simion_pulse_replay_comparison.json",comparison)
    if differences:
        raise ValueError("saved-default pulse replay differs; comparison evidence retained")
    return comparison
