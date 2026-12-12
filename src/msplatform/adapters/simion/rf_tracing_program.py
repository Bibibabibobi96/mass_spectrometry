"""Independent RF/OA Program projection using the existing model, pulse and source-clock owners."""
from __future__ import annotations
import copy
import math
from pathlib import Path
from typing import Any, Mapping
from msplatform.adapters.simion.prepared_model import require_prepared_model,model_geometry,render_model_configuration
from msplatform.adapters.simion.lua_serialization import lua_value
from msplatform.adapters.simion.particle_source_wire import canonical_clock_lua
from msplatform.adapters.simion.resources import native_resource_path
from msplatform.adapters.simion.tracing_program import _instrument_plane_observations,_stage_rf_plane_observations
from msplatform.adapters.simion import trajectory_quality


def validate_rf_flight(flight,*,requires_rf):
    keys={'maximum_flight_us','maximum_step_us','trajectory_quality'}|({'rf_steps_per_period'} if requires_rf else set())
    if 'observation_times_us' in flight:keys.add('observation_times_us')
    if 'grouped' in flight:
        keys.add('grouped')
        if type(flight['grouped'])is not int or flight['grouped']not in (0,1):
            raise ValueError('RF grouped scheduling must be integer zero or one')
    if set(flight)!=keys:raise ValueError('RF flight requires explicit pulse-free step/quality controls')
    for key in ['maximum_flight_us','maximum_step_us']:
        value=flight[key]
        if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or value<=0:
            raise ValueError('RF flight '+key+' must be positive finite')
    trajectory_quality.validate_program_trajectory_quality(flight['trajectory_quality'])
    if requires_rf:
        value=flight['rf_steps_per_period']
        if type(value)is not int or value<1:
            raise ValueError('RF flight rf_steps_per_period is outside the supported native range')
    if 'observation_times_us' in flight:
        times=flight['observation_times_us']
        if (not isinstance(times,list) or not times or any(type(t)not in (int,float) or not math.isfinite(t) for t in times)
                or any(a>=b for a,b in zip(times,times[1:]))):
            raise ValueError('RF observation times must be finite strictly increasing')
    return dict(copy.deepcopy(flight),tracing_kind='independent_rf')


def _ip_mr_bindings(document, admission, *, native_paths=True):
    """Check common IP–MR bindings, projecting PA paths only for actual rendering."""
    if (not isinstance(admission,dict) or admission.get('schema_version') not in (1, 2)
            or admission.get('role')!='ip_mr_scalar_basis_binding'
            or admission.get('model_identity_sha256')!=document['model_identity_sha256']):
        raise ValueError('matching admitted IP閳ユ彈R scalar basis required')
    bases=admission['bases']
    rows=[row for row in document['native_drive_rows'] if row['kind']=='ip_schedule']
    rf=[row for row in document['native_drive_rows'] if row['kind']=='rf']
    if len(rows)!=15 or {row['schedule_index'] for row in rows}!=set(range(1,16)):
        raise ValueError('complete explicit IP schedule group mapping required')
    groups=[dict(instance_id=row['instance_id'],electrode_group_id=row['electrode_group_id'],
        schedule_index=row['schedule_index'],coefficient='model_drive.evaluate_at.voltage_v') for row in rows]
    if admission.get('ip_groups')!=groups:
        raise ValueError('admitted IP group/index mapping differs from model')
    if rf:
        signature={(row['waveform'],row['frequency_hz'],row['phase_rad']) for row in rf}
        if len(signature)!=1:
            raise ValueError('one admitted RF reference cannot cover multiple RF signatures')
        row=rf[0];rf_identity=dict(instance_id=row['instance_id'],waveform=row['waveform'],
            frequency_hz=row['frequency_hz'],phase_rad=row['phase_rad'],coefficient='dimensionless_rf_waveform')
        if admission.get('rf')!=rf_identity:
            raise ValueError('admitted RF signature differs from model')
    elif admission.get('rf') is not None:
        raise ValueError('admitted RF signature differs from model')
    expected={'carrier'}|{'ip_'+str(i) for i in range(1,16)}|({'rf_reference'} if rf else set())
    if set(bases)!=expected:
        raise ValueError('admitted scalar basis coverage differs from model')
    records=[]
    def mask_identity(grid, record):
        # Optional for legacy/inert bindings; actual admission supplies all fields.
        if not all(key in record for key in ('sha256','bytes')) or not grid.get('frame_id'):
            return {}
        return {'mask_identity': dict(sha256=record['sha256'], bytes=record['bytes'], frame_id=grid['frame_id'])}
    def project(level):
        grid, selected = level['grid'], level['records']
        records.extend(copy.deepcopy(list(selected.values())))
        if not native_paths:
            typed = admission['schema_version'] == 2
            required = {'scalar_grid', 'grid'} if typed else {'field_v', 'field_valid', 'grid'}
            forbidden = {'field_v', 'field_valid'} if typed else {'scalar_grid'}
            if not required <= selected.keys() or forbidden & selected.keys():
                raise ValueError('IP–MR admitted scalar records differ from the basis schema')
            return {}
        if not {'field_v', 'field_valid'} <= selected.keys():
            raise ValueError('IP–MR Program requires the private native PA pair for its scalar grid')
        return dict(mode='comsol_static_scalar_v', scalar_pa=selected['field_v']['path'],
                    valid_pa=selected['field_valid']['path'], origin_mm=grid['origin_mm'],
                    pitch_mm=grid['pitch_mm'], dimensions=grid['dimensions'],
                    ideal_sheet_projection=level['ideal_sheet_projection'],
                    **mask_identity(grid, selected['field_valid']))

    def binding(name):
        item = bases[name]
        projected = project(item)
        if item.get('refinement_windows'):
            projected['refinement_windows'] = [
                dict(project(level), name=level['name'], active_box_mm=level['active_box_mm'])
                for level in item['refinement_windows']]
        return projected
    terms=[dict(binding=binding('carrier'),coefficient=dict(kind='constant'))]
    for row in rows:
        terms.append(dict(binding=binding('ip_'+str(row['schedule_index'])),coefficient=dict(
            kind='scientific_group_voltage',instance_id=row['instance_id'],electrode_group_id=row['electrode_group_id'])))
    if rf:
        row=rf[0]
        if document['drive']['clock']['phase_reference_instrument_time_us'] != 0:
            raise ValueError('RF phase reference must be instrument time zero')
        terms.append(dict(binding=binding('rf_reference'),coefficient=dict(kind='canonical_rf_waveform',
            waveform=row['waveform'],frequency_hz=row['frequency_hz'],phase_rad=row['phase_rad'])))
    return dict(model_identity_sha256=document['model_identity_sha256'],bases=terms),records

