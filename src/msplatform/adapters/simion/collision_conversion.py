"""Decode and bind exact native full-node raw-PA conversion audit evidence."""
from __future__ import annotations
import copy
import json
from pathlib import Path
from typing import Any, Mapping
from msplatform.io.manifest_records import verify_record

def collision_conversion_result(plan: Mapping[str, Any], task: Mapping[str, Any], *,
                                output_record: Mapping[str, Any], surface_record: Mapping[str, Any] | None,
                                build_log_record: Mapping[str, Any], verify_log_record: Mapping[str, Any],
                                converter_record: Mapping[str, Any]) -> dict[str, Any]:
    """Bind an owner's verified full-node audit logs to exact inputs and outputs.

    The caller must have run the exact task with the existing RunSession and
    checked its process and host-release receipts. Marker text alone does not
    establish that a process ran; this helper validates and binds its evidence.
    """
    if task not in plan['tasks']:
        raise ValueError('conversion task is not in this geometry plan')
    verify_record('geometry source manifest',dict(plan['geometry_reference']['manifest']))
    verify_record('compiled geometry',dict(plan['compiled_geometry_record']))
    verify_record('collision converter',dict(converter_record))
    for label, record in task['source_records'].items():
        verify_record('conversion source '+label, dict(record))
    for label, record in [('output', output_record), *([('surface', surface_record)] if surface_record is not None else []),
                          ('build log', build_log_record), ('verify log', verify_log_record)]:
        verify_record('conversion '+label, dict(record))
    target=Path(task['output_path']).resolve()
    if (Path(output_record['path']).resolve()!=target
            or (surface_record is not None and Path(surface_record['path']).resolve()!=target.with_suffix('.pa-surf'))):
        raise ValueError('converted output belongs to a different planned task')
    state_record=task['source_records'].get('surface_state')
    state=json.loads(Path(state_record['path']).read_text(encoding='utf8')) if state_record else None
    empty=state is not None and state.get('mode')=='empty'
    if empty != (surface_record is None): raise ValueError('converted surface representation differs from source state')
    if empty and (state.get('offset_nodes')!=0 or state.get('scanned_nodes')!=state['grid'][0]*state['grid'][1]*state['grid'][2]):
        raise ValueError('empty source surface proof differs')
    import re
    pattern=r'RAW_COLLISION_(BUILD|VERIFY)=PASS nodes=(\d+) metal_nodes=(\d+) surface_nodes=(\d+) FIELD_STATUS=not_solved REFINE=False FLY=False'
    counts=[]
    for mode,record in [('BUILD',build_log_record),('VERIFY',verify_log_record)]:
        lines=Path(record['path']).read_text(encoding='utf8').splitlines()
        matches=[re.fullmatch(pattern,line) for line in lines if line.startswith('RAW_COLLISION_')]
        if len(matches)!=1 or matches[0] is None or matches[0].group(1)!=mode:
            raise ValueError('exact native collision conversion marker required')
        values=tuple(int(x) for x in matches[0].groups()[1:])
        if values[0]<=0 or values[1]<=0 or values[1]>values[0] or values[2]>values[0] or (values[2]!=0 if empty else values[2]<=0):
            raise ValueError('invalid native collision node counts')
        counts.append(values)
    if empty and counts[0][0]!=state['scanned_nodes']: raise ValueError('conversion node count differs from source proof')
    if counts[0]!=counts[1]:
        raise ValueError('build and cold verification node counts differ')
    return dict(role=task['role'],geometry_reference=copy.deepcopy(plan['geometry_reference']),
        compiled_geometry_record=copy.deepcopy(plan['compiled_geometry_record']),
        source_records=copy.deepcopy(task['source_records']),output_record=dict(output_record),
        surface_record=dict(surface_record) if surface_record is not None else None,build_log_record=dict(build_log_record),
        verify_log_record=dict(verify_log_record),converter_record=dict(converter_record),nodes=counts[0][0],metal_nodes=counts[0][1],
        surface_nodes=counts[0][2],native_process_receipts='owner_required')
