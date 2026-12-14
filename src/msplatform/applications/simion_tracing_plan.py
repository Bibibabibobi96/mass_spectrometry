"""Admit original births onto an application-owned SIMION tracing plan."""
from __future__ import annotations

import copy
import json
import math
from pathlib import Path
from typing import Callable, Mapping

from msplatform.particle_release.birth_admission import _validate_birth_source
from msplatform.contracts.clock import ClockIdentity, require_same_clock
from msplatform.contracts.particle_physics import kinetic_energy_ev
from msplatform.contracts.particle_state import validate_component_particle_state_rows
from msplatform.contracts.rigid_transform import PhaseSpaceState, RigidTransform, relative_transform

from msplatform.adapters.simion.prepared_model import require_prepared_model, model_geometry
from msplatform.particle_release.source_rows import _project_source_states, project_source_states
from msplatform.adapters.simion.tracing_program import validate_native_flight, validate_propagation_stop

def _require_admission(callback, label):
    if not callable(callback):
        raise ValueError(label + " requires its explicit application admission callback")
    return callback


def _birth_states(packet, geometry, *, recorded_birth_snapshot=None):
    rows, mother, clock = _validate_birth_source(packet, recorded_birth_snapshot=recorded_birth_snapshot)
    plan = geometry['composition_plan']
    poses = {row['instance_id']:RigidTransform.from_contract(row['transform']) for row in plan['composition']['instances']}
    projected = []
    for row in rows:
        instance = row['source_component_id']
        if instance not in plan['scope']['instance_ids'] or instance not in poses:
            raise ValueError('birth source component is not bound to selected geometry')
        interface = plan['components'][instance]
        if row['frame_id'] != interface['local_frame_id']:
            raise ValueError('birth state frame differs from its real provider local frame')
        target = geometry['native_frame_id']
        pose = poses[instance]
        if target != plan['assembly_frame_id']:
            anchors = [key for key in plan['scope']['instance_ids']
                       if plan['components'][key]['local_frame_id'] == target and key in poses]
            if len(anchors) != 1:
                raise ValueError('native tracing frame has missing or ambiguous selected anchor')
            pose = relative_transform(pose, poses[anchors[0]])
        if pose.to_frame_id != target:
            # The compiled native frame is explicit; do not guess another
            # transform when the source pose does not reach that frame.
            raise ValueError('birth pose does not directly target the native tracing frame')
        state = pose.transform_state(PhaseSpaceState(row['frame_id'],
            tuple(row['position_'+a+'_mm'] for a in 'xyz'),
            tuple(row['velocity_'+a+'_m_s'] for a in 'xyz'), row['instrument_time_us']))
        item = copy.deepcopy(row)
        item['frame_id'] = state.frame_id
        item.update({'position_'+a+'_mm':value for a,value in zip('xyz',state.position_mm,strict=True)})
        item.update({'velocity_'+a+'_m_s':value for a,value in zip('xyz',state.velocity_m_s,strict=True)})
        item['kinetic_energy_eV'] = kinetic_energy_ev(item['mass_amu'],*state.velocity_m_s)
        projected.append(item)
    validate_component_particle_state_rows(projected)
    return projected, mother, clock


def _native_birth_rows_and_species(particles):
    source_rows = particles.get('rows', []) if isinstance(particles, Mapping) else []
    if any(type(row.get('particle_id')) is not int or not 0 < row['particle_id'] <= 2**31 - 1 for row in source_rows):
        raise ValueError('SIMION Lua numeric log ABI requires particle IDs in 1..2147483647')
    if not source_rows:
        return source_rows, None
    from msplatform.particle_release.authoring import resolved_birth_species
    species = resolved_birth_species(particles)
    if any(row['species_kind'] == 'electron' for row in species):
        raise ValueError('SIMION native electron tracing is not yet validated')
    return source_rows, species


