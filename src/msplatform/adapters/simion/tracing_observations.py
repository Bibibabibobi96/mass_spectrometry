"""Decode exact SIMION plane/cut callback evidence without relocating states."""
from __future__ import annotations
from pathlib import Path
import math
import re
from msplatform.contracts.particle_state import binary64_serialization_close


def read_plane_observations(log_paths, ordered_particle_ids, batch_counts, definitions, *, consumed_plane_events=(), projected=False, plane_authority=None, native_frame_id=None, allow_focus_boundary=False):
    """Read the explicit V1 observation wire without dropping recrossings.

    The caller verifies/freeze-binds the definitions and native producer logs.
    A declared record cap is a retained incomplete fact, never a loss or PASS.
    """
    allowed = {row["observation_id"] for row in definitions}
    definitions_by_id = {row['observation_id']: row for row in definitions}
    if len(allowed) != len(definitions) or not allowed:
        raise ValueError("plane observation definitions must be unique and nonempty")
    if len(log_paths) != len(batch_counts) or sum(batch_counts) != len(ordered_particle_ids):
        raise ValueError("plane observation batch/source binding differs")
    rows, incomplete, unlocalized, seen, occurrence = [], [], [], set(), {}
    for event in consumed_plane_events:
        key = (event["particle_id"], event["observation_id"], event["direction"])
        if event["particle_id"] not in ordered_particle_ids or event["observation_id"] not in allowed or key in occurrence:
            raise ValueError("plane source consumed event differs from actual source/definition")
        occurrence[key] = event["occurrence"]
    numeric = {"instrument_time_us", "x_mm", "y_mm", "z_mm", "vx_mm_per_us", "vy_mm_per_us", "vz_mm_per_us",
               "step_start_instrument_time_us", "step_end_instrument_time_us", "signed_distance_before_mm", "signed_distance_after_mm"}
    numeric |= {f"step_{end}_{axis}_mm" for end in ("start", "end") for axis in "xyz"}
    numeric |= {f"step_{end}_v{axis}_mm_per_us" for end in ("start", "end") for axis in "xyz"}
    keys = numeric | {"observation_id", "ion", "particle_id", "direction", "occurrence", "method"}
    offset = 0
    for path, count in zip(log_paths, batch_counts, strict=True):
        with Path(path).open(encoding="utf-8-sig") as stream:
            for line_number, line in enumerate(stream, 1):
                if not projected and "PLANE_OBSERVATION_INCOMPLETE_V1:" in line:
                    fields = dict(re.findall(r"(\w+)=([^\s]+)", line.split("PLANE_OBSERVATION_INCOMPLETE_V1:", 1)[1]))
                    if set(fields) != {"observation_id", "reason"} or fields["observation_id"] not in allowed or fields["reason"] != "declared_record_cap":
                        raise ValueError("invalid plane observation incomplete fact")
                    incomplete.append(dict(fields, raw_line_number=line_number, log=str(path)))
                elif not projected and "PLANE_BOUNDARY_RETURN_V1:" in line:
                    pairs = re.findall(r"(\w+)=([^\s]+)", line.split("PLANE_BOUNDARY_RETURN_V1:", 1)[1])
                    fields = dict(pairs)
                    endpoint_keys = {f"step_{end}_{axis}_mm" for end in ("start","end") for axis in "xyz"}
                    endpoint_keys |= {f"step_{end}_v{axis}_mm_per_us" for end in ("start","end") for axis in "xyz"}
                    numbers = endpoint_keys | {"interval_start_us", "interval_end_us"}
                    expected = numbers | {"observation_id", "ion", "particle_id", "consumed_direction", "consumed_occurrence", "method"}
                    if len(fields) != len(pairs) or set(fields) != expected:
                        raise ValueError("malformed unlocalized boundary return")
                    native_id,pid = int(fields["ion"]),int(fields["particle_id"])
                    consumed = [event for event in consumed_plane_events if event["particle_id"] == pid and event["observation_id"] == fields["observation_id"]]
                    if (not 1 <= native_id <= count or pid != ordered_particle_ids[offset+native_id-1] or len(consumed) != 1
                            or fields["method"] != "unlocalized_consumed_boundary_return"
                            or fields["consumed_direction"] != consumed[0]["direction"]
                            or int(fields["consumed_occurrence"]) != consumed[0]["occurrence"]):
                        raise ValueError("unlocalized boundary return lacks its source event binding")
                    row = {key:float(fields[key]) for key in numbers}
                    if (not all(math.isfinite(value) for value in row.values()) or row["interval_end_us"] <= row["interval_start_us"]
                            or row["interval_start_us"] != consumed[0]["instrument_time_us"]
                            or [row[f"step_start_{a}_mm"] for a in "xyz"] != consumed[0]["position_mm"]):
                        raise ValueError("unlocalized boundary return initial state/bracket differs")
                    row.update(particle_id=pid,observation_id=fields["observation_id"],consumed_direction=fields["consumed_direction"],
                               consumed_occurrence=int(fields["consumed_occurrence"]),method=fields["method"],
                               raw_line_number=line_number,log=str(path))
                    unlocalized.append(row)
                elif ("PLANE_CUT_PROJECTION_V1:" if projected else "PLANE_OBSERVATION_V1:") in line:
                    prefix="PLANE_CUT_PROJECTION_V1:" if projected else "PLANE_OBSERVATION_V1:"
                    pairs = re.findall(r"(\w+)=([^\s]+)", line.split(prefix, 1)[1])
                    fields = dict(pairs)
                    if len(fields) != len(pairs) or set(fields) != keys:
                        raise ValueError("malformed plane observation V1 fields")
                    native_id, pid, number = int(fields["ion"]), int(fields["particle_id"]), int(fields["occurrence"])
                    if (not 1 <= native_id <= count or pid != ordered_particle_ids[offset+native_id-1]
                            or fields["observation_id"] not in allowed or fields["direction"] not in {"outward", "inward"}
                            or fields["method"] != ("callback_step_linear_projection" if projected else "accepted_step_linear_interpolation")):
                        raise ValueError("plane observation identity/direction/method differs")
                    row = {key: float(fields[key]) for key in numeric}
                    if not all(math.isfinite(value) for value in row.values()):
                        raise ValueError("nonfinite plane observation")
                    spec = definitions_by_id[fields['observation_id']]
                    version = spec.get('schema_version')
                    if version == 3 and spec.get('particle_id') != pid:
                        raise ValueError('passive plane observation did not come from its declared particle')
                    if not projected and version in (2, 3):
                        label = 'detector' if version == 2 else 'passive plane'
                        keys_required = {'frame_id', 'center_mm', 'normal'}
                        if version == 2:
                            keys_required.add('radius_mm')
                        authority = (plane_authority or {}).get(fields['observation_id'])
                        if (not isinstance(authority, dict) or set(authority) != keys_required
                                or authority['frame_id'] != native_frame_id):
                            raise ValueError(f'{label} observation lacks its frozen native surface authority')
                        center, normal = authority['center_mm'], authority['normal']
                        radius = authority.get('radius_mm')
                        if (not isinstance(center, list) or not isinstance(normal, list) or len(center) != 3 or len(normal) != 3
                                or any(type(x) not in (int, float) or not math.isfinite(x) for x in [*center, *normal])
                                or (version == 2 and (type(radius) not in (int,float) or not math.isfinite(radius) or radius <= 0))
                                or not binary64_serialization_close(sum(n*n for n in normal), 1.)):
                            raise ValueError(f'invalid {label} surface authority')
                        for boundary, measured in (('start', row['signed_distance_before_mm']),
                                                   ('end', row['signed_distance_after_mm'])):
                            distance = sum((row[f'step_{boundary}_{axis}_mm'] - c)*n
                                           for axis, c, n in zip('xyz', center, normal, strict=True))
                            if not binary64_serialization_close(distance, measured):
                                raise ValueError(f'{label} step bracket differs from frozen surface')
                        a, b = row['signed_distance_before_mm'], row['signed_distance_after_mm']
                        if a == b:
                            raise ValueError(f'{label} step bracket does not cross the surface')
                        fraction = -a / (b - a)
                        expected_time = (row['step_start_instrument_time_us'] + fraction *
                                         (row['step_end_instrument_time_us'] - row['step_start_instrument_time_us']))
                        if not binary64_serialization_close(row['instrument_time_us'], expected_time):
                            raise ValueError(f'{label} observation time differs from accepted-step interpolation')
                        for axis in 'xyz':
                            for prefix, suffix in (('', '_mm'), ('v', '_mm_per_us')):
                                name = prefix + axis + suffix
                                start, end = row['step_start_' + name], row['step_end_' + name]
                                if not binary64_serialization_close(row[name], start + fraction*(end-start)):
                                    raise ValueError(f'{label} 6D observation differs from accepted-step interpolation')
                        offset_vector = [row[axis + '_mm'] - c for axis, c in zip('xyz', center, strict=True)]
                        axial = sum(x*n for x, n in zip(offset_vector, normal, strict=True))
                        if not binary64_serialization_close(axial, 0.):
                            raise ValueError(f'{label} observation does not lie on the frozen surface')
                        if radius is not None:
                            radial2 = sum(x*x for x in offset_vector) - axial*axial
                            if radial2 > radius*radius and not binary64_serialization_close(radial2, radius*radius):
                                raise ValueError('detector observation lies outside the frozen active disk')
                    a, b = row["signed_distance_before_mm"], row["signed_distance_after_mm"]
                    if (not row["step_start_instrument_time_us"] <= row["instrument_time_us"] <= row["step_end_instrument_time_us"]
                            or row["step_start_instrument_time_us"] >= row["step_end_instrument_time_us"]
                            or not (((a < 0 <= b) or (allow_focus_boundary and a == 0 < b)) if fields["direction"] == "outward" else (a > 0 >= b))):
                        raise ValueError("plane observation lacks a valid directed accepted-step bracket")
                    if projected:
                        authority=(plane_authority or {}).get(fields['observation_id'])
                        if (not isinstance(authority,dict) or set(authority)!={'frame_id','center_mm','normal'}
                                or authority['frame_id'] != native_frame_id
                                or not all(isinstance(authority[key],list) and len(authority[key])==3 and
                                           all(type(v) in (int,float) and math.isfinite(v) for v in authority[key])
                                           for key in ('center_mm','normal'))):
                            raise ValueError('projected cut lacks native plane frame authority')
                        for boundary, measured in (('start',a),('end',b)):
                            distance=sum((row[f'step_{boundary}_{axis}_mm']-c)*n
                                for axis,c,n in zip('xyz',authority['center_mm'],authority['normal'],strict=True))
                            if not binary64_serialization_close(distance,measured):
                                raise ValueError('projected cut bracket differs from native plane frame')
                        fraction=-a/(b-a)
                        expected_time=row['step_start_instrument_time_us']+fraction*(row['step_end_instrument_time_us']-row['step_start_instrument_time_us'])
                        if not binary64_serialization_close(row['instrument_time_us'],expected_time):
                            raise ValueError('projected cut time differs from bracket interpolation')
                        for axis in 'xyz':
                            for prefix in ('', 'v'):
                                suffix='_mm' if not prefix else '_mm_per_us'
                                name=prefix+axis+suffix
                                start=row['step_start_'+name]; end=row['step_end_'+name]
                                if not binary64_serialization_close(row[name],start+fraction*(end-start)):
                                    raise ValueError('projected cut state differs from bracket interpolation')
                    sequence = (pid, fields["observation_id"], fields["direction"])
                    key = (*sequence, number)
                    if key in seen or number != occurrence.get(sequence, 0)+1:
                        raise ValueError("plane occurrence duplicate or gap")
                    seen.add(key); occurrence[sequence] = number
                    row.update(particle_id=pid, observation_id=fields["observation_id"], direction=fields["direction"],
                               occurrence=number, method=fields["method"], raw_line_number=line_number, log=str(path))
                    rows.append(row)
        offset += count
    return dict(schema_version=1, role="single_reflection_plane_observations", status="incomplete" if incomplete or unlocalized else "complete",
                localization_method="accepted_step_linear_interpolation", qualification="event_error_not_yet_native_qualified",
                definitions=definitions, rows=rows, incomplete=incomplete, unlocalized_boundary_returns=unlocalized, consumed_plane_events=list(consumed_plane_events))


