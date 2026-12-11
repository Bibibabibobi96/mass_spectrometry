"""Collect shared independent RF/OA native states without TOF reflectron taxonomy."""
from __future__ import annotations
import json
import math
from pathlib import Path
from msplatform.contracts.particle_state import binary64_serialization_close
from msplatform.adapters.simion.native_completion import require_one_fly_completion



def _assembly_observation_contract(metadata):
    """Admit the renderer's frozen native-slot and ideal-sheet declarations."""
    native = metadata.get('native_instance_observations')
    sheets = metadata.get('ideal_surface_observations')
    if (not isinstance(native, dict) or set(native) != {'marker', 'semantics', 'none_instance', 'slot_roles'}
            or native['marker'] != 'ASSEMBLY_NATIVE_INSTANCE_TRANSITION_V1'
            or native['semantics'] != 'accepted_interval_actual_native_endpoints'
            or type(native['none_instance']) is not int or native['none_instance'] != 0
            or not isinstance(native['slot_roles'], list) or not native['slot_roles']
            or any(not isinstance(v, str) or not v or v == 'none' for v in native['slot_roles'])
            or len(set(native['slot_roles'])) != len(native['slot_roles'])):
        raise ValueError('Assembly native observation metadata differs')
    if (not isinstance(sheets, dict) or set(sheets) != {'marker', 'semantics', 'definitions'}
            or sheets['marker'] != 'ASSEMBLY_IDEAL_SURFACE_CROSSING_V1'
            or sheets['semantics'] != 'opposite_side_accepted_bracket_with_bounded_aperture'
            or not isinstance(sheets['definitions'], list)):
        raise ValueError('Assembly ideal surface observation metadata differs')
    definitions = {}
    for sheet in sheets['definitions']:
        try:
            key = (sheet['instance_id'], sheet['member_id'])
            axis = sheet['axis']; coordinate = sheet['world_coordinate_mm']
            lower, upper = sheet['minimum_mm'], sheet['maximum_mm']
            inclusion = sheet['inclusion']
            valid = (all(isinstance(v, str) and v for v in key) and key not in definitions
                and type(axis) is int and axis in (0, 1, 2)
                and type(coordinate) in (int, float) and math.isfinite(coordinate)
                and all(isinstance(v, list) and len(v) == 3 and all(type(x) in (int, float) and math.isfinite(x) for x in v) for v in (lower, upper))
                and lower[axis] == upper[axis] == coordinate
                and all(lower[i] < upper[i] for i in range(3) if i != axis))
            if inclusion != {'kind': 'rectangle'}:
                valid = valid and (set(inclusion) == {'kind', 'radius_mm', 'center_mm'}
                    and inclusion['kind'] == 'disk' and type(inclusion['radius_mm']) in (int, float)
                    and math.isfinite(inclusion['radius_mm']) and inclusion['radius_mm'] > 0
                    and isinstance(inclusion['center_mm'], list) and len(inclusion['center_mm']) == 3
                    and all(type(x) in (int, float) and math.isfinite(x) for x in inclusion['center_mm'])
                    and inclusion['center_mm'][axis] == coordinate)
            if not valid: raise ValueError('invalid declaration')
            definitions[key] = sheet
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError('Assembly ideal surface declaration differs') from exc
    return native, sheets, definitions


def _field_selection_witness(raw, pulse, background_slot):
    """Keep a single-particle bracket, preferring a complete in-gate local switch."""
    from msplatform.contracts.pulse import validate_pulse_timing

    validate_pulse_timing(pulse)

    # The field composer applies voltage_waveforms.rectangular_gate on this same instrument clock.
    def workpoint(time_us):
        active = pulse['mode'] == 'held_on' or (pulse['mode'] == 'timed'
            and pulse['time_us'] <= time_us < pulse['time_us'] + pulse['width_us'])
        return 'on' if active else 'off'

    first, preferred, previous = [], [], {}
    for kind, row, *_ in raw:
        if kind != 'transition':
            continue
        pid = row['particle_id']
        prior = previous.pop(pid, None)
        if not row['old_instance'] or not row['new_instance']:
            continue
        start, end = row['start_time_us'], row['instrument_time_us']
        transition = dict(row, old_workpoint=workpoint(start), new_workpoint=workpoint(end))
        if not first:
            first = [transition]
        phase = 'off' if pulse['mode'] == 'held_off' else 'on'
        if transition['old_workpoint'] != phase or transition['new_workpoint'] != phase:
            continue
        if not preferred:
            preferred = [transition]
        if (prior and prior['old_instance'] != row['new_instance']
                and prior['new_instance'] == row['old_instance'] == background_slot
                and prior['instrument_time_us'] <= start):
            return [prior, transition]
        if row['new_instance'] == 1:
            previous[pid] = transition
    return preferred or first