def _native_birth_deadlines(rows, mother, policy):
    if not isinstance(policy, Mapping) or set(policy) not in ({'maximum_particle_age_us'}, {'absolute_instrument_end_us'}):
        raise ValueError('tracing end_policy must select exactly one absolute-clock rule')
    value = next(iter(policy.values()))
    if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
        raise ValueError('tracing end policy must be finite and positive')
    deadlines = {pid: (record['particle_birth_time_us'] + value if 'maximum_particle_age_us' in policy else value)
                 for pid, record in mother.records.items()}
    if any(not math.isfinite(end) for end in deadlines.values()):
        raise ValueError('tracing absolute deadline is nonfinite')
    if any(deadlines[row['particle_id']] <= row['instrument_time_us'] for row in rows):
        raise ValueError('tracing absolute deadline is not later than each actual start')
    return deadlines, max((deadlines[row['particle_id']] - row['instrument_time_us'] for row in rows), default=value)


def plan_assembly_pulse_trace(*, particles, geometry, drive, clock_records, propagation, observations, numerics):
    """Plan one complete original-birth flight on the frozen Assembly clock."""
    _, species = _native_birth_rows_and_species(particles)
    pulse = drive.get('pulse')
    steady = pulse is None
    if not species or (steady and any(group['kind'] != 'static' for groups in drive['groups'].values()
                                      for group in groups.values())) or (not steady and pulse['mode'] != 'timed'):
        raise ValueError('Assembly trace requires original births and a steady drive or a timed pulse')
    if (propagation['scope'] != 'continuous_assembly' or propagation['stop'] is not None
            or propagation['consumed_plane_events']):
        raise ValueError('Assembly pulse trace requires continuous original births without relaunch')
    pilot = observations.get('assembly_pulse_pilot')
    expected = {'plane_observations', 'observation_times_us'}
    if pilot is not None:
        if steady:
            raise ValueError('A steady Assembly drive does not have a pulse pilot')
        expected.add('assembly_pulse_pilot')
        from msplatform.contracts.pulse import field_reference_drive
        if set(pilot) != {'candidate_times_us', 'width_us'} or observations['plane_observations'] or observations['observation_times_us'] != pilot['candidate_times_us']:
            raise ValueError('Assembly held-OFF pilot must record only its explicit candidate times')
        field_reference_drive({'pulse': dict(mode='discover', **pilot)})
    if set(observations) != expected:
        raise ValueError('Assembly pulse trace requires explicit recording without field interventions')
    rows, mother, source_clock = _birth_states(particles, geometry)
    if any(row['source_component_id'] != geometry['birth_instance_id'] for row in rows):
        raise ValueError('Assembly pulse trace requires original births from the selected accelerator')
    clock = ClockIdentity(drive['clock']['clock_epoch_id'], drive['clock']['authority_sha256'])
    require_same_clock(source_clock, clock)
    native, provenance = project_source_states(rows, mother=mother, clock=clock, state_kind='source_birth',
        clock_records=clock_records)
    deadlines, horizon = _native_birth_deadlines(rows, mother, propagation['end_policy'])
    flight_input = dict(numerics, maximum_flight_us=horizon,
                        pulse={'mode': 'held_off'} if steady or pilot is not None else pulse)
    if observations['observation_times_us']:
        flight_input['observation_times_us'] = observations['observation_times_us']
    flight = validate_native_flight(flight_input, requires_rf=False)
    detector = geometry.get('detector_instance')
    if detector is None and any(row.get('schema_version') == 2 for row in observations['plane_observations']):
        raise ValueError('detector observation requires its native instance')
    flight.update(tracing_kind='assembly_pulse', detector_instance=detector)
    if pilot is not None:
        flight['actual_observation_endpoints'] = True
    return dict(rows=rows, native_source_rows=native, source_provenance=provenance, species=species,
        absolute_deadlines_us_by_particle_id=deadlines, flight=flight, observations=copy.deepcopy(observations),
        numerics=numerics, unit_size=None, expected_operation_ids=('build_tracing_iob', 'verify_tracing_iob', 'fly'),
        operation_dependencies={'verify_tracing_iob': ['build_tracing_iob'], 'fly': ['verify_tracing_iob']})