def _read_accepted_cut_endpoints(path):
    """Read genuine pre-stop other_actions records; never synthesize them."""
    result = {}
    with path.open(encoding="utf-8", errors="strict") as stream:
        for line in stream:
            if "HANDOFF_ACCEPTED_ENDPOINT_V1:" not in line:
                continue
            pairs = re.findall(r"(\w+)=([^\s]+)", line.split("HANDOFF_ACCEPTED_ENDPOINT_V1:", 1)[1])
            fields = dict(pairs)
            if len(fields) != len(pairs) or "particle_id" not in fields:
                raise ValueError("accepted cut endpoint fields differ")
            pid = int(fields["particle_id"])
            if str(pid) != fields["particle_id"] or pid in result:
                raise ValueError("accepted cut endpoint duplicate or inexact ID")
            result[pid] = fields
    return result


def _validate_accepted_cut_endpoint(accepted, stop, event, terminal):
    """V2 explicitly validates END evidence and native START, without tolerance."""
    if accepted is None or set(accepted) != set(stop) | {"raw_ion_splat", "time_step_us"}:
        raise ValueError("cut stop lacks its exact accepted endpoint record")
    if accepted["raw_ion_splat"] != "0" or not math.isfinite(float(accepted["time_step_us"])) or float(accepted["time_step_us"]) <= 0:
        raise ValueError("accepted cut endpoint requires unsplatted callback and positive actual timestep")
    for key in ("observation_id", "ion", "particle_id", "direction", "occurrence", "instance", "event_instrument_time_us"):
        if accepted[key] != stop[key]:
            raise ValueError("accepted cut endpoint identity differs")
    if accepted["method"] != "other_actions_accepted_step_end":
        raise ValueError("accepted cut endpoint method differs")
    numbers = {key: float(accepted[key]) for key in
               ("endpoint_instrument_time_us", "x_mm", "y_mm", "z_mm", "vx_mm_per_us", "vy_mm_per_us", "vz_mm_per_us")}
    if not all(math.isfinite(value) for value in numbers.values()):
        raise ValueError("nonfinite accepted cut endpoint")
    if numbers["endpoint_instrument_time_us"] != event["step_end_instrument_time_us"]:
        raise ValueError("accepted cut endpoint time differs from bracket END")
    for name in ("x_mm", "y_mm", "z_mm", "vx_mm_per_us", "vy_mm_per_us", "vz_mm_per_us"):
        if numbers[name] != event["step_end_"+name]:
            raise ValueError("accepted cut endpoint 6D differs from bracket END")
    if int(accepted["instance"]) != terminal["instance"]:
        raise ValueError("accepted cut endpoint native instance differs")