def _neutral_sampled_bindings(document: Mapping[str, Any], admission: Mapping[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Project the verified published neutral basis into the shared scalar adapter."""
    if (admission.get('role') != 'generic_linear_scalar_admission'
            or admission.get('model_identity_sha256') != document['model_identity_sha256']):
        raise ValueError('matching admitted generic scalar basis required')
    bases, weights = admission['bases'], admission['weights']
    if not bases or set(bases) != set(weights):
        raise ValueError('generic scalar basis and weights differ')
    records = []
    def project(item: Mapping[str, Any]) -> dict[str, Any]:
        grid, selected = item['grid'], item['records']
        records.extend(copy.deepcopy(list(selected.values())))
        result = dict(mode='comsol_static_scalar_v', scalar_pa=selected['field_v']['path'],
                      valid_pa=selected['field_valid']['path'], origin_mm=grid['origin_mm'],
                      pitch_mm=grid['pitch_mm'], dimensions=grid['dimensions'],
                      ideal_sheet_projection=item['ideal_sheet_projection'])
        if item.get('refinement_windows'):
            result['refinement_windows'] = []
            for level in item['refinement_windows']:
                window = project(level)
                window.update(name=level['name'], active_box_mm=level['active_box_mm'])
                result['refinement_windows'].append(window)
        return result
    result = dict(model_identity_sha256=document['model_identity_sha256'], bases=[
        dict(binding=project(item), weights=copy.deepcopy(weights[name]))
        for name, item in bases.items()])
    return result, records


def _ip_mr_priority_program(policy: Mapping[str, Any], slot_domains: list[str | None]) -> str:
    """Compose the admitted collision policy into this Program's native hook."""
    from msplatform.adapters.simion.ip_mr_collision import render_ip_mr_instance_adjust
    required = {'background', 'rf', 'ip', 'analyzer', 'detector'}
    if not isinstance(policy, Mapping) or set(policy.get('roles', {})) != required:
        raise ValueError('complete five-slot IP閳ユ彈R priority roles required')
    instances = policy.get('instances')
    if (not isinstance(instances, list) or len(instances) != 5
            or any(not isinstance(row, Mapping) or type(row.get('instance_index')) is not int for row in instances)
            or {row['instance_index'] for row in instances} != set(range(1, 6))):
        raise ValueError('complete five-slot IP閳ユ彈R priority instances required')
    ordered = sorted(instances, key=lambda row: row['instance_index'])
    roles = policy['roles']
    names = [None if row.get('role') == roles['background'] else row.get('role') for row in ordered]
    if names != slot_domains or {row.get('role') for row in ordered} != set(roles.values()):
        raise ValueError('IP閳ユ彈R priority differs from actual tracing slot domains')
    analyzer = policy.get('analyzer_slot')
    if type(analyzer) is not int or not 1 <= analyzer <= 5 or ordered[analyzer-1]['role'] != roles['analyzer']:
        raise ValueError('IP閳ユ彈R analyzer priority slot differs')
    return render_ip_mr_instance_adjust(policy) + '\nfunction segment.instance_adjust() ip_mr_priority_adjust() end\n'


def _native_birth_program_prefix(plan, domains):
    ids = [row['particle_id'] for row in plan['rows']]
    if not ids:
        raise ValueError('an empty birth cohort has no native Program')
    arrays = dict(single_flight_source_particle_id=ids,
        single_flight_time_origin_us=[row['instrument_time_us'] for row in plan['rows']],
        single_flight_absolute_deadline_us=[plan['absolute_deadlines_us_by_particle_id'][pid] for pid in ids],
        rf_initial_velocities=[[row['velocity_'+axis+'_m_s']/1000 for axis in 'xyz'] for row in plan['rows']],
        rf_instance_domains=domains, rf_observation_times=plan['flight'].get('observation_times_us', []))
    return (''.join('local '+name+'='+lua_value(value)+'\n' for name, value in arrays.items())
        + 'local single_flight_particle_id_offset=0\n'+canonical_clock_lua()
        + 'local rf_step_cap_us='+lua_value(plan['flight']['maximum_step_us'])+'\n')


def render_assembly_pulse_controls(plan, *, binding=None, drive, geometry, native_sources,
                                   scalar_fields=None, collision_slots=None, mirror_turn=None):
    """Use one birth/terminal Program for both spatial field-selection modes."""
    from msplatform.adapters.simion.tracing_program import render_assembly_pulse_selection, render_native_pulse_scalar
    from msplatform.contracts.pulse import validate_pulse_timing

    steady = 'pulse' not in drive
    pulse = plan['flight'].get('pulse', drive.get('pulse'))
    validate_pulse_timing(pulse)
    if (steady and scalar_fields is None) or (scalar_fields is not None and len(scalar_fields) != (1 if steady else 2)):
        raise ValueError('Assembly scalar hierarchy count must match the steady or timed drive')
    held_off = plan['observations'].get('assembly_pulse_pilot') is not None
    selected = plan.get('pulse_selection_use')
    if (held_off and selected is not None) or (steady and (held_off or selected is not None)):
        raise ValueError('Assembly pulse controls must match the authored drive')
    expected_pulse = {'mode': 'held_off'} if steady or held_off else (selected['effective_pulse'] if selected else drive['pulse'])
    if pulse != expected_pulse:
        raise ValueError('Assembly effective pulse differs from its authored run or held-OFF pilot')
    sources = dict(scalar_adapter_source=native_sources['scalar_field_adapter.lua'],
                   scalar_composer_source=native_sources['split_scalar_field.lua'])
    if scalar_fields is None:
        if binding is None or collision_slots is not None:
            raise ValueError('field-selected Assembly requires its single coupled binding')
        slots = [row['name'] for row in binding['roles']]
        module = render_assembly_pulse_selection(binding, clock_epoch_id=drive['clock']['clock_epoch_id'], **sources)
    else:
        if (binding is not None or not isinstance(collision_slots, list) or not collision_slots
                or any(not isinstance(name, str) or not name for name in collision_slots)
                or len(set(collision_slots)) != len(collision_slots)):
            raise ValueError('independent scalar selection requires only explicit physical collision slots')
        slots = collision_slots
        module = render_native_pulse_scalar(*scalar_fields, **sources)
    program = 'simion.workbench_program()\n' + _native_birth_program_prefix(plan, slots)
    program += 'local rf_trajectory_quality='+lua_value(plan['flight']['trajectory_quality'])+'\n'
    program += 'local rf_grouped=nil\nlocal rf_static_operating=true\nlocal rf_committed_observations=true\n'
    program += 'local rf_request_actual_endpoints='+lua_value(held_off)+'\n'
    program += native_sources['rf_tracing.lua']
    if not steady:
        program += '\nlocal assembly_pulse_hook=(function()\n'+native_sources['pulse_timing_hook.lua']+'\nend)()\n'
        program += 'local assembly_waveforms=(function()\n'+native_sources['voltage_waveforms.lua']+'\nend)()\n'
        timing = ('pulse_mode=function() return 2 end' if held_off else
                  'pulse_mode=function() return 1 end,pulse_time_us='+lua_value(pulse['time_us'])
                  + ',pulse_width_us='+lua_value(pulse['width_us']))
        program += ('local assembly_pulse=assembly_pulse_hook.compile_physical{voltage_waveforms=assembly_waveforms,'
                    + timing + '}\n')
        program += 'assembly_pulse.instrument_time_us=single_flight_instrument_time_us\n'
    if scalar_fields is None:
        program += '\nlocal assembly_field=(function()\n'+module+'\nend)().new(assembly_pulse)\n'
        program += '''function segment.instance_adjust()
  if ion_instance~=0 and ion_instance~=assembly_field.instance_adjust(ion_px_mm,ion_py_mm,ion_pz_mm) then
    ion_instance=0
  end
end
'''
        field_call = 'assembly_field.efield_adjust(instance,ion_px_mm,ion_py_mm,ion_pz_mm)'
    elif steady:
        program += '\nlocal assembly_field=(function()\n'+module+'\nend)()\n'
        field_call = 'assembly_field(instance,ion_px_mm,ion_py_mm,ion_pz_mm,{})'
    else:
        program += '\nlocal assembly_field=(function()\n'+module+'\nend)()(assembly_pulse)\n'
        field_call = 'assembly_field(instance,ion_px_mm,ion_py_mm,ion_pz_mm,single_flight_instrument_time_us())'
    program += '''function segment.efield_adjust()
  if ion_instance==0 then return end
  local instance=assert(simion.wb.instances[ion_instance],'selected Assembly PA instance missing')
  ion_dvoltsx_gu,ion_dvoltsy_gu,ion_dvoltsz_gu=''' + field_call + '''
end
'''
    if not steady:
        program += '''local assembly_previous_tstep=segment.tstep_adjust
function segment.tstep_adjust()
  assembly_previous_tstep()
  ion_time_step=assembly_pulse.cap_timestep_at(single_flight_instrument_time_us(),ion_time_step)
end
'''
    definitions = plan['observations']['plane_observations']
    plane_metadata = {}
    ids = [row['particle_id'] for row in plan['rows']]
    if definitions:
        program = _instrument_plane_observations(program, definitions, geometry, consumed_plane_events=[],
            particle_ids=ids, start_times_us=[row['instrument_time_us'] for row in plan['rows']],
            propagation_stop=None, build_metadata=plane_metadata)
    # Both observers use only RF's terminal-reconciled accepted intervals.
    if definitions:
        program = _stage_rf_plane_observations(program)
    surfaces = copy.deepcopy(geometry['ideal_surface_projections'])
    seen = set()
    for row in surfaces:
        key = (row['instance_id'], row['member_id'])
        axis = row['axis']
        if (key in seen or type(axis) is not int or axis not in (0, 1, 2)
                or any(not isinstance(value, str) or not value for value in key)):
            raise ValueError('Assembly ideal surface identity/axis differs')
        seen.add(key)
        for name in ('minimum_mm', 'maximum_mm'):
            values = row[name]
            if (not isinstance(values, list) or len(values) != 3
                    or any(type(v) not in (int, float) or not math.isfinite(v) for v in values)):
                raise ValueError('Assembly ideal surface bounds must be finite')
        lower, upper = row['minimum_mm'], row['maximum_mm']
        coordinate = row['world_coordinate_mm']
        if (type(coordinate) not in (int, float) or not math.isfinite(coordinate)
                or lower[axis] != coordinate or upper[axis] != coordinate
                or any(lower[i] >= upper[i] for i in range(3) if i != axis)):
            raise ValueError('Assembly ideal surface must be an exact bounded plane')
        inclusion = row['inclusion']
        if inclusion != {'kind': 'rectangle'}:
            if (set(inclusion) != {'kind', 'radius_mm', 'center_mm'} or inclusion['kind'] != 'disk'
                    or type(inclusion['radius_mm']) not in (int, float)
                    or not math.isfinite(inclusion['radius_mm']) or inclusion['radius_mm'] <= 0
                    or not isinstance(inclusion['center_mm'], list) or len(inclusion['center_mm']) != 3
                    or any(type(v) not in (int, float) or not math.isfinite(v) for v in inclusion['center_mm'])
                    or inclusion['center_mm'][axis] != coordinate):
                raise ValueError('Assembly ideal surface inclusion differs')
    declaration = 'local function rf_observe_extra(p,e)'
    if program.count(declaration) != 1:
        raise ValueError('Assembly accepted observation hook differs')
    plane_declaration = 'local function assembly_observe_planes(p,e'
    program = program.replace(declaration, plane_declaration+')', 1)
    observer = 'local assembly_observed_surfaces='+lua_value(surfaces)+'\n'
    if mirror_turn is not None:
        if (not isinstance(mirror_turn, Mapping)
                or set(mirror_turn) - {'observe_stripe_phase'} != {
                    'particle_id', 'arm_observation_id', 'frame_id', 'mirror_regions',
                    'arm_aperture_mm', 'entry_path', 'target_half_oscillation_count'}
                or ('observe_stripe_phase' in mirror_turn and mirror_turn['observe_stripe_phase'] is not True)
                or type(mirror_turn['particle_id']) is not int or mirror_turn['particle_id'] not in ids
                or not isinstance(mirror_turn['frame_id'], str) or not mirror_turn['frame_id']
                or mirror_turn['frame_id'] != geometry.get('native_frame_id')
                or sum(item['observation_id'] == mirror_turn['arm_observation_id']
                       and item['schema_version'] == 3 and item.get('particle_id') == mirror_turn['particle_id']
                       for item in definitions or ()) != 1):
            raise ValueError('MR mirror turn requires an exact native-frame particle and arm-plane binding')
        entry_path = mirror_turn['entry_path']
        bound_planes = {item['observation_id'] for item in definitions or ()
                        if item['schema_version'] == 3 and item.get('particle_id') == mirror_turn['particle_id']}
        if not isinstance(entry_path, list) or not entry_path:
            raise ValueError('MR mirror turn requires a preceding plane sequence')
        for step in entry_path:
            if (not isinstance(step, Mapping) or set(step) - {'y_bounds_mm'} != {'observation_id', 'direction'}
                    or not isinstance(step['observation_id'], str)
                    or step['observation_id'] not in bound_planes
                    or step['observation_id'] == mirror_turn['arm_observation_id']
                    or step['direction'] not in ('inward', 'outward')):
                raise ValueError('MR mirror turn entry plane is not bound to the reference particle')
            bounds = step.get('y_bounds_mm')
            if 'y_bounds_mm' in step and (not isinstance(bounds, list) or len(bounds) != 2
                    or any(type(value) not in (int, float) or not math.isfinite(value) for value in bounds)
                    or bounds[0] >= bounds[1]):
                raise ValueError('MR mirror turn entry requires finite ordered limits')
        aperture = mirror_turn['arm_aperture_mm']
        if (not isinstance(aperture, Mapping) or set(aperture) != {'x_mm', 'y_mm'}
                or any(not isinstance(bounds, list) or len(bounds) != 2
                       or any(type(value) not in (int, float) or not math.isfinite(value) for value in bounds)
                       or bounds[0] >= bounds[1] for bounds in aperture.values())):
            raise ValueError('MR arm plane requires a finite open shield aperture')
        plane_emit = "          single_flight_write_trace(string.format('PLANE_OBSERVATION_V1:"
        if program.count(plane_emit) != 1:
            raise ValueError('MR turn arm-plane observation insertion point differs')
        program = program.replace(plane_declaration+')', plane_declaration+',arm_mirror)', 1)
        projected_axes = """            p.t+f*(time-p.t),p.x+f*(ion_px_mm-p.x),p.y+f*(ion_py_mm-p.y),p.z+f*(ion_pz_mm-p.z),
            p.vx+f*(ion_vx_mm-p.vx),p.vy+f*(ion_vy_mm-p.vy),p.vz+f*(ion_vz_mm-p.vz),"""
        if program.count(projected_axes) != 1:
            raise ValueError('MR accepted plane projection differs')
        program = program.replace(plane_emit, r"""          local t,x,y,z,vx,vy,vz=
"""+projected_axes.strip().removesuffix(',')+r"""
          if arm_mirror then
            arm_mirror(plane.observation_id,direction,
              {t_us=t,x_mm=x,y_mm=y,z_mm=z,vx_mm_us=vx,vy_mm_us=vy,vz_mm_us=vz})
          end
"""+plane_emit, 1)
        program = program.replace(projected_axes, '            t,x,y,z,vx,vy,vz,', 1)
        observer += ('local mr_counter_factory=(function()\n'+native_sources['mirror_cycle_counter.lua']
                     +'\nend)()\nlocal mr_turn_config='+lua_value(mirror_turn)+'\n')
        observer += r"""local mr_counter,mr_turn_emitted,mr_slow_emitted,mr_target_emitted=nil,false,false,false
local mr_entry_step,mr_entry_time=1,-math.huge
local mr_plane_hits
local function queue_mr_crossing(id,direction,hit)
  if single_flight_canonical_particle_id()~=mr_turn_config.particle_id then return end
  mr_plane_hits=mr_plane_hits or {}
  mr_plane_hits[#mr_plane_hits+1]={id=id,direction=direction,hit=hit}
end
local function arm_mirror(id,direction,hit)
  if mr_counter or hit.t_us<=mr_entry_time then return end
  local step=mr_turn_config.entry_path[mr_entry_step]
  if step then
    local y=step.y_bounds_mm
    if id==step.observation_id and direction==step.direction
        and (not y or (y[1]<=hit.y_mm and hit.y_mm<=y[2])) then
      mr_entry_step,mr_entry_time=mr_entry_step+1,hit.t_us
    end
    return
  end
  local aperture=mr_turn_config.arm_aperture_mm
  if id==mr_turn_config.arm_observation_id and direction=='outward'
      and hit.vy_mm_us>0 and hit.vz_mm_us>0
      and aperture.x_mm[1]<hit.x_mm and hit.x_mm<aperture.x_mm[2]
      and aperture.y_mm[1]<hit.y_mm and hit.y_mm<aperture.y_mm[2] then
    mr_counter=mr_counter_factory.new(mr_turn_config.mirror_regions,1,-1,mr_turn_config.target_half_oscillation_count,
      mr_turn_config.observe_stripe_phase)
    mr_counter:arm_main_drift(hit)
  end
end
local function observe_mr_turn(e)
  if not mr_counter or mr_target_emitted or (mr_turn_emitted and not mr_turn_config.observe_stripe_phase)
      or single_flight_canonical_particle_id()~=mr_turn_config.particle_id then return end
  for _,event in ipairs(mr_counter:sample({t_us=e.t,x_mm=e.x,y_mm=e.y,z_mm=e.z,
      vx_mm_us=e.vx,vy_mm_us=e.vy,vz_mm_us=e.vz})) do
    if event.kind=='mirror_turn' and event.accepted and event.is_phase_origin_turn and event.side==1 then
      single_flight_write_trace(string.format('MR_MIRROR_TURN_V1: {"ion":%d,"particle_id":%.0f,"instrument_time_us":%.17g,"position_mm":[%.17g,%.17g,%.17g],"velocity_mm_per_us":[%.17g,%.17g,%.17g],"bracket_start_us":%.17g,"bracket_end_us":%.17g,"localization":%q}',
        ion_number,single_flight_canonical_particle_id(),event.t_us,event.x_mm,event.y_mm,event.z_mm,
        event.vx_mm_us,event.vy_mm_us,event.vz_mm_us,event.bracket_start_us,event.bracket_end_us,event.localization))
      mr_turn_emitted=true
      if not mr_turn_config.observe_stripe_phase then return end
    elseif mr_turn_emitted and not mr_target_emitted then
      local kind,direction=nil,0
      if event.kind=='central_plane' and event.accepted then
        kind,direction='mr_central_plane',event.direction
      elseif event.kind=='mirror_turn' and event.accepted then
        kind=event.half_cycles==mr_turn_config.target_half_oscillation_count and 'mr_target_k' or 'mr_fast_turn'
      elseif event.kind=='slow_turn' and not mr_slow_emitted then
        kind='mr_first_slow_turn'
      end
      if kind then
        single_flight_write_trace(string.format('MR_STRIPE_PHASE_V1: {"kind":%q,"direction":%d,"half_cycles":%d,"ion":%d,"particle_id":%.0f,"instrument_time_us":%.17g,"position_mm":[%.17g,%.17g,%.17g],"velocity_mm_per_us":[%.17g,%.17g,%.17g],"bracket_start_us":%.17g,"bracket_end_us":%.17g,"localization":%q}',
          kind,direction,event.half_cycles,ion_number,single_flight_canonical_particle_id(),
          event.t_us,event.x_mm,event.y_mm,event.z_mm,event.vx_mm_us,event.vy_mm_us,event.vz_mm_us,
          event.bracket_start_us,event.bracket_end_us,event.localization))
        if kind=='mr_first_slow_turn' then mr_slow_emitted=true end
        if kind=='mr_target_k' then mr_target_emitted=true end
      end
    end
  end
end
"""
    observer += r"""local assembly_sheet_pending,assembly_sheet_counts={},{}
local assembly_observation_initialize_run=segment.initialize_run
function segment.initialize_run()
  assembly_sheet_pending,assembly_sheet_counts={},{}
  return assembly_observation_initialize_run()
end
local function assembly_slot_name(slot)
  if slot==0 then return 'none' end
  return assert(rf_instance_domains[slot],'unknown actual native Assembly slot')
end
local function rf_observe_extra(p,e)
  assembly_observe_planes(p,e)
  if p.instance~=e.instance then
    single_flight_write_trace(string.format('ASSEMBLY_NATIVE_INSTANCE_TRANSITION_V1: {"particle_id":%.0f,"ion":%d,"old_instance":%d,"new_instance":%d,"old_role":%q,"new_role":%q,"start_time_us":%.17g,"instrument_time_us":%.17g,"start_position_mm":[%.17g,%.17g,%.17g],"position_mm":[%.17g,%.17g,%.17g]}',
      single_flight_canonical_particle_id(),ion_number,p.instance,e.instance,assembly_slot_name(p.instance),assembly_slot_name(e.instance),p.t,e.t,p.x,p.y,p.z,e.x,e.y,e.z))
  end
  local pending=assembly_sheet_pending[ion_number] or {}
  local counts=assembly_sheet_counts[ion_number] or {}
  assembly_sheet_pending[ion_number],assembly_sheet_counts[ion_number]=pending,counts
  local axes={'x','y','z'}
  for index,sheet in ipairs(assembly_observed_surfaces) do
    local axis=axes[sheet.axis+1]
    local a,b=p[axis]-sheet.world_coordinate_mm,e[axis]-sheet.world_coordinate_mm
    local start,landing=p,nil
    if a==0 and pending[index] then
      start,landing=pending[index].start,pending[index].landing
      a=start[axis]-sheet.world_coordinate_mm
    end
    if b==0 then
      if a~=0 then pending[index]={start=start,landing=landing or e} end
    else
      pending[index]=nil
      if (a<0 and b>0) or (a>0 and b<0) then
        local f=-a/(b-a)
        assert(f>0 and f<1,'Assembly sheet interpolation requires a true bracket')
        local hit=landing or {t=start.t+f*(e.t-start.t),x=start.x+f*(e.x-start.x),
          y=start.y+f*(e.y-start.y),z=start.z+f*(e.z-start.z)}
        local point={hit.x,hit.y,hit.z}
        local inside=true
        local distance=0
        for i=1,3 do
          if i~=sheet.axis+1 then
            inside=inside and point[i]>=sheet.minimum_mm[i] and point[i]<=sheet.maximum_mm[i]
            if sheet.inclusion.kind=='disk' then distance=distance+(point[i]-sheet.inclusion.center_mm[i])^2 end
          end
        end
        if sheet.inclusion.kind=='disk' then inside=inside and distance<=sheet.inclusion.radius_mm^2 end
        if inside then
          local direction=a<0 and 'positive' or 'negative'
          counts[index]=counts[index] or {positive=0,negative=0}
          counts[index][direction]=counts[index][direction]+1
          single_flight_write_trace(string.format('ASSEMBLY_IDEAL_SURFACE_CROSSING_V1: {"particle_id":%.0f,"ion":%d,"instance_id":%q,"member_id":%q,"direction":%q,"occurrence":%d,"instrument_time_us":%.17g,"position_mm":[%.17g,%.17g,%.17g],"start_time_us":%.17g,"end_time_us":%.17g,"old_instance":%d,"new_instance":%d}',
            single_flight_canonical_particle_id(),ion_number,sheet.instance_id,sheet.member_id,direction,counts[index][direction],hit.t,hit.x,hit.y,hit.z,start.t,e.t,start.instance,e.instance))
        end
      end
    end
  end
end
"""
    anchor = 'local function rf_observe_interval(p,e)'
    if program.count(anchor) != 1:
        raise ValueError('Assembly accepted interval hook differs')
    if mirror_turn is not None:
        observer = observer.replace('  assembly_observe_planes(p,e)\n', r"""  assembly_observe_planes(p,e,not mr_counter and queue_mr_crossing)
  if mr_plane_hits then
    table.sort(mr_plane_hits,function(a,b) return a.hit.t_us<b.hit.t_us end)
    for _,event in ipairs(mr_plane_hits) do arm_mirror(event.id,event.direction,event.hit) end
    mr_plane_hits=nil
  end
  observe_mr_turn(e)
""", 1)
        observer = observer.replace('  return assembly_observation_initialize_run()\n',
            '  mr_counter,mr_turn_emitted,mr_slow_emitted,mr_target_emitted=nil,false,false,false\n'
            '  mr_entry_step,mr_entry_time=1,-math.huge\n'
            '  return assembly_observation_initialize_run()\n', 1)
    program = program.replace(anchor, observer+anchor, 1)
    metadata = dict(tracing_kind='assembly_pulse', plane_observations=definitions or None,
        native_instance_observations=dict(marker='ASSEMBLY_NATIVE_INSTANCE_TRANSITION_V1',
            semantics='accepted_interval_actual_native_endpoints', none_instance=0, slot_roles=slots),
        ideal_surface_observations=dict(marker='ASSEMBLY_IDEAL_SURFACE_CROSSING_V1',
            semantics='opposite_side_accepted_bracket_with_bounded_aperture', definitions=surfaces),
        consumed_plane_events=[], propagation_stop=None,
        source_clock=dict(original_birth_times_us=[row['particle_birth_time_us'] for row in plan['rows']],
                          absolute_deadlines_us=[plan['absolute_deadlines_us_by_particle_id'][pid] for pid in ids]))
    if mirror_turn is not None:
        metadata['mirror_turn'] = dict(mirror_turn)
    verified_ids = [row['observation_id'] for row in definitions or () if row['schema_version'] in (2, 3)]
    if verified_ids:
        metadata['plane_observation_authority'] = {
            key: plane_metadata['plane_observation_authority'][key] for key in verified_ids}
    if scalar_fields is not None and any(
        'fast_adjust_voltages_v' in field
        for hierarchy in scalar_fields
        for field in (hierarchy, *hierarchy['refinement_windows'])
    ):
        metadata['native_fast_adjust'] = True
    return program, metadata


def render_rf_controls(model: Any, plan: Mapping[str, Any], *, assets: Mapping[str, Any],
                       native_sources: Mapping[str, str], scalar_bindings: dict[str, Any] | None = None,
                       slot_domains: list[str | None] | None = None,
                       hs1_gas: Mapping[str, float] | None = None) -> dict[str, Any]:
    """Render the existing Program with explicit scalar and native-slot bindings."""
    document=require_prepared_model(model)
    geometry=dict(model_geometry(model).frontend_geometry,native_frame_id=document['native_frame_id'])
    kind=plan['flight'].get('tracing_kind')
    ip_mr=kind=='ip_mr'
    static_world=kind=='static_world'
    neutral_sampled=kind=='neutral_sampled'
    joint=kind in {'rf_ip','ip_mr'}
    scheduled=any(row['kind']=='ip_schedule' for row in document['native_drive_rows'])
    if scheduled and static_world:
        raise ValueError('scheduled neutral model requires published sampled field')
    if scheduled and neutral_sampled and not plan['flight'].get('has_ip_schedule'):
        raise ValueError('neutral schedule flight capability differs from model')
    priority=plan.get('collision_priority')
    if priority is not None and not ip_mr:
        raise ValueError('collision priority requires IP閳ユ彈R tracing')
    if ip_mr:
        if geometry.get('role')!='simion_ip_mr_complete_geometry':
            raise ValueError('IP閳ユ彈R tracing requires complete selected geometry')
        expected=set(geometry['asset_components'])
        if (not isinstance(slot_domains,list) or len(slot_domains)!=len(expected)+1
                or sum(value is None for value in slot_domains)!=1
                or len(set(value for value in slot_domains if value is not None))!=len(expected)
                or set(value for value in slot_domains if value is not None)!=expected):
            raise ValueError('explicit workbench slot domains must cover each selected asset once')
        if not isinstance(scalar_bindings,dict):
            raise ValueError('explicit admitted IP閳ユ彈R scalar bindings required')
        if not {'scalar_field_adapter.lua','generic_scalar_field.lua'} <= native_sources.keys():
            raise ValueError('frozen IP閳ユ彈R scalar resources required')
        if 'rf_steps_per_period' not in plan['flight']:
            raise ValueError('IP閳ユ彈R HS1 requires explicit IP RF step resolution')
        composer_bindings,scalar_records=_ip_mr_bindings(document,scalar_bindings)
        names=copy.deepcopy(slot_domains)
    elif neutral_sampled:
        multi=geometry.get('role')=='simion_neutral_multi_domain_collision_geometry'
        expected=[None]+[f'domain_{i:02d}' for i in range(1,len(geometry['domain_order'])+1)] if multi else [None,'world']
        if geometry.get('role') not in {'simion_neutral_world_collision_geometry','simion_neutral_multi_domain_collision_geometry'} or slot_domains != expected:
            raise ValueError('neutral sampled tracing requires background then declared collision slots')
        if not isinstance(scalar_bindings, dict) or not {'scalar_field_adapter.lua', 'generic_scalar_field.lua'} <= native_sources.keys():
            raise ValueError('frozen neutral scalar binding and resources required')
        composer_bindings, scalar_records = _neutral_sampled_bindings(document, scalar_bindings)
        names = copy.deepcopy(slot_domains)
    else:
        if scalar_bindings is not None or slot_domains is not None:
            raise ValueError('sampled inputs require matching tracing representation')
        names=['world'] if geometry.get('role')=='simion_neutral_world_collision_geometry' else ['parent'] if joint else geometry['composition_plan']['scope']['instance_ids']
    ids=[row['particle_id'] for row in plan['rows']]
    if not ids:raise ValueError('zero RF cohort has no Program')
    config=render_model_configuration(model)
    def resource(name):return native_sources[name] if name in native_sources else native_resource_path(name).read_text(encoding='utf-8')
    prefix='simion.workbench_program()\n'
    prefix+='local rf_model_config=(function()\n'+config+'\nend)()\n'
    prefix+='local rf_kernel=(function()\n'+resource('rf_drive.lua')+'\nend)()\n'
    oa=plan['flight'].get('tracing_kind')=='independent_oa'
    def rf_model_has_pulse(doc):
        return any(row['kind'] == 'pulse' for row in doc['native_drive_rows'])
    if oa or joint or (neutral_sampled and (rf_model_has_pulse(document) or scheduled)):
        prefix+='local oa_pulse_hook=(function()\n'+resource('pulse_timing_hook.lua')+'\nend)()\n'
        prefix+='local oa_waveforms=(function()\n'+resource('voltage_waveforms.lua')+'\nend)()\n'
        ip_native=",(function(...)\n"+resource('native_drive.lua')+"\nend)" if joint or scheduled else ''
        prefix+='local rf_consumer=(function()\n'+resource('model_drive.lua')+'\nend)().new(rf_model_config,rf_kernel,oa_pulse_hook,oa_waveforms'+ip_native+')\n'
    else:
        prefix+='local rf_consumer=(function()\n'+resource('model_drive.lua')+'\nend)().new(rf_model_config,rf_kernel,nil,nil)\n'
    prefix+=_native_birth_program_prefix(plan, names)
    if 'rf_steps_per_period' in plan['flight']:
        prefix+='for _,row in ipairs(rf_model_config.groups) do if row.kind=="rf" then local value=rf_kernel.new_differential{waveform=row.waveform,frequency_hz=row.frequency_hz,phase_rad=row.phase_rad,rf_amplitude_v=row.rf_amplitude_v,rf_scale=1,rf_steps_per_period='+lua_value(plan['flight']['rf_steps_per_period'])+'}; rf_step_cap_us=math.min(rf_step_cap_us,value.timestep_cap_us) end end\n'
    prefix+='local rf_trajectory_quality='+lua_value(plan['flight']['trajectory_quality'])+'\n'
    prefix+='local rf_grouped='+lua_value(plan['flight'].get('grouped'))+'\n'
    prefix+='local rf_static_operating='+lua_value(static_world or neutral_sampled)+'\n'
    focus = plan['flight'].get('oa_focus_runtime')
    if focus is not None and not oa:
        raise ValueError('focus runtime requires independent OA tracing')
    if ip_mr or neutral_sampled or focus is not None or (joint and plan['flight'].get('original_birth_si') is True):
        prefix+='local rf_committed_observations=true\n'
    program=prefix+resource('rf_tracing.lua')
    focus_mode=plan['flight'].get('oa_focus_field_mode','native')
    if focus_mode not in {'native','zone1_ideal','zone2_ideal','full_ideal'} or (focus_mode!='native' and focus is None):
        raise ValueError('OA ideal field requires an authorized focus mode')
    if focus_mode!='native':
        authority=plan['observations']['oa_focus_authority']
        instance_id=authority['component_id']
        poses=[row['transform'] for row in geometry['composition_plan']['composition']['instances'] if row['instance_id']==instance_id]
        if len(poses)!=1 or poses[0]['rotation']!=[[1,0,0],[0,1,0],[0,0,1]]:
            raise ValueError('OA ideal field requires the authored axis-aligned placement')
        design=document['components_resolved'][instance_id]
        groups=document['drive']['groups'][instance_id]
        voltages=[groups[name]['voltage_v'] for name in ('repeller','intermediate_grid_1','exit_grid')]
        z_exit=design['local_exit_z_mm'];z_grid=design['grid_supports'][0]['grid_z_mm'];z_repeller=design['local_repeller_z_mm']
        if not z_exit<z_grid<z_repeller:
            raise ValueError('OA ideal field requires ordered actual electrode planes')
        spec=dict(mode=focus_mode,z_offset=poses[0]['translation_mm'][2],exit_z=z_exit,grid_z=z_grid,
                  repeller_z=z_repeller,voltages=voltages)
        program+='\nlocal oa_focus_ideal='+lua_value(spec)+'''\nfunction segment.efield_adjust()
  if ion_instance~=1 then return end
  local z=ion_pz_mm-oa_focus_ideal.z_offset
  local a,b,za,zb
  if (oa_focus_ideal.mode=='zone1_ideal' or oa_focus_ideal.mode=='full_ideal') and z>=oa_focus_ideal.grid_z and z<=oa_focus_ideal.repeller_z then
    a,b,za,zb=oa_focus_ideal.voltages[1],oa_focus_ideal.voltages[2],oa_focus_ideal.repeller_z,oa_focus_ideal.grid_z
  elseif (oa_focus_ideal.mode=='zone2_ideal' or oa_focus_ideal.mode=='full_ideal') and z>=oa_focus_ideal.exit_z and z<oa_focus_ideal.grid_z then
    a,b,za,zb=oa_focus_ideal.voltages[2],oa_focus_ideal.voltages[3],oa_focus_ideal.grid_z,oa_focus_ideal.exit_z
  else return end
  local instance=assert(simion.wb.instances[ion_instance],'OA ideal field requires its actual instance')
  ion_dvoltsx_gu,ion_dvoltsy_gu,ion_dvoltsz_gu=0,0,(b-a)/(zb-za)*instance.pa.dz_mm*instance.scale
end\n'''
    if ip_mr:
        adapter=resource('scalar_field_adapter.lua')
        composer=resource('generic_scalar_field.lua')
        program+='\nlocal ip_mr_scalar_adapter=(function()\n'+adapter+'\nend)()\n'
        program+='local ip_mr_scalar_module=(function()\n'+composer+'\nend)()\n'
        program+='local ip_mr_scalar=ip_mr_scalar_module.new(ip_mr_scalar_adapter,rf_consumer,'+lua_value(composer_bindings)+',rf_kernel)\n'
        if priority is not None:
            program+=_ip_mr_priority_program(priority,slot_domains)
        program+="function segment.efield_adjust()\n  local instance=assert(simion.wb.instances[ion_instance],'selected instance required')\n"
        program+='  ion_dvoltsx_gu,ion_dvoltsy_gu,ion_dvoltsz_gu=ip_mr_scalar(instance,ion_px_mm,ion_py_mm,ion_pz_mm,single_flight_instrument_time_us())\nend\n'
    if neutral_sampled:
        program += '\nlocal neutral_scalar_adapter=(function()\n'+resource('scalar_field_adapter.lua')+'\nend)()\n'
        program += 'local neutral_scalar_module=(function()\n'+resource('generic_scalar_field.lua')+'\nend)()\n'
        program += 'local neutral_scalar=neutral_scalar_module.new(neutral_scalar_adapter,rf_consumer,'+lua_value(composer_bindings)+')\n'
        program += "function segment.efield_adjust()\n  local instance=assert(simion.wb.instances[ion_instance],'selected instance required')\n"
        program += '  ion_dvoltsx_gu,ion_dvoltsy_gu,ion_dvoltsz_gu=neutral_scalar(instance,ion_px_mm,ion_py_mm,ion_pz_mm,single_flight_instrument_time_us())\nend\n'
    if scheduled:
        schedules=(list(document['drive']['ip_schedules'].values()) if 'ip_schedules' in document['drive']
                   else [document['drive']['ip_schedule']])
        if len(schedules) != 1 and (joint or plan['flight'].get('has_hs1')):
            raise ValueError('multiple IP schedules do not support HS1')
        edges=[]
        for schedule in schedules:
            baseline=schedule['baseline']; timing=schedule['native_timing']
            edges.extend([baseline['schedule'][key] for key in ('capture_end_us','transfer_end_us','lift_end_us','terminal_us')]+[timing['primary_quench_us'],timing['pulse_start_us']])
            program+='\nrf_step_cap_us=math.min(rf_step_cap_us,'+lua_value(1e6/baseline['electric']['rf_frequency_hz']/plan['flight']['rf_steps_per_period'])+')\n'
        edges=sorted(set(edges))
        if neutral_sampled:
            program+='local neutral_schedule_edges='+lua_value(edges)+'\n'
            program+='local neutral_original_tstep=segment.tstep_adjust\nfunction segment.tstep_adjust() neutral_original_tstep(); ion_time_step=oa_waveforms.cap_before_edges(single_flight_instrument_time_us(),ion_time_step,neutral_schedule_edges) end\n'
    if joint or plan['flight'].get('has_hs1'):
        options=plan['hs1']
        if set(options)!={'vendor_path','bath_path','outer_path','query_frame_id','numerics'}:
            raise ValueError('RF-IP HS1 requires exact frozen runtime inputs')
        numerics=options['numerics']
        if (set(numerics)!={'seed','hs1_steps_per_mfp'} or type(numerics['seed']) is not int or numerics['seed']<0
                or type(numerics['hs1_steps_per_mfp']) is not int or numerics['hs1_steps_per_mfp']<1):
            raise ValueError('RF-IP HS1 requires positive explicit integer seed and steps')
        for key in ('vendor_path','bath_path','outer_path'):
            if not isinstance(options[key],str) or not Path(options[key]).is_absolute() or not options[key].isascii():
                raise ValueError('RF-IP HS1 frozen input paths must be absolute')
        if hs1_gas is None or 'gas' in baseline:
            raise ValueError('HS1 requires an admitted gas view and current gas-free baseline')
        gas_view = dict(hs1_gas)
        config=dict(baseline={**baseline, 'gas': gas_view},numerics=numerics,
                    query_frame_id=options['query_frame_id'],schedule_edges_us=edges)
        # SIMION imports can overwrite existing segment callbacks. Preserve the
        # tracing callbacks before importing HS1, whose returned table retains
        # its own callbacks for the explicit lifecycle composition below.
        # https://simion.com/info/merging_segments.html (SIMION 8.1+, 2026-11-15)
        program+='\nlocal joint_saved_segments={initialize=segment.initialize,tstep_adjust=segment.tstep_adjust,other_actions=segment.other_actions,terminate=segment.terminate}\n'
        program+='local joint_hs=simion.import('+lua_value(options['vendor_path'])+')\n'
        program+='segment.initialize=joint_saved_segments.initialize;segment.tstep_adjust=joint_saved_segments.tstep_adjust;segment.other_actions=joint_saved_segments.other_actions;segment.terminate=joint_saved_segments.terminate\n'
        program+='local joint_bath=assert(loadfile('+lua_value(options['bath_path'])+'))()\n'
        program+='local joint_outer=assert(loadfile('+lua_value(options['outer_path'])+'))()\n'
        program+='local joint_selector=(function()\n'+resource('rf_ip_gas_selection.lua')+'\nend)().new(joint_bath,joint_outer)\n'
        program+='local joint_binder=(function()\n'+resource('collision_hs1_gas.lua')+'\nend)()\n'
        program+='local joint_hs1=(function()\n'+resource('rf_ip_tracing_hs1.lua')+'\nend)()\n'
        program+='joint_hs1.install(joint_hs,joint_selector,joint_binder,'+lua_value(config)+',single_flight_instrument_time_us,single_flight_canonical_particle_id,oa_waveforms)\n'
    if oa and document['drive'].get('pulse',{}).get('mode')=='timed':
        pulse=document['drive']['pulse']
        program+='\nlocal oa_step_pulse=oa_pulse_hook.compile_physical{voltage_waveforms=oa_waveforms,pulse_mode=function() return 1 end,pulse_time_us='+lua_value(pulse['time_us'])+',pulse_width_us='+lua_value(pulse['width_us'])+'}\n'
        program+='local oa_original_tstep=segment.tstep_adjust\nfunction segment.tstep_adjust() oa_original_tstep();ion_time_step=oa_step_pulse.cap_timestep_at(single_flight_instrument_time_us(),ion_time_step) end\n'
    definitions=plan['observations']['plane_observations']
    if definitions and focus is None:
        program=_instrument_plane_observations(program,definitions,geometry,
            consumed_plane_events=plan['propagation']['consumed_plane_events'],particle_ids=ids,
            start_times_us=[r['instrument_time_us'] for r in plan['rows']],propagation_stop=plan['propagation']['stop'])
        if plan['propagation']['stop'] is not None:
            marker='  if cut then\n'
            if program.count(marker)!=1:raise ValueError('RF cut terminal hook differs')
            program=program.replace(marker,marker+"    rf_emit_current('terminal','accepted_cut')\n",1)
    if ip_mr and definitions:program=_stage_rf_plane_observations(program)
    if focus is not None:
        if (not isinstance(focus, dict) or set(focus) != {'planes', 'exit_id', 'focus_id', 'testplane_path'}
                or not isinstance(focus['testplane_path'], str) or not Path(focus['testplane_path']).is_absolute()):
            raise ValueError('focus runtime requires frozen TestPlane and derived planes')
        observer_spec = {key: focus[key] for key in ('planes', 'exit_id', 'focus_id')}
        program += '\nlocal oa_focus_module=(function()\n'+resource('oa_focus_observer.lua')+'\nend)()\n'
        program += 'local oa_focus_testplane=simion.import('+lua_value(focus['testplane_path'])+')\n'
        program += 'local oa_focus=oa_focus_module.new('+lua_value(observer_spec)+',oa_focus_testplane,single_flight_instrument_time_us,single_flight_canonical_particle_id,single_flight_write_trace)\n'
        for callback in ('initialize','tstep_adjust','other_actions','terminate'):
            program += 'local oa_focus_previous_'+callback+'=segment.'+callback+'\n'
            if callback in ('initialize','tstep_adjust'):
                program += 'function segment.'+callback+'() oa_focus_previous_'+callback+'();oa_focus.'+callback+'() end\n'
            else:
                program += 'function segment.'+callback+'() oa_focus.'+callback+'();oa_focus_previous_'+callback+'() end\n'
    if geometry.get('role') in {'simion_neutral_world_collision_geometry','simion_neutral_multi_domain_collision_geometry'}:
        if geometry.get('role')=='simion_neutral_multi_domain_collision_geometry':
            grid=scalar_bindings['grid'];domain=dict(minimum_mm=grid['origin_mm'],maximum_mm=[grid['origin_mm'][i]+(grid['dimensions'][i]-1)*grid['pitch_mm'][i] for i in range(3)])
        else: domain = geometry['domain']
        program += '\nlocal static_world_min=' + lua_value(domain['minimum_mm']) + '\n'
        program += 'local static_world_max=' + lua_value(domain['maximum_mm']) + '\n'
        program += "local function require_static_world_coverage()\n"
        program += "  local position={ion_px_mm,ion_py_mm,ion_pz_mm}\n"
        valid_slots=' or '.join('ion_instance=='+str(i) for i in range(1,len(names)+1)) if neutral_sampled else 'ion_instance==1'
        program += "  local valid=" + valid_slots + "\n"
        program += "  for i=1,3 do valid=valid and position[i]>=static_world_min[i] and position[i]<=static_world_max[i] end\n"
        program += "  if not valid then error(string.format('STATIC_WORLD_FIELD_COVERAGE_MISSING particle=%.0f time_us=%.17g x_mm=%.17g y_mm=%.17g z_mm=%.17g slot=%s',single_flight_canonical_particle_id(),single_flight_instrument_time_us(),position[1],position[2],position[3],tostring(ion_instance))) end\nend\n"
        for callback in ('initialize', 'other_actions', 'terminate'):
            program += 'local static_world_original_' + callback + '=segment.' + callback + '\n'
            program += 'function segment.' + callback + '() require_static_world_coverage(); return static_world_original_' + callback + '() end\n'
    metadata=dict(tracing_kind=plan['flight']['tracing_kind'],plane_observations=copy.deepcopy(definitions) if definitions else None,
        consumed_plane_events=copy.deepcopy(plan['propagation']['consumed_plane_events']),propagation_stop=copy.deepcopy(plan['propagation']['stop']),
        source_clock=dict(original_birth_times_us=[r['particle_birth_time_us'] for r in plan['rows']],
            absolute_deadlines_us=[plan['absolute_deadlines_us_by_particle_id'][pid] for pid in ids]))
    if ip_mr:metadata['collision_priority_applied']=priority is not None
    if static_world:
        metadata['static_operating_voltages']=sorted(
            (dict(electrode_id=row['native_targets'][0]['electrode_id'],voltage_v=row['voltage_v'])
             for row in document['native_drive_rows']), key=lambda row:row['electrode_id'])
    if oa:metadata.update(component_kind='orthogonal_accelerator',field_domain_coupling='independent_component_domains',native_state_wire_format='legacy_shared_RF_NATIVE_STATE_V1')
    return dict(program=program,build_metadata=metadata,carriers=assets,response_fields=[],
        immutable_input_records=([] if neutral_sampled else [record for row in assets.values() for record in [row['carrier_record'],row['witness_record'], *([row['surface_record']] if 'surface_record' in row else []), *([row['state_record']] if 'state_record' in row else [])]]
            if static_world else [record for row in assets.values() for record in [*row['family_records'],row['witness_record'], *([row['state_record']] if 'state_record' in row else [])]])+(scalar_records if ip_mr or neutral_sampled else []),flight=plan['flight'])