def _split_tracing_contract(geometry: Mapping, propagation: Mapping, observations: Mapping) -> int:
    """Require continuous original-birth split tracing and its actual detector disk."""
    if (not isinstance(propagation, Mapping) or propagation.get('scope') != 'continuous_assembly'
            or propagation.get('stop') is not None or propagation.get('consumed_plane_events') != []):
        raise ValueError('split OA鈥揟OF requires one original-birth continuous flight without relaunch')
    face = geometry['detector_active_face']
    definitions = observations.get('plane_observations') if isinstance(observations, Mapping) else None
    selected = [item for item in definitions or [] if isinstance(item, Mapping) and item.get('schema_version') == 2
                and item.get('source_instance_id') == face['instance_id'] and item.get('surface_id') == face['surface_id']]
    if len(selected) != 1 or len(definitions) != 1:
        raise ValueError('split OA鈥揟OF requires exactly one observation of its actual detector active face')
    detector = [row for row in geometry['downstream_pa_instances'] if row.get('role') == 'detector']
    if len(detector) != 1 or type(detector[0].get('workbench_index')) is not int or detector[0]['workbench_index'] < 1:
        raise ValueError('split OA鈥揟OF requires one explicit detector native workbench instance')
    return detector[0]['workbench_index']


def _validate_split_birth_instance(geometry, rows):
    selected = set(geometry['electrode_bindings'])
    downstream = {edge['downstream']['instance_id'] for edge in geometry['composition_plan']['composition']['connections']
                  if edge['upstream']['instance_id'] in selected and edge['downstream']['instance_id'] in selected}
    first = selected - downstream
    if len(first) != 1 or any(row['source_component_id'] not in first for row in rows):
        raise ValueError('split births must originate in the declared first component')


def _guard_complete_tof_flight(geometry, propagation):
    """Keep complete TOF instruments on one original-birth continuous flight."""
    if geometry.get('role') == 'simion_split_oa_tof_geometry' and (not isinstance(propagation, Mapping)
                         or propagation.get('scope') != 'continuous_assembly'):
        raise ValueError('complete OA鈥揟OF requires original births and continuous assembly propagation')


def compile_focus_observation_planes(model, *, particles, propagation, observations, numerics, focus_plane_facts):
    """Validate the scientific cohort without creating a native runtime plan."""
    if focus_plane_facts is None:
        raise ValueError('scientific focus compilation requires OA focus plane facts')
    return _plan_tracing_execution(model, particles=particles, clock_records=None,
        propagation=propagation, observations=observations, numerics=numerics,
        _focus_plane_facts=focus_plane_facts)


def plan_tracing_execution(model, **options):
    """Plan a complete executable cohort with real runtime bindings."""
    if {'_focus_plane_facts', '_recorded_birth_snapshot', '_require_clock_records'} & options.keys():
        raise TypeError('Use scientific focus compilation, not a relaxed execution plan')
    return _plan_tracing_execution(model, _require_clock_records=True, **options)