def read_cut_stop_events(log_paths, ordered_ids, batch_counts, policy, observations, native_terminals, projected_observations=None):
    """Bind declared nonloss endpoint stops to raw terminals and plane estimates.

    This does not relocate either state. Ordinary physical terminal facts may
    not coexist with this classification; the caller checks that partition.
    """
    keys = {"observation_id", "ion", "particle_id", "direction", "occurrence", "event_instrument_time_us",
            "endpoint_instrument_time_us", "instance", "x_mm", "y_mm", "z_mm", "vx_mm_per_us", "vy_mm_per_us", "vz_mm_per_us", "method"}
    result, offset = {}, 0
    projected_rows = [] if projected_observations is None else projected_observations["rows"]
    for path, count in zip(log_paths, batch_counts, strict=True):
        accepted = _read_accepted_cut_endpoints(path)
        used = set()
        with path.open(encoding="utf-8", errors="strict") as stream:
            for number, line in enumerate(stream, 1):
                version = 2 if "HANDOFF_CUT_STOP_V2:" in line else 1
                prefix = f"HANDOFF_CUT_STOP_V{version}:"
                if prefix not in line:
                    continue
                if policy is None or observations is None:
                    raise ValueError("undeclared handoff cut stop")
                pairs = re.findall(r"(\w+)=([^\s]+)", line.split(prefix, 1)[1])
                fields = dict(pairs)
                if len(fields) != len(pairs) or set(fields) != keys:
                    raise ValueError("cut stop wire fields differ")
                ion, pid = int(fields["ion"]), int(fields["particle_id"])
                instance = int(fields["instance"])
                if instance < 0 or str(instance) != fields["instance"]:
                    raise ValueError("cut stop instance must be an exact native integer")
                if not 1 <= ion <= count or ordered_ids[offset+ion-1] != pid or pid in result:
                    raise ValueError("cut stop duplicate or native/source identity differs")
                if (fields["observation_id"] != policy["observation_id"] or fields["direction"] != "outward"
                        or fields["occurrence"] != "1" or fields["method"] != ("accepted_step_dual_boundary_stop" if version == 2 else "accepted_step_endpoint_stop")):
                    raise ValueError("cut stop policy/event differs")
                numbers = {key: float(fields[key]) for key in keys-{"observation_id", "direction", "method"}}
                if not all(math.isfinite(v) for v in numbers.values()):
                    raise ValueError("nonfinite cut stop")
                projected = [row for row in projected_rows if row["particle_id"] == pid and row["observation_id"] == policy["observation_id"] and row["direction"] == "outward" and row["occurrence"] == 1]
                events = [row for row in (projected if projected else observations["rows"]) if row["particle_id"] == pid and
                          row["observation_id"] == policy["observation_id"] and row["direction"] == "outward" and row["occurrence"] == 1]
                if len(events) != 1:
                    raise ValueError("cut stop lacks its unique original plane event")
                event, terminal = events[0], native_terminals[pid]
                endpoint = numbers["endpoint_instrument_time_us"]
                boundary = "start" if version == 2 else "end"
                if version == 2:
                    _validate_accepted_cut_endpoint(accepted.get(pid), fields, event, terminal)
                    used.add(pid)
                if (numbers["event_instrument_time_us"] != event["instrument_time_us"]
                        or endpoint != event["step_"+boundary+"_instrument_time_us"]
                        or endpoint != terminal["instrument_time_us"] or numbers["instance"] != terminal["instance"]):
                    raise ValueError("cut stop event/bracket/raw endpoint identity differs")
                for axis in "xyz":
                    for name, bracket in ((axis+"_mm", "step_"+boundary+"_"+axis+"_mm"),
                                          ("v"+axis+"_mm_per_us", "step_"+boundary+"_v"+axis+"_mm_per_us")):
                        native_key = axis+"_mm" if name == axis+"_mm" else "v"+axis+"_mm_per_us"
                        if numbers[name] != event[bracket] or numbers[name] != terminal[native_key]:
                            raise ValueError("cut stop actual endpoint differs from raw 6D/bracket")
                result[pid] = dict(particle_id=pid, category="handoff_cut_stop", terminal_event="handoff_cut_stop",
                    instance_id=int(numbers["instance"]), terminal_instrument_time_us=endpoint,
                    observation_id=policy["observation_id"], direction="outward", occurrence=1,
                    event_instrument_time_us=numbers["event_instrument_time_us"],
                    method=fields["method"], native_termination_boundary=boundary,
                    accepted_endpoint=(accepted[pid] if version == 2 else None), projection_event=event, projected_cut=bool(projected),
                    log=str(path), raw_line_number=number,
                    **{k:numbers[k] for k in ("x_mm","y_mm","z_mm","vx_mm_per_us","vy_mm_per_us","vz_mm_per_us")})
        if set(accepted) != used:
            raise ValueError("accepted cut endpoint lacks its unique V2 stop")
        offset += count
    if {row["particle_id"] for row in projected_rows} != {pid for pid, stop in result.items() if stop["projected_cut"]}:
        raise ValueError("projected cut bracket lacks its unique stop")
    return result