def _collect_assembly_observations(raw, metadata, births, terminals):
    """Authenticate native wire, retaining references and count/order summaries only."""
    native, _, definitions = _assembly_observation_contract(metadata)
    roles = ['none', *native['slot_roles']]
    counts = {}; order = []; last = {}; occurrences = {}
    common = {'particle_id', 'ion', 'instrument_time_us', 'old_instance', 'new_instance', 'start_time_us'}
    for kind, row, ids, path, number in raw:
        extra = ({'old_role', 'new_role', 'start_position_mm', 'position_mm'} if kind == 'transition'
                 else {'instance_id', 'member_id', 'direction', 'occurrence', 'position_mm', 'end_time_us'})
        if not isinstance(row, dict) or set(row) != common | extra:
            raise ValueError('Assembly observation wire fields differ')
        if (type(row['ion']) is not int or not 1 <= row['ion'] <= len(ids)
                or type(row['particle_id']) is not int or row['particle_id'] != ids[row['ion']-1]):
            raise ValueError('Assembly observation particle identity differs')
        pid = row['particle_id']
        for name in ('old_instance', 'new_instance'):
            if type(row[name]) is not int or not 0 <= row[name] < len(roles):
                raise ValueError('Assembly observation native slot differs')
        numeric = ['instrument_time_us', 'start_time_us'] + (['end_time_us'] if kind == 'surface' else [])
        if any(type(row[k]) not in (int, float) or not math.isfinite(row[k]) for k in numeric):
            raise ValueError('Assembly observation time must be finite')
        for name in (['position_mm', 'start_position_mm'] if kind == 'transition' else ['position_mm']):
            if (not isinstance(row[name], list) or len(row[name]) != 3
                    or any(type(v) not in (int, float) or not math.isfinite(v) for v in row[name])):
                raise ValueError('Assembly observation position must be finite')
        start, time = row['start_time_us'], row['instrument_time_us']
        end = row.get('end_time_us', time)
        if not births[pid]['instrument_time_us'] <= start <= time <= end <= terminals[pid]['instrument_time_us'] or start >= end:
            raise ValueError('Assembly observation bracket exceeds native lifetime')
        ordering_key = (pid, kind)
        if time < last.get(ordering_key, -math.inf) or (kind == 'transition' and time == last.get(ordering_key)):
            raise ValueError('Assembly observation order differs')
        last[ordering_key] = time
        if kind == 'transition':
            if (row['old_instance'] == row['new_instance']
                    or row['old_role'] != roles[row['old_instance']] or row['new_role'] != roles[row['new_instance']]):
                raise ValueError('Assembly observation slot role differs')
            identity = (kind, row['old_role'], row['new_role'])
        else:
            if not start < time < end:
                raise ValueError('Assembly crossing requires a true temporal bracket')
            key = (row['instance_id'], row['member_id'])
            if (any(not isinstance(v, str) or not v for v in key) or key not in definitions
                    or row['direction'] not in ('positive', 'negative')):
                raise ValueError('Assembly observation surface identity/direction differs')
            sheet = definitions[key]; point = row['position_mm']; axis = sheet['axis']
            if (not binary64_serialization_close(point[axis], sheet['world_coordinate_mm'])
                    or any(not sheet['minimum_mm'][i] <= point[i] <= sheet['maximum_mm'][i] for i in range(3) if i != axis)):
                raise ValueError('Assembly observation crossing differs from frozen surface')
            inclusion = sheet['inclusion']
            if inclusion['kind'] == 'disk' and sum((point[i]-inclusion['center_mm'][i])**2 for i in range(3) if i != axis) > inclusion['radius_mm']**2:
                raise ValueError('Assembly observation crossing exceeds frozen aperture')
            occurrence_key = (pid, *key, row['direction'])
            expected = occurrences.get(occurrence_key, 0) + 1
            if type(row['occurrence']) is not int or row['occurrence'] != expected:
                raise ValueError('Assembly observation occurrence differs')
            occurrences[occurrence_key] = expected
            identity = (kind, *key, row['direction'])
        counts[identity] = counts.get(identity, 0) + 1
        order.append(dict(particle_id=pid, kind=kind, identity=list(identity[1:]), log=str(path), raw_line_number=number))
    result = dict(status='authenticated', counts=[dict(kind=k[0], identity=list(k[1:]), count=v) for k,v in counts.items()],
                  order=order, raw_logs=list(dict.fromkeys(str(item[3]) for item in raw)))
    if 'field_selection_pulse' in metadata:
        result['field_selection_witness'] = _field_selection_witness(
            raw, metadata['field_selection_pulse'], roles.index('background'))
    return result