def _plan_tracing_execution(model, *, particles, clock_records: Mapping | None, propagation: Mapping,
                            observations: Mapping, numerics: Mapping, unit_size=None, batch_counts=(),
                            reused_unit_keys=(), field_manifest_record=None, field_product_id=None, birth_source_authority=None, hs1_request=None, ip_mr_field_reference=None, neutral_sampled_field_reference=None, focus_testplane_record=None,
                            birth_authority_validator: Callable[..., dict] | None = None,
                            discovery_resolver: Callable[..., dict] | None = None,
                            neutral_field_admission: Callable[..., dict] | None = None,
                            ip_mr_field_admission: Callable[..., dict] | None = None,
                            rf_ip_hs1_admission: Callable[..., dict] | None = None,
                            ip_mr_hs1_admission: Callable[..., dict] | None = None,
                            neutral_ip_hs1_admission: Callable[..., dict] | None = None,
                            focus_authority_validator: Callable[..., dict] | None = None, _focus_plane_facts=None,
                            _recorded_birth_snapshot=None, _require_clock_records=False) -> dict | list | None:
    """Validate the complete cohort and an explicit ordinal unit partition.

    The shared dispatcher controls real concurrency; units fix replay boundaries. Handoff producer
    references are verified by the execution action, not self-certified here.
    With no clock files, only private scientific checks run and no execution plan is returned.
    """
    document = require_prepared_model(model)
    raw_geometry = model_geometry(model).frontend_geometry
    _guard_complete_tof_flight(raw_geometry, propagation)
    if not isinstance(propagation, Mapping) or propagation.get('scope') == 'state_relaunch':
        raise ValueError('cross-component state relaunch is retired; use original births in one continuous assembly')
    source_rows, species_registry = _native_birth_rows_and_species(particles)
    split = raw_geometry.get('role') == 'simion_split_oa_tof_geometry'
    detector_instance = _split_tracing_contract(raw_geometry, propagation, observations) if split else None
    ip_mr = raw_geometry.get('role') == 'simion_ip_mr_complete_geometry'
    joint_ip = raw_geometry.get('role') == 'simion_rf_ip_geometry'
    static_world = raw_geometry.get('role') in {'simion_neutral_world_collision_geometry', 'simion_neutral_multi_domain_collision_geometry'}
    neutral_sampled = neutral_sampled_field_reference is not None
    if raw_geometry.get('role') == 'simion_neutral_multi_domain_collision_geometry' and not neutral_sampled:
        raise ValueError('multi-domain tracing requires its published sampled FieldBundle')
    if neutral_sampled and not static_world:
        raise ValueError('neutral sampled field requires its world collision geometry')
    if ip_mr and ip_mr_field_reference is None:
        raise ValueError('IP–MR tracing requires a published common-field binding')
    if _require_clock_records and clock_records is None:
        raise ValueError('canonical source requires both original clock records')
    if neutral_sampled:
        neutral_admission = _require_admission(neutral_field_admission, 'neutral field')(neutral_sampled_field_reference)
        if require_prepared_model(neutral_admission['model']) != document:
            raise ValueError('neutral sampled field and model differ')
        if field_manifest_record is not None and any(str(field_manifest_record[k]).lower() != str(neutral_admission['source'].reference['manifest'][k]).lower() for k in ('bytes', 'sha256')):
            raise ValueError('neutral sampled field manifest differs')
    if ip_mr:
        admission = _require_admission(ip_mr_field_admission, 'IP-MR field')(ip_mr_field_reference)
        if require_prepared_model(admission['model'])['model_identity_sha256'] != document['model_identity_sha256']:
            raise ValueError('IP鈥揗R field and tracing model identities differ')
        if field_manifest_record is not None and any(
                str(field_manifest_record[k]).lower() != str(admission['source'].reference['manifest'][k]).lower()
                for k in ('bytes', 'sha256')):
            raise ValueError('IP鈥揗R tracing field manifest differs')
        field_manifest_record = admission['source'].reference['manifest']
        hs1 = _require_admission(ip_mr_hs1_admission, 'IP-MR HS1')(model, hs1_request, common_world_domain=admission['world_domain'],
                                 common_world_frame_id=admission['world_frame_id'])
    elif ip_mr_field_reference is not None:
        raise ValueError('IP鈥揗R field reference requires IP鈥揗R geometry')
    independent_component = raw_geometry.get('role') in {'simion_independent_rf_geometry','simion_independent_oa_geometry'} or joint_ip or ip_mr or static_world
    neutral_hs1 = neutral_sampled and hs1_request is not None
    if neutral_hs1 and raw_geometry.get('role') == 'simion_neutral_multi_domain_collision_geometry':
        raise ValueError('multi-domain neutral HS1 is not yet supported')
    if neutral_hs1:
        if not any(row['kind'] == 'ip_schedule' for row in document['native_drive_rows']):
            raise ValueError('neutral HS1 requires one canonical IP schedule')
        hs1 = _require_admission(neutral_ip_hs1_admission, 'neutral IP HS1')(model, hs1_request, basis=neutral_admission['basis'])
    if joint_ip:
        hs1 = _require_admission(rf_ip_hs1_admission, 'RF-IP HS1')(model, hs1_request)
    elif not ip_mr and not neutral_hs1 and hs1_request is not None:
        raise ValueError('HS1 request is supported only for joint IP tracing')
    geometry = (dict(raw_geometry,native_frame_id=document['native_frame_id']) if independent_component else
                model_geometry(model,downstream_drive=True).frontend_geometry)
    if not independent_component and geometry.get('role') != 'simion_split_oa_tof_geometry':
        raise ValueError('assembly tracing requires independently resolved OA and TOF')
    if static_world:
        if propagation.get('scope') != 'continuous_assembly':
            raise ValueError('static world tracing requires original births in one continuous assembly')
        geometry['composition_plan'] = copy.deepcopy(raw_geometry['source_snapshot']['composition_plan'])
    expected = {'schema_version','scope','end_policy','consumed_plane_events','stop'}
    publication = propagation.get('publication_contract') if isinstance(propagation, Mapping) else None
    focus_authority = observations.get('oa_focus_authority') if isinstance(observations, Mapping) else None
    focus = focus_authority is not None or _focus_plane_facts is not None
    if publication is not None:
        valid_publication = (publication == 'original_birth_si_v1' and (joint_ip or ip_mr)) or (publication == 'oa_focus_original_birth_si_v1' and focus and raw_geometry.get('role') == 'simion_independent_oa_geometry')
        if (not valid_publication or propagation.get('scope') != 'continuous_assembly' or propagation.get('stop') is not None
                or propagation.get('consumed_plane_events') != []):
            raise ValueError('SI publication requires one continuous original-birth cohort')
        expected.add('publication_contract')
    if independent_component:
        expected.add('dynamics')
        if not isinstance(propagation,Mapping) or propagation.get('dynamics') != dict(kinematics='nonrelativistic',collisions='hs1' if joint_ip or ip_mr or neutral_hs1 else 'none',space_charge='none'):
            raise ValueError('RF tracing requires explicit collision-free nonrelativistic external-field dynamics')
    if (not isinstance(propagation,Mapping) or set(propagation) != expected
            or type(propagation['schema_version']) is not int or propagation['schema_version'] != 1
            or propagation['scope'] not in {'continuous_assembly','segmented_upstream'}):
        raise ValueError('explicit supported tracing propagation policy required')
    if (not isinstance(observations,Mapping) or 'plane_observations' not in observations
            or set(observations)-{'plane_observations','observation_times_us','native_field_observation','field_intervention','pulse_discovery','oa_focus_authority','oa_focus_field_mode'} or not isinstance(observations['plane_observations'],list)):
        raise ValueError('tracing observations require the explicit existing plane definitions')
    if publication is not None and not focus and observations['plane_observations'] != []:
        raise ValueError('SI publication currently requires explicit empty plane observations')
    if 'field_intervention' in observations:
        from msplatform.contracts.field_intervention import _case
        case = observations['field_intervention']
        if not split or not isinstance(case, Mapping) or set(case) != {'id', 'selector'}:
            raise ValueError('field intervention requires an explicit split OA鈥揟OF case')
        _case(case)
    definitions = copy.deepcopy(observations['plane_observations'])
    focus_field_mode=observations.get('oa_focus_field_mode')
    if focus_field_mode is not None and (not focus or not isinstance(focus_field_mode,str) or focus_field_mode not in {'native','zone1_ideal','zone2_ideal','full_ideal'}):
        raise ValueError('OA focus field mode requires an authorized focus and one declared mode')
    focus_runtime = None
    if focus:
        if publication != 'oa_focus_original_birth_si_v1' or not source_rows:
            raise ValueError('OA focus requires explicit original births and internally derived planes')
        if _focus_plane_facts is None:
            from msplatform.io.file_identity import guarded_file_identity
            from msplatform.io.manifest_records import verify_record
            from contextlib import ExitStack
            with ExitStack() as stack:
                documents=[]
                for key in ('campaign','component_contract'):
                    record=focus_authority[key]
                    verify_record('OA focus '+key,record)
                    stack.enter_context(guarded_file_identity(record['path'],expected_bytes=record['bytes'],expected_sha256=record['sha256']))
                    documents.append(json.loads(Path(record['path']).read_text(encoding='utf-8-sig')))
                validator = _require_admission(focus_authority_validator, 'OA focus authority')
                validator(focus_authority,campaign=documents[0],component_contract=documents[1],model_document=document)
            if not isinstance(focus_testplane_record,Mapping):
                raise ValueError('OA focus requires a frozen SIMION TestPlane record')
            verify_record('OA focus TestPlane',dict(focus_testplane_record))
        elif focus_authority is not None or focus_testplane_record is not None:
            raise ValueError('scientific focus plane facts are not executable authority')
        focus_facts=focus_authority if _focus_plane_facts is None else _focus_plane_facts
        component=focus_facts['component_id']
        composition=geometry['composition_plan']['composition']
        poses=[row['transform'] for row in composition['instances'] if row['instance_id']==component]
        if len(poses)!=1 or any(row['source_component_id']!=component for row in source_rows):
            raise ValueError('OA focus source and actual placement differ')
        pose=poses[0];rotation=pose['rotation'];translation=pose['translation_mm']
        normal=[-rotation[i][2] for i in range(3)]
        planes=[]
        for name,key in (('oa_focus_exit','exit_z_mm'),('oa_focus_plane','focus_z_mm')):
            center=[translation[i]+rotation[i][2]*focus_facts[key] for i in range(3)]
            planes.append(dict(observation_id=name,center_mm=center,normal=normal))
        focus_runtime=dict(planes=planes,exit_id='oa_focus_exit',focus_id='oa_focus_plane')
        derived=[dict(schema_version=1,observation_id=p['observation_id'],source_instance_id=component,port_id=p['observation_id'],max_records=1) for p in planes]
        if definitions and definitions != derived:
            raise ValueError('OA focus plane definitions differ from the frozen authority')
        definitions=derived
    elif focus_testplane_record is not None:
        raise ValueError('TestPlane record requires OA focus authority')
    validate_propagation_stop(propagation['stop'], definitions)
    if (propagation['scope']=='segmented_upstream') != (propagation['stop'] is not None):
        raise ValueError('only explicit segmented upstream propagation may request a cut stop')
    clock = ClockIdentity(document['drive']['clock']['clock_epoch_id'],document['drive']['clock']['authority_sha256'])
    consumed = propagation['consumed_plane_events']
    rows,mother,source_clock = _birth_states(particles,geometry,recorded_birth_snapshot=_recorded_birth_snapshot)
    if split:
        _validate_split_birth_instance(raw_geometry, rows)
    if static_world:
        if raw_geometry.get('role') == 'simion_neutral_multi_domain_collision_geometry':
            grid = neutral_admission['basis']['grid']
            domain = dict(minimum_mm=grid['origin_mm'], maximum_mm=[
                grid['origin_mm'][i] + (grid['dimensions'][i] - 1) * grid['pitch_mm'][i]
                for i in range(3)])
        else:
            domain = raw_geometry['domain']
        for row in rows:
            if any(not domain['minimum_mm'][i] <= row['position_'+axis+'_mm'] <= domain['maximum_mm'][i]
                   for i, axis in enumerate('xyz')):
                raise ValueError('static world birth is outside the explicit field domain')
    require_same_clock(source_clock,clock)
    native,provenance = _project_source_states(rows,mother=mother,clock=clock,state_kind='source_birth',
        clock_records=clock_records,consumed_plane_events=consumed)
    if publication is not None:
        ids = [row['particle_id'] for row in rows]
        if (not ids or provenance.get('mother_particle_ids') != ids
                or provenance.get('execution_particle_ids') != ids
                or [row.get('particle_id') for row in provenance.get('mother_records', [])] != ids
                or any(row['instrument_time_us'] != row['particle_birth_time_us'] for row in rows)):
            raise ValueError('SI publication requires the complete original-birth mother')
    if particles.get('role') == 'canonical_recorded_birth_realization':
        provenance['recorded_birth_source'] = copy.deepcopy(particles['recorded_source'])
    if birth_source_authority is not None:
        provenance['birth_source_authority'] = _require_admission(birth_authority_validator, 'recorded birth')(birth_source_authority, particles)
    deadlines, horizon = _native_birth_deadlines(rows, mother, propagation['end_policy'])
    has_ip_schedule = any(row['kind']=='ip_schedule' for row in document['native_drive_rows'])
    if static_world and has_ip_schedule and not neutral_sampled:
        raise ValueError('scheduled neutral model requires published sampled field')
    rf = any(row['kind']=='rf' for row in document['native_drive_rows']) or has_ip_schedule
    keys = {'maximum_step_us','trajectory_quality',*({'rf_steps_per_period'} if rf else set())}
    if independent_component and isinstance(numerics,Mapping) and 'grouped' in numerics:
        keys.add('grouped')
    if not isinstance(numerics,Mapping) or set(numerics) != keys:
        raise ValueError('tracing numerics must not contain source, drive or field-solve controls')
    flight_input = dict(numerics,maximum_flight_us=horizon)
    if not independent_component:
        flight_input['pulse'] = copy.deepcopy(document['drive']['pulse'])
    discovery = observations.get('pulse_discovery')
    discovery_resolution = None
    if discovery is not None:
        from msplatform.adapters.simion.tracing_program import discovery_pilot_pulse
        if not isinstance(discovery, Mapping) or not split:
            raise ValueError('pulse discovery requires the split OA鈥揟OF geometry')
        if discovery.get('phase') == 'discovery':
            flight_input['pulse'] = discovery_pilot_pulse(discovery, document['drive']['pulse'])
            if observations.get('observation_times_us') != discovery['author']['candidate_times_us']:
                raise ValueError('discovery pilot must observe each explicit candidate time')
        else:
            if field_manifest_record is None:
                raise ValueError('selected discovery requires the bound field manifest identity')
            discovery_resolution = _require_admission(discovery_resolver, 'discovery pilot')(discovery, model,
                field_manifest_record=field_manifest_record, field_product_id=field_product_id, provenance=provenance)
            flight_input['pulse'] = discovery_resolution['effective_pulse']
    if 'observation_times_us' in observations:
        flight_input['observation_times_us'] = copy.deepcopy(observations['observation_times_us'])
    if independent_component:
        from msplatform.adapters.simion.rf_tracing_program import validate_rf_flight
        flight = validate_rf_flight(flight_input,requires_rf=rf)
        if raw_geometry['role']=='simion_independent_oa_geometry':flight['tracing_kind']='independent_oa'
        if static_world:flight['tracing_kind']='neutral_sampled' if neutral_sampled else 'static_world'
        if static_world and has_ip_schedule:flight['has_ip_schedule']=True
        if neutral_hs1:flight['has_hs1']=True
        if joint_ip: flight['tracing_kind']='rf_ip'
        if publication is not None: flight['original_birth_si'] = True
        if focus_runtime is not None: flight['oa_focus_runtime'] = focus_runtime
        if focus_field_mode is not None: flight['oa_focus_field_mode'] = focus_field_mode
        if ip_mr: flight['tracing_kind']='ip_mr'
    else:
        flight = validate_native_flight(flight_input,requires_rf=rf)
        if split:
            flight.update(tracing_kind='split_oa_tof', detector_instance=detector_instance)
    if 'native_field_observation' in observations:
        if independent_component or not rows:
            raise ValueError('native field observation requires a nonempty original-birth assembly flight')
        from msplatform.adapters.simion.tracing_program import validate_native_field_observation
        rf_instances = tuple(name for name in geometry['electrode_bindings'] if name != geometry['oa_instance_id'])
        spec = validate_native_field_observation(observations['native_field_observation'],
            particle_ids=provenance['mother_particle_ids'],source_instances=rf_instances,
            domain_ids=[*geometry['numerical_domains'],'flight_tube','reflectron','detector'],clock_epoch_id=clock.clock_epoch_id,flight=flight)
        if any(row['source_component_id'] != spec['source_instance_id'] for row in rows):
            raise ValueError('native field observation source differs from the original births')
    if _focus_plane_facts is not None:
        return focus_runtime['planes']
    result = dict(source_realization=copy.deepcopy(particles),
        schema_version=1,role='simion_tracing_plan',model_identity_sha256=document['model_identity_sha256'],
        execution_profile='explicit_one_complete_cohort_unit_v1' if unit_size is None and not batch_counts else 'explicit_fixed_ordinal_tracing_units_v1',
        rows=rows,native_source_rows=native,source_provenance=provenance,
        absolute_deadlines_us_by_particle_id=deadlines,flight=flight,propagation=copy.deepcopy(dict(propagation)),
        observations=copy.deepcopy(dict(observations)),numerics=copy.deepcopy(dict(numerics)),
        native_requested=bool(rows))
    if species_registry is not None:
        result['species'] = species_registry
    if focus_runtime is not None:
        result['observations']['plane_observations'] = definitions
        result['focus_testplane_identity'] = {key:focus_testplane_record[key] for key in ('bytes','sha256')}
    if discovery_resolution is not None:
        result['discovery_resolution'] = discovery_resolution
        result['discovery_field_product_id'] = field_product_id
    if ip_mr and propagation['scope'] != 'continuous_assembly':
        raise ValueError('IP鈥揗R requires one continuous original-birth cohort')
    if neutral_sampled:
        result['scalar_field_basis'] = copy.deepcopy(neutral_admission['basis'])
        result['neutral_source_identity'] = {name: {key: record[key] for key in ('bytes', 'sha256')}
            for name, record in neutral_admission['code_records'].items()}
    if ip_mr:
        result['scalar_field_basis'] = copy.deepcopy(admission['basis'])
        result['collision_priority'] = copy.deepcopy(admission['priority'])
    if joint_ip or ip_mr or neutral_hs1:
        if any(type(row['particle_id']) is not int or row['particle_id'] < 1
               or hs1['identity']['numerics']['seed'] + row['particle_id'] - 1 > 2147483646 for row in rows):
            raise ValueError('RF-IP HS1 requires supported original integer particle seeds')
        if flight.get('grouped') != 0:
            raise ValueError('RF-IP HS1 requires sequential particle processing')
        result['hs1_identity'] = hs1['identity']
    from msplatform.adapters.simion.tracing_units import partition_tracing_units
    result.update(partition_tracing_units(result,unit_size=unit_size,batch_counts=batch_counts,reused_unit_keys=reused_unit_keys))
    result['field_manifest_identity'] = ({key:field_manifest_record[key] for key in ('bytes','sha256')}
                                         if field_manifest_record is not None else None)
    result['native_requested'] = bool(result['expected_operation_ids'])
    return result if clock_records is not None else None