def _assembly_plane_read_options(metadata, source_provenance):
    base = {'frame_id', 'center_mm', 'normal'}
    keys = {row['observation_id']: base | ({'radius_mm'} if row['schema_version'] == 2 else set())
            for row in metadata.get('plane_observations') or () if row.get('schema_version') in (2, 3)}
    if not keys:
        return {}
    authority = metadata.get('plane_observation_authority')
    frame = source_provenance.get('target_frame_id')
    if (not isinstance(frame, str) or not frame or not isinstance(authority, dict)
            or set(authority) != set(keys) or any(
                not isinstance(face, dict) or set(face) != keys[observation_id] or face['frame_id'] != frame
                for observation_id, face in authority.items())):
        raise ValueError('Assembly plane observation lacks its frozen native surface authority and source frame')
    return dict(plane_authority=authority, native_frame_id=frame)


def _mr_phase_origin(raw, declaration, frame, observation, births, terminals):
    """Authenticate the one physical mirror turn against its accepted P2 flight."""
    if declaration is None:
        if raw:
            raise ValueError('MR mirror turn has no frozen observation declaration')
        return None
    if declaration.get('frame_id') != frame or not frame:
        raise ValueError('MR mirror turn requires the frozen MR local frame')
    if not raw:
        return None
    if len(raw) != 1:
        raise ValueError('MR mirror turn is duplicated')
    row, ids = raw[0]
    keys = {'ion', 'particle_id', 'instrument_time_us', 'position_mm', 'velocity_mm_per_us',
            'bracket_start_us', 'bracket_end_us', 'localization'}
    pid = declaration['particle_id']
    if (set(row) != keys or type(row['ion']) is not int or not 1 <= row['ion'] <= len(ids)
            or type(row['particle_id']) is not int or row['particle_id'] != pid or ids[row['ion'] - 1] != pid):
        raise ValueError('MR mirror turn particle identity differs')
    time, start, end = (row[name] for name in ('instrument_time_us', 'bracket_start_us', 'bracket_end_us'))
    position, velocity = row['position_mm'], row['velocity_mm_per_us']
    if (any(type(value) not in (int, float) or not math.isfinite(value) for value in (time, start, end))
            or any(not isinstance(vector, list) or len(vector) != 3 or any(
                type(value) not in (int, float) or not math.isfinite(value) for value in vector)
                for vector in (position, velocity))):
        raise ValueError('MR mirror turn requires finite coordinates and bracket times')
    region = declaration['mirror_regions']['positive']
    if (position[2] <= 0 or not region['z_min_mm'] <= position[2] <= region['z_max_mm']
            or velocity[1] <= 0 or velocity[2] != 0):
        raise ValueError('MR mirror turn differs from the positive mirror region or direction')
    aperture = declaration['arm_aperture_mm']
    planes = sorted((plane for plane in (observation or {}).get('rows', ())
                     if plane['particle_id'] == pid), key=lambda plane: plane['instrument_time_us'])
    entry_time = -math.inf
    for step in declaration['entry_path']:
        bounds = step.get('y_bounds_mm')
        entry = next((plane for plane in planes
                      if plane['instrument_time_us'] > entry_time
                      and plane['observation_id'] == step['observation_id']
                      and plane['direction'] == step['direction']
                      and (bounds is None or bounds[0] <= plane['y_mm'] <= bounds[1])), None)
        if entry is None:
            raise ValueError('MR mirror turn lacks its preceding accepted entry sequence')
        entry_time = entry['instrument_time_us']
    arm = next((plane for plane in planes
                if plane['instrument_time_us'] > entry_time
                and plane['observation_id'] == declaration['arm_observation_id'] and plane['direction'] == 'outward'
                and plane['vy_mm_per_us'] > 0 and plane['vz_mm_per_us'] > 0
                and all(aperture[axis][0] < plane[axis] < aperture[axis][1] for axis in ('x_mm', 'y_mm'))), None)
    localization = row['localization']
    if (arm is None or (observation or {}).get('status') != 'complete'
            or not births[pid]['instrument_time_us'] <= entry_time < arm['instrument_time_us'] <= start
            or not arm['instrument_time_us'] < time
            or not start <= time < end <= terminals[pid]['instrument_time_us']
            or not ((localization == 'linear_bracket' and start < time)
                    or (localization == 'sampled_zero' and start == time))):
        raise ValueError('MR mirror turn lacks its ordered accepted P2 crossing and native time bracket')
    return dict(particle_id=pid, instrument_time_us=time, localization=localization,
                observation_id=declaration['arm_observation_id'],
                **dict(zip(('x_mm', 'y_mm', 'z_mm', 'vx_mm_per_us', 'vy_mm_per_us', 'vz_mm_per_us'),
                           (*position, *velocity), strict=True)))


def _mr_stripe_phase(raw, declaration, origin, terminals, incomplete):
    if not raw:
        return []
    if not declaration or declaration.get('observe_stripe_phase') is not True or origin is None:
        raise ValueError('MR Stripe phase has no admitted original mirror turn')
    pid = origin['particle_id']
    target = declaration['target_half_oscillation_count']
    previous, half, slow = origin['instrument_time_us'], 0, False
    events = []
    for row, ids in raw:
        if (set(row) != {'kind', 'direction', 'half_cycles', 'ion', 'particle_id', 'instrument_time_us',
                         'position_mm', 'velocity_mm_per_us', 'bracket_start_us', 'bracket_end_us', 'localization'}
                or type(row['ion']) is not int or not 1 <= row['ion'] <= len(ids)
                or type(row['particle_id']) is not int or row['particle_id'] != pid or ids[row['ion'] - 1] != pid
                or type(row['direction']) is not int or type(row['half_cycles']) is not int):
            raise ValueError('MR Stripe phase particle identity or shape differs')
        time, start, end = (row[key] for key in ('instrument_time_us', 'bracket_start_us', 'bracket_end_us'))
        vectors = (row['position_mm'], row['velocity_mm_per_us'])
        if (any(not isinstance(vec, list) or len(vec) != 3 for vec in vectors)
                or any(type(v) not in (int, float) or not math.isfinite(v) for v in (time, start, end, *vectors[0], *vectors[1]))
                or not previous <= time or time <= origin['instrument_time_us']
                or not start <= time <= end <= terminals[pid]['instrument_time_us']
                or row['localization'] not in {'linear_bracket', 'sampled_zero'} or half == target):
            raise ValueError('MR Stripe phase differs from its ordered native bracket')
        kind, direction = row['kind'], row['direction']
        x, y, z = vectors[0]
        vx, vy, vz = vectors[1]
        if kind in {'mr_fast_turn', 'mr_target_k'}:
            half += 1
            side = 'negative' if half % 2 else 'positive'
            region = declaration['mirror_regions'][side]
            if (not region['z_min_mm'] <= z <= region['z_max_mm'] or vz != 0 or direction != 0
                    or half > target or (kind == 'mr_target_k') != (half == target)):
                raise ValueError('MR Stripe fast turn differs from the chosen K or mirror sequence')
        elif kind == 'mr_first_slow_turn':
            if slow or vy != 0 or direction != 0:
                raise ValueError('MR Stripe first slow velocity turn differs')
            slow = True
        elif kind != 'mr_central_plane' or z != 0 or direction not in {-1, 1}:
            raise ValueError('MR Stripe directional central-plane event differs')
        if row['half_cycles'] != half:
            raise ValueError('MR Stripe phase carries an inconsistent fast-turn number')
        previous = time
        events.append(dict(particle_id=pid, event_kind=kind, crossing_direction=direction,
                           instrument_time_us=time, localization=row['localization'],
                           observation_id=declaration['arm_observation_id'], x_mm=x, y_mm=y, z_mm=z,
                           vx_mm_per_us=vx, vy_mm_per_us=vy, vz_mm_per_us=vz))
    return [] if pid in incomplete else events


def read_rf_tracing_facts(log_paths,*,source_rows,source_provenance,flight,batches,cohort_scope='complete'):
    from msplatform.adapters.simion.tracing_observations import read_plane_observations,read_cut_stop_events
    if len(log_paths)!=len(batches) or not batches:raise ValueError('RF log/unit binding differs')
    ordered=list(source_rows);seen=[];births={};terminals={};shared=[];events=[];ends={};contacts={};incomplete={};counts=[];logs=[];deadlines={};dynamics=[];focus_stops={}
    definitions=batches[0]['build_metadata'].get('plane_observations')
    policy=batches[0]['build_metadata'].get('propagation_stop')
    consumed=[]
    assembly = flight.get('tracing_kind') == 'assembly_pulse'
    assembly_raw = []
    mirror_raw, stripe_raw = [], []
    assembly_metadata = batches[0]['build_metadata']
    plane_options = {}
    if assembly:
        _assembly_observation_contract(assembly_metadata)
        plane_options = _assembly_plane_read_options(assembly_metadata, source_provenance)
    fields={'event','reason','particle_id','ion','instrument_time_us','x_mm','y_mm','z_mm',
        'vx_mm_per_us','vy_mm_per_us','vz_mm_per_us','mass_amu','charge_state','instance'}
    mothers={r['particle_id']:r for r in source_provenance['mother_records']}
    ip_mr=flight.get('tracing_kind')=='ip_mr'
    focus = flight.get('tracing_kind') == 'independent_oa' and flight.get('original_birth_si') is True
    strict_birth_and_observations = (ip_mr or focus or flight.get('tracing_kind') in {'neutral_sampled', 'assembly_pulse'}
        or (flight.get('tracing_kind') == 'rf_ip' and flight.get('original_birth_si') is True))
    if strict_birth_and_observations:
        mother_ids=source_provenance.get('mother_particle_ids')
        records=source_provenance.get('mother_records')
        if cohort_scope not in {'complete','partition'}:
            raise ValueError('RF tracing cohort scope must be explicit')
        if (source_provenance.get('state_kind')!='source_birth' or
                not isinstance(mother_ids,list) or source_provenance.get('execution_particle_ids')!=mother_ids or
                not isinstance(records,list) or [row.get('particle_id') for row in records]!=mother_ids or
                len(set(mother_ids))!=len(mother_ids) or len(set(ordered))!=len(ordered) or policy is not None):
            raise ValueError('IP–MR continuous tracing requires its complete original birth cohort')
        if cohort_scope=='complete':
            valid_order=ordered==mother_ids
        else:
            start=mother_ids.index(ordered[0]) if ordered and ordered[0] in mother_ids else -1
            valid_order=start>=0 and mother_ids[start:start+len(ordered)]==ordered
        if not valid_order:
            raise ValueError('IP–MR continuous tracing requires its complete original birth cohort or a verified ordinal partition')
        if any(source_rows[pid]['instrument_time_us']!=mothers[pid]['particle_birth_time_us'] for pid in ordered):
            raise ValueError('IP–MR actual source differs from original particle birth')
    for file,case in zip(log_paths,batches,strict=True):
        low,high=case['source_row_range'];ids=ordered[low-1:high]
        if ids!=case['expected_particle_ids'] or not 1<=low<=high<=len(ordered):raise ValueError('RF unit ordinal/ID map differs')
        metadata=case['build_metadata']
        if metadata.get('plane_observations')!=definitions or metadata.get('propagation_stop')!=policy:
            raise ValueError('RF units disagree on observations/stop')
        if assembly and any(metadata.get(k) != assembly_metadata.get(k) for k in (
                'native_instance_observations', 'ideal_surface_observations', 'plane_observation_authority',
                'mirror_turn', 'field_selection_pulse')):
            raise ValueError('Assembly units disagree on native observation metadata')
        clock=metadata['source_clock'];birth_values=clock['original_birth_times_us'];deadline_values=clock['absolute_deadlines_us']
        if birth_values!=[mothers[pid]['particle_birth_time_us'] for pid in ids] or len(deadline_values)!=len(ids):
            raise ValueError('RF unit lost its original births/deadlines')
        deadlines.update(zip(ids,deadline_values,strict=True));consumed.extend(metadata.get('consumed_plane_events',[]))
        if strict_birth_and_observations and metadata.get('consumed_plane_events'):
            raise ValueError('IP–MR continuous tracing cannot consume a prior plane state')
        seen.extend(ids);path=Path(file).resolve(strict=True);logs.append(path);counts.append(len(ids))
        with path.open(encoding='utf-8-sig') as stream:require_one_fly_completion(stream)
        if ip_mr and 'MR_OBSERVATION_' in path.read_text(encoding='utf-8-sig'):
            raise ValueError('IP–MR MR observations are not supported by this terminal-only consumer')
        controls=[]
        for number,line in enumerate(path.read_text(encoding='utf-8-sig').splitlines(),1):
            if assembly:
                from msplatform.io.strict_json import parse_json_object
                for marker, kind in (('ASSEMBLY_NATIVE_INSTANCE_TRANSITION_V1:', 'transition'), ('ASSEMBLY_IDEAL_SURFACE_CROSSING_V1:', 'surface')):
                    if marker in line:
                        row = parse_json_object(line.split(marker, 1)[1].encode('utf-8'), source=f'{path}:{number}')
                        assembly_raw.append((kind, row, ids, path, number))
                marker = 'MR_MIRROR_TURN_V1:'
                if marker in line:
                    row = parse_json_object(line.split(marker, 1)[1].encode('utf-8'), source=f'{path}:{number}')
                    mirror_raw.append((row, ids))
                marker = 'MR_STRIPE_PHASE_V1:'
                if marker in line:
                    row = parse_json_object(line.split(marker, 1)[1].encode('utf-8'), source=f'{path}:{number}')
                    stripe_raw.append((row, ids))
            if focus and 'OA_FOCUS_INCOMPLETE_V1:' in line:
                raise ValueError('OA focus callback history or terminal endpoint is incomplete')
            if focus and 'OA_FOCUS_STOP_V1:' in line:
                import re
                match=re.fullmatch(r'\s*ion=(\d+) particle_id=(\d+) endpoint_time_us=([^\s]+) terminal_mode=(action_endpoint|plane_reconciled)\s*',line.split('OA_FOCUS_STOP_V1:',1)[1])
                if not match:
                    raise ValueError('OA focus stop marker differs')
                native,pid=int(match[1]),int(match[2]);time=float(match[3])
                if not 1<=native<=len(ids) or ids[native-1]!=pid or pid in focus_stops or not math.isfinite(time):
                    raise ValueError('OA focus stop identity differs')
                focus_stops[pid]=dict(time=time,mode=match[4])
            if 'RF_DYNAMICS_V1:' in line:
                control=json.loads(line.split('RF_DYNAMICS_V1:',1)[1])
                if (set(control)!={'grouped','repulsion','relativity','segment_global'} or type(control['grouped'])is not int
                        or control['grouped']not in (0,1) or control['repulsion']!='none'
                        or type(control['relativity'])is not int or control['relativity']!=0
                        or type(control['segment_global'])is not int or control['segment_global']!=1
                        or 'grouped' in flight and control['grouped']!=flight['grouped']):
                    raise ValueError('RF native dynamics differ from explicit collision-free policy')
                controls.append(control)
            if strict_birth_and_observations and 'RF_OBSERVATION_INCOMPLETE_V1:' in line:
                import re
                marker_pairs=re.findall(r'(\w+)=([^\s]+)',line.split('RF_OBSERVATION_INCOMPLETE_V1:',1)[1]);fields_in=dict(marker_pairs)
                if len(marker_pairs)!=len(fields_in) or set(fields_in)!={'ion','particle_id','reason'} or fields_in['reason'] not in {'callback_before_pending','equal_time_conflict','terminal_before_retained_history'}:
                    raise ValueError('IP–MR incomplete observation marker differs')
                native=int(fields_in['ion']);pid=int(fields_in['particle_id'])
                if not 1<=native<=len(ids) or ids[native-1]!=pid or str(native)!=fields_in['ion'] or str(pid)!=fields_in['particle_id'] or pid in incomplete:raise ValueError('IP–MR incomplete observation identity differs')
                incomplete[pid]=fields_in['reason']
            if 'RF_NATIVE_STATE_V1:' not in line:continue
            row=json.loads(line.split('RF_NATIVE_STATE_V1:',1)[1])
            if set(row)!=fields:raise ValueError('RF native state wire fields differ')
            if (type(row['ion'])is not int or not 1<=row['ion']<=len(ids) or row['particle_id']!=ids[row['ion']-1]
                    or type(row['particle_id'])is not int or type(row['instance'])is not int or row['instance']<0
                    or any(type(v)not in (int,float) or not math.isfinite(v) for k,v in row.items() if k not in {'event','reason'})):
                raise ValueError('RF native identity/numerical state differs')
            if assembly and row['instance'] > len(metadata['native_instance_observations']['slot_roles']):
                raise ValueError('Assembly native state slot is undeclared')
            pid=row['particle_id'];original=source_rows[pid]
            if row['mass_amu']!=original['mass_amu'] or row['charge_state']!=original['charge_state']:
                raise ValueError('RF native particle changes physical mass or signed charge')
            row.update(raw_line_number=number,log=str(path))
            event=row['event']
            if event=='source_release':
                if pid in births:raise ValueError('RF particle has duplicate actual birth')
                if row['instrument_time_us']!=original['instrument_time_us']:raise ValueError('RF native start clock differs')
                for axis in 'xyz':
                    if (not binary64_serialization_close(row[axis+'_mm'],original['position_'+axis+'_mm'])
                            or not binary64_serialization_close(row['v'+axis+'_mm_per_us'],original['velocity_'+axis+'_m_s']/1000)):
                        raise ValueError('RF native birth 6D differs from frozen source')
                births[pid]=row
            elif event=='terminal':
                if pid in terminals:raise ValueError('RF particle has duplicate raw terminal')
                if row['reason']not in {'unknown','deadline','accepted_cut'}:raise ValueError('RF terminal reason is undeclared')
                terminals[pid]=row
            elif event=='shared':
                candidates = flight.get('observation_times_us', [])
                if flight.get('actual_observation_endpoints'):
                    if (row['reason'] not in {'accepted_native_endpoint', 'actual_birth'}
                            or sum(binary64_serialization_close(row['instrument_time_us'], t) for t in candidates) != 1):
                        raise ValueError('held-OFF shared observation lacks one actual native endpoint')
                elif row['instrument_time_us'] not in candidates:
                    raise ValueError('RF shared time is undeclared')
                if any(r['particle_id']==pid and r['instrument_time_us']==row['instrument_time_us'] for r in shared):raise ValueError('RF shared state duplicated')
                shared.append(row)
            elif event=='preaction_contact' and strict_birth_and_observations:
                if pid in contacts or row['reason']!='native_splat_minus_one':raise ValueError('IP–MR contact provenance differs')
                contacts[pid]=row
            elif event=='deadline_endpoint':
                if pid in ends:raise ValueError('RF deadline endpoint duplicated')
                ends[pid]=row
            else:raise ValueError('unsupported RF native event')
            events.append(row)
        if len(controls)!=1:raise ValueError('RF log requires one actual dynamics readback')
        dynamics.append(controls[0])
    if seen!=ordered or len(set(seen))!=len(seen) or set(births)!=set(ordered) or set(terminals)!=set(ordered):
        raise ValueError('RF logs omit/duplicate source cohort actual births or native terminals')
    observation = (read_plane_observations(logs, ordered, counts, definitions, consumed_plane_events=consumed,
                                          allow_focus_boundary=focus, **plane_options)
                   if definitions else None)
    if focus:
        if observation is None or observation['status'] != 'complete':
            raise ValueError('OA focus requires complete plane evidence')
        planes_by_id={row['observation_id']:row for row in flight['oa_focus_runtime']['planes']}
        if set(planes_by_id)!={'oa_focus_exit','oa_focus_plane'}:
            raise ValueError('OA focus requires its exact two derived planes')
        for row in observation['rows']:
            plane=planes_by_id[row['observation_id']]
            if row['direction']!='outward' or any(sum(row['step_'+endpoint+'_v'+axis+'_mm_per_us']*normal for axis,normal in zip('xyz',plane['normal'],strict=True))<=0 for endpoint in ('start','end')):
                raise ValueError('OA focus crossing must move in its declared negative-z direction')
            for label,field in (('start','signed_distance_before_mm'),('end','signed_distance_after_mm')):
                distance=sum((row['step_'+label+'_'+axis+'_mm']-center)*normal for axis,center,normal in zip('xyz',plane['center_mm'],plane['normal'],strict=True))
                if not binary64_serialization_close(distance,row[field]):
                    raise ValueError('OA focus bracket differs from its authored plane')
            a,b=row['signed_distance_before_mm'],row['signed_distance_after_mm']
            fraction=-a/(b-a)
            if not binary64_serialization_close(row['instrument_time_us'],row['step_start_instrument_time_us']+fraction*(row['step_end_instrument_time_us']-row['step_start_instrument_time_us'])):
                raise ValueError('OA focus time differs from its actual bracket')
            for axis in 'xyz':
                for prefix,suffix in (('', '_mm'),('v','_mm_per_us')):
                    key=prefix+axis+suffix
                    if not binary64_serialization_close(row[key],row['step_start_'+key]+fraction*(row['step_end_'+key]-row['step_start_'+key])):
                        raise ValueError('OA focus 6D differs from its actual bracket')
        if any(row['observation_id']=='oa_focus_plane' and row['particle_id'] not in focus_stops for row in observation['rows']):
            raise ValueError('OA focus plane evidence lacks its actual focus stop')
        for pid,stop in focus_stops.items():
            rows=[row for row in observation['rows'] if row['particle_id']==pid]
            by_id={row['observation_id']:row for row in rows}
            if (len(rows)!=2 or set(by_id)!={'oa_focus_exit','oa_focus_plane'} or
                    by_id['oa_focus_exit']['instrument_time_us']>by_id['oa_focus_plane']['instrument_time_us'] or
                    not binary64_serialization_close(stop['time'],terminals[pid]['instrument_time_us'])):
                raise ValueError('OA focus stop lacks its complete ordered native plane evidence')
            final=by_id['oa_focus_plane']
            planes=flight['oa_focus_runtime']['planes']
            if planes[0]['center_mm']==planes[1]['center_mm'] and planes[0]['normal']==planes[1]['normal']:
                for key in ('instrument_time_us','x_mm','y_mm','z_mm','vx_mm_per_us','vy_mm_per_us','vz_mm_per_us'):
                    if not binary64_serialization_close(by_id['oa_focus_exit'][key],final[key]):
                        raise ValueError('coincident OA focus observations differ')
            if stop['mode']=='plane_reconciled' and not binary64_serialization_close(final['instrument_time_us'],stop['time']):
                raise ValueError('OA focus reconciled terminal time differs from plane interpolation')
            for axis in 'xyz':
                prefix='step_end_' if stop['mode']=='action_endpoint' else ''
                if (not binary64_serialization_close(final[prefix+axis+'_mm'],terminals[pid][axis+'_mm']) or
                        not binary64_serialization_close(final[prefix+'v'+axis+'_mm_per_us'],terminals[pid]['v'+axis+'_mm_per_us'])):
                    raise ValueError('OA focus native terminal differs from the crossing endpoint')
    cuts=read_cut_stop_events(logs,ordered,counts,policy,observation,terminals)
    if strict_birth_and_observations:
        diagnostic_shared=[row for row in shared if row['particle_id'] in incomplete]
        shared=[row for row in shared if row['particle_id'] not in incomplete]
        events=[row for row in events if not (row['event']=='shared' and row['particle_id'] in incomplete)]
        diagnostic_planes=[]
        if observation is not None:
            diagnostic_planes=[row for row in observation['rows'] if row['particle_id'] in incomplete]
            observation['rows']=[row for row in observation['rows'] if row['particle_id'] not in incomplete]
            if incomplete:observation['status']='incomplete'
        for row in shared:
            pid=row['particle_id']
            if not births[pid]['instrument_time_us']<=row['instrument_time_us']<=terminals[pid]['instrument_time_us']:
                raise ValueError('IP–MR shared observation exceeds native lifetime or method')
            if row['reason']=='actual_birth':
                keys=('instrument_time_us','x_mm','y_mm','z_mm','vx_mm_per_us','vy_mm_per_us','vz_mm_per_us','instance')
                if any(row[key] != births[pid][key] for key in keys):
                    raise ValueError('actual birth observation differs from native initialize state')
            elif row['reason'] != ('accepted_native_endpoint' if flight.get('actual_observation_endpoints')
                                   else 'accepted_step_linear_interpolation'):
                raise ValueError('IP–MR shared observation exceeds native lifetime or method')
        if observation is not None:
            for row in observation['rows']:
                pid=row['particle_id']
                reconciled=(focus and pid in focus_stops and focus_stops[pid]['mode']=='plane_reconciled'
                            and (row['instrument_time_us']<=terminals[pid]['instrument_time_us'] or binary64_serialization_close(row['instrument_time_us'],terminals[pid]['instrument_time_us'])))
                if (row['step_start_instrument_time_us']<births[pid]['instrument_time_us'] or
                        (row['step_end_instrument_time_us']>terminals[pid]['instrument_time_us'] and not reconciled)):
                    raise ValueError('IP–MR plane observation exceeds native lifetime')
    mirror_turn = _mr_phase_origin(mirror_raw, assembly_metadata.get('mirror_turn'),
                                   source_provenance.get('target_frame_id'), observation, births, terminals) if assembly else None
    stripe_phase = _mr_stripe_phase(stripe_raw, assembly_metadata.get('mirror_turn'), mirror_turn,
                                    terminals, incomplete) if assembly else []
    return dict(ordered=ordered, births=births, terminals=terminals, mirror_turn=mirror_turn,
                stripe_phase=stripe_phase,
                focus_stops=focus_stops, cuts=cuts, ends=ends,
                deadlines=deadlines, strict_birth_and_observations=strict_birth_and_observations, contacts=contacts,
                observation=observation, dynamics=dynamics, events=events,
                shared=shared, assembly_raw=assembly_raw, assembly_metadata=assembly_metadata,
                logs=logs, incomplete=incomplete, diagnostic_shared=(diagnostic_shared if strict_birth_and_observations else None),
                diagnostic_planes=(diagnostic_planes if strict_birth_and_observations else None), ip_mr=ip_mr, policy=policy)
