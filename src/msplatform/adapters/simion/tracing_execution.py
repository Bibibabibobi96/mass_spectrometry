"""SIMION tracing plans/actions on one verified fixed field; no field solving."""
from __future__ import annotations

import copy
import json
import math
import os
from pathlib import Path
from typing import Callable, Mapping

from msplatform.assembly.handoff import validate_birth_source as _validate_birth_source
from msplatform.contracts.clock import ClockIdentity, require_same_clock
from msplatform.contracts.particle_physics import kinetic_energy_ev
from msplatform.contracts.particle_state import validate_component_particle_state_rows
from msplatform.contracts.rigid_transform import PhaseSpaceState, RigidTransform, relative_transform
from msplatform.adapters.simion.model_types import NativeStagePlan

from msplatform.adapters.simion.prepared_model import require_prepared_model, model_geometry
from msplatform.adapters.simion.lua_serialization import lua_value
from msplatform.particle_release.source_rows import project_source_states
from msplatform.adapters.simion.particle_source_wire import render_restart_fly2
from msplatform.adapters.simion.tracing_program import validate_native_flight, validate_propagation_stop

def _require_admission(callback, label):
    if not callable(callback):
        raise ValueError(label + " requires its explicit application admission callback")
    return callback


def _birth_states(packet, geometry):
    rows, mother, clock = _validate_birth_source(packet)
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
    if not species or drive['pulse']['mode'] != 'timed':
        raise ValueError('Assembly pulse trace requires nonempty original births and a timed pulse')
    if (propagation['scope'] != 'continuous_assembly' or propagation['stop'] is not None
            or propagation['consumed_plane_events']):
        raise ValueError('Assembly pulse trace requires continuous original births without relaunch')
    if set(observations) != {'plane_observations', 'observation_times_us'}:
        raise ValueError('Assembly pulse trace requires explicit recording without field interventions')
    rows, mother, source_clock = _birth_states(particles, geometry)
    if any(row['source_component_id'] != geometry['birth_instance_id'] for row in rows):
        raise ValueError('Assembly pulse trace requires original births from the selected accelerator')
    clock = ClockIdentity(drive['clock']['clock_epoch_id'], drive['clock']['authority_sha256'])
    require_same_clock(source_clock, clock)
    native, provenance = project_source_states(rows, mother=mother, clock=clock, state_kind='source_birth',
        clock_records=clock_records)
    deadlines, horizon = _native_birth_deadlines(rows, mother, propagation['end_policy'])
    flight_input = dict(numerics, maximum_flight_us=horizon, pulse=drive['pulse'])
    if observations['observation_times_us']:
        flight_input['observation_times_us'] = observations['observation_times_us']
    flight = validate_native_flight(flight_input, requires_rf=False)
    flight.update(tracing_kind='assembly_pulse', detector_instance=geometry['detector_instance'])
    return dict(rows=rows, native_source_rows=native, source_provenance=provenance, species=species,
        absolute_deadlines_us_by_particle_id=deadlines, flight=flight, observations=copy.deepcopy(observations),
        expected_operation_ids=('export_background_collision_carrier', 'export_oa_collision_carrier', 'export_tof_collision_carrier',
                                'build_tracing_iob', 'verify_tracing_iob', 'fly'))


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
    plan = geometry.get('composition_plan', {})
    components = plan.get('components', {})
    scope = plan.get('scope', {}).get('instance_ids', ())
    complete_tof = geometry.get('role') == 'simion_split_oa_tof_geometry' or any(
        (components[instance].get('component_id') == 'single_reflection_oa_tof_mass_analyzer'
         or components[instance].get('project_id') == 'single_reflection_oa_tof_mass_analyzer')
        for instance in scope)
    if complete_tof and (not isinstance(propagation, Mapping)
                         or propagation.get('scope') != 'continuous_assembly'):
        raise ValueError('complete OA鈥揟OF requires original births and continuous assembly propagation')


def compile_focus_observation_planes(model, *, particles, clock_records, propagation, observations,
                                     numerics, focus_authority_validator):
    """Validate the scientific cohort without creating a native runtime plan."""
    return _plan_tracing_execution(model, particles=particles, clock_records=clock_records,
        propagation=propagation, observations=observations, numerics=numerics,
        focus_authority_validator=focus_authority_validator, scientific_focus_only=True)


def plan_tracing_execution(model, **options):
    """Plan a complete executable cohort with real runtime bindings."""
    if 'scientific_focus_only' in options:
        raise TypeError('Use scientific focus compilation, not a relaxed execution plan')
    return _plan_tracing_execution(model, **options)


def _plan_tracing_execution(model, *, particles, clock_records: Mapping, propagation: Mapping,
                            observations: Mapping, numerics: Mapping, unit_size=None,
                            reused_unit_keys=(), field_manifest_record=None, field_product_id=None, birth_source_authority=None, hs1_request=None, ip_mr_field_reference=None, neutral_sampled_field_reference=None, focus_testplane_record=None,
                            birth_authority_validator: Callable[..., dict] | None = None,
                            discovery_resolver: Callable[..., dict] | None = None,
                            neutral_field_admission: Callable[..., dict] | None = None,
                            ip_mr_field_admission: Callable[..., dict] | None = None,
                            rf_ip_hs1_admission: Callable[..., dict] | None = None,
                            ip_mr_hs1_admission: Callable[..., dict] | None = None,
                            neutral_ip_hs1_admission: Callable[..., dict] | None = None,
                            focus_authority_validator: Callable[..., dict] | None = None, scientific_focus_only=False) -> dict | list:
    """Validate the complete cohort and an explicit ordinal unit partition.

    The shared dispatcher controls real concurrency; units fix replay boundaries. Handoff producer
    references are verified by the execution action, not self-certified here.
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
    if neutral_sampled:
        if not static_world:
            raise ValueError('neutral sampled field requires its world collision geometry')
        neutral_admission = _require_admission(neutral_field_admission, 'neutral field')(neutral_sampled_field_reference)
        if require_prepared_model(neutral_admission['model']) != document:
            raise ValueError('neutral sampled field and model differ')
        if field_manifest_record is not None and any(str(field_manifest_record[k]).lower() != str(neutral_admission['source'].reference['manifest'][k]).lower() for k in ('bytes', 'sha256')):
            raise ValueError('neutral sampled field manifest differs')
    if ip_mr:
        if ip_mr_field_reference is None:
            raise ValueError('IP–MR tracing requires a published common-field binding')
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
    focus = focus_authority is not None
    if publication is not None:
        valid_publication = (publication == 'original_birth_si_v1' and joint_ip) or (publication == 'oa_focus_original_birth_si_v1' and focus and raw_geometry.get('role') == 'simion_independent_oa_geometry')
        if (not valid_publication or propagation.get('scope') != 'continuous_assembly' or propagation.get('stop') is not None
                or propagation.get('consumed_plane_events') != []):
            raise ValueError('RF鈥揑P SI publication requires one continuous original-birth cohort')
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
        raise ValueError('RF鈥揑P SI publication currently requires explicit empty plane observations')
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
        if not scientific_focus_only:
            if not isinstance(focus_testplane_record,Mapping):
                raise ValueError('OA focus requires a frozen SIMION TestPlane record')
            verify_record('OA focus TestPlane',dict(focus_testplane_record))
        component=focus_authority['component_id']
        composition=geometry['composition_plan']['composition']
        poses=[row['transform'] for row in composition['instances'] if row['instance_id']==component]
        if len(poses)!=1 or any(row['source_component_id']!=component for row in source_rows):
            raise ValueError('OA focus source and actual placement differ')
        pose=poses[0];rotation=pose['rotation'];translation=pose['translation_mm']
        normal=[-rotation[i][2] for i in range(3)]
        planes=[]
        for name,key in (('oa_focus_exit','exit_z_mm'),('oa_focus_plane','focus_z_mm')):
            center=[translation[i]+rotation[i][2]*focus_authority[key] for i in range(3)]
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
    rows,mother,source_clock = _birth_states(particles,geometry)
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
    native,provenance = project_source_states(rows,mother=mother,clock=clock,state_kind='source_birth',
        clock_records=clock_records,consumed_plane_events=consumed)
    if publication is not None:
        ids = [row['particle_id'] for row in rows]
        if (not ids or provenance.get('mother_particle_ids') != ids
                or provenance.get('execution_particle_ids') != ids
                or [row.get('particle_id') for row in provenance.get('mother_records', [])] != ids
                or any(row['instrument_time_us'] != row['particle_birth_time_us'] for row in rows)):
            raise ValueError('RF鈥揑P SI publication requires the complete original-birth mother')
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
    if scientific_focus_only:
        if focus_runtime is None:
            raise ValueError('scientific focus compilation requires OA focus authority')
        return focus_runtime['planes']
    result = dict(source_realization=copy.deepcopy(particles),
        schema_version=1,role='simion_tracing_plan',model_identity_sha256=document['model_identity_sha256'],
        execution_profile='explicit_one_complete_cohort_unit_v1' if unit_size is None else 'explicit_fixed_ordinal_tracing_units_v1',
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
    result.update(partition_tracing_units(result,unit_size=unit_size,reused_unit_keys=reused_unit_keys))
    result['field_manifest_identity'] = ({key:field_manifest_record[key] for key in ('bytes','sha256')}
                                         if field_manifest_record is not None else None)
    result['native_requested'] = bool(result['expected_operation_ids'])
    return result


def plan_tracing_workbench(compiled, *, field_design, components_resolved, carriers,
                             response_fields, field_workbench_record, run_directory,
                             program, native_source_rows, native_path_resource, ip_mr_admission=None, neutral_admission=None, program_metadata=None, world_projection=None, canonical_run_directory=None, field_facts=None,
                             canonical_neutral_layout=None) -> NativeStagePlan:
    """Reuse the sole full solved-slot projection, changing only control transport.

    The verified structural seed supplies private bootstrap slots; published
    field records remain protected inputs and supply every solved carrier.
    """
    if world_projection is not None:
        from msplatform.adapters.simion.native_plans import plan_split_scalar_world_tracing
        return plan_split_scalar_world_tracing(world_projection, world_iob_record=field_workbench_record,
            program=program, native_source_rows=native_source_rows, run_directory=run_directory,
            native_path_resource=native_path_resource, canonical_run_directory=canonical_run_directory)
    if neutral_admission is not None:
        from msplatform.adapters.simion.tracing_workbench import plan_neutral_sampled_tracing_workbench
        return plan_neutral_sampled_tracing_workbench(compiled, admission=neutral_admission, run_directory=run_directory, program=program, native_source_rows=native_source_rows, native_path_resource=native_path_resource)
    if compiled.frontend_geometry.get('role') == 'simion_ip_mr_complete_geometry':
        if ip_mr_admission is None:
            raise ValueError('verified sampled IP鈥揗R FieldBundle admission required')
        from msplatform.adapters.simion.tracing_workbench import plan_ip_mr_tracing_workbench
        return plan_ip_mr_tracing_workbench(compiled, admission=ip_mr_admission, run_directory=run_directory,
            program=program, program_metadata=program_metadata, native_source_rows=native_source_rows, native_path_resource=native_path_resource)
    if ip_mr_admission is not None:
        raise ValueError('sampled IP鈥揗R admission requires the matching geometry role')
    if compiled.frontend_geometry.get('role') in {'simion_independent_rf_geometry','simion_independent_oa_geometry','simion_rf_ip_geometry','simion_neutral_world_collision_geometry'}:
        from msplatform.adapters.simion.tracing_workbench import plan_rf_tracing_workbench
        return plan_rf_tracing_workbench(compiled,carriers=carriers,run_directory=run_directory,
            program=program,native_source_rows=native_source_rows,native_path_resource=native_path_resource,
            program_metadata=program_metadata, canonical_neutral_layout=canonical_neutral_layout)
    from msplatform.adapters.simion.native_plans import plan_field_workbench
    from msplatform.adapters.simion.resources import structural_seed_path, STRUCTURAL_SEEDS, native_resource_path
    from msplatform.adapters.simion.field_identity import _require_sha256
    if not native_source_rows:
        raise ValueError('empty birth cohort must not construct a native tracing workbench')
    root = Path(run_directory)
    if not root.is_absolute() or not str(root).isascii():
        raise ValueError('tracing requires the existing owner absolute ASCII native projection')
    count = 4 + int('entrance_refinement' in compiled.frontend_geometry['numerical_domains'])
    size,digest = STRUCTURAL_SEEDS[count]
    template = dict(path=str(structural_seed_path(count)),bytes=size,sha256=digest)
    projection = plan_field_workbench(compiled,field_design=field_design,field_facts=field_facts,components_resolved=components_resolved,
        carriers=carriers,response_fields=response_fields,run_directory=root,
        seed_record=template,native_path_resource=native_path_resource)
    if type(field_workbench_record.get('bytes')) is not int or field_workbench_record['bytes'] <= 0:
        raise ValueError('tracing requires its actual published solved workbench record')
    _require_sha256(field_workbench_record.get('sha256'),'field workbench')
    seed = Path(field_workbench_record['path'])
    if not seed.is_absolute() or not str(seed).isascii() or seed.suffix.lower() != '.iob':
        raise ValueError('field workbench needs an explicit supported native input path')
    original = projection.materializations[str(root/'inputs/field_iob.lua')]
    canonical_output = canonical_run_directory is not None and compiled.frontend_geometry.get('role') == 'simion_split_oa_tof_geometry'
    output = (Path(canonical_run_directory) if canonical_output else root)/'simion/tracing/instrument.iob'
    spec = root/'inputs/tracing_iob.lua'
    text = ('local spec=(function()\n'+original+'\nend)()\n'
            +'spec.output_iob='+lua_value(str(output))+'\n'
            +('spec.preserve_canonical_output=true\n' if canonical_output else '')+'return spec\n')
    materializations = {str(spec):text,str(output.with_suffix('.lua')):program,
                        str(output.with_suffix('.fly2')):render_restart_fly2(native_source_rows)}
    wrapper = native_resource_path('build_tracing_iob.lua')
    operations = tuple(dict(operation_id=name,role='SIMION',stage='prepare',
        arguments=['--nogui','--noprompt','lua',str(wrapper),str(spec),mode,str(native_path_resource)],
        outputs=[str(output)] if mode=='build' else [],success_marker=marker)
        for name,mode,marker in [('build_tracing_iob','build','SINGLE_REFLECTION_IOB=PASS'),
                                 ('verify_tracing_iob','verify','SINGLE_REFLECTION_IOB_REOPEN=PASS')])
    return NativeStagePlan(materializations,projection.input_copies,operations,(str(output),))


def _render_tracing_controls(model, plan: dict, *, field_design: dict, stored_bank: dict,
                              frontend_records: Mapping, downstream_assets: Mapping,
                              downstream_receipt: Mapping, native_sources: Mapping,
                              discovery_resolver: Callable[..., dict] | None = None, split_facts=None, field_facts=None) -> dict:
    """Adapt published field protocols once; never read a cache generation path.

    The caller obtains frontend_records from FieldBundle domain/member data keys
    and downstream_assets from the unique full-family closure validator.
    """
    if plan['flight'].get('tracing_kind') == 'neutral_sampled':
        from msplatform.adapters.simion.rf_tracing_program import render_rf_controls
        geometry = model_geometry(model).frontend_geometry
        slots = ([None] + [f'domain_{i:02d}' for i in range(1, len(geometry['domain_order']) + 1)]
                 if geometry.get('role') == 'simion_neutral_multi_domain_collision_geometry'
                 else [None, 'world'])
        return render_rf_controls(model, plan, assets=frontend_records, native_sources=native_sources,
                                  scalar_bindings=plan['scalar_field_basis'], slot_domains=slots)
    if plan['flight'].get('tracing_kind') == 'ip_mr':
        from msplatform.adapters.simion.rf_tracing_program import render_rf_controls
        policy = plan['collision_priority']
        roles = policy['roles']
        domains = [None, roles['rf'], roles['ip'], roles['analyzer'], roles['detector']]
        result = render_rf_controls(model,plan,assets=frontend_records,native_sources=native_sources,
                                    scalar_bindings=plan['scalar_field_basis'],slot_domains=domains)
        if result['build_metadata'].get('collision_priority_applied') is not True:
            raise ValueError('sampled tracing requires the verified collision priority Program')
        return result
    if plan['flight'].get('tracing_kind') in {'independent_rf','independent_oa','rf_ip','static_world'}:
        from msplatform.adapters.simion.rf_tracing_program import render_rf_controls
        return render_rf_controls(model,plan,assets=frontend_records,native_sources=native_sources)
    from msplatform.adapters.simion.field_bank import field_bank
    from msplatform.adapters.simion.field_identity import working_point_member_id
    from msplatform.adapters.simion.tracing_program import build_successor_program, DOWNSTREAM_STATIC_ASSET_ROLE, DOWNSTREAM_STATIC_ASSET_REPRESENTATION

    if not plan['rows']:
        raise ValueError('empty birth cohort has no native Program or particle file')
    document = require_prepared_model(model)
    compiled = model_geometry(model,downstream_drive=True)
    geometry = compiled.frontend_geometry
    domains = [row['domain_id'] for row in field_design['domains']]
    if stored_bank != field_bank(field_design,domains):
        raise ValueError('published field bank differs from its actual design')
    expected_members = [working_point_member_id(point) for point in field_design['working_points']]
    if set(frontend_records) != set(domains) or any(set(rows) != set(expected_members) for rows in frontend_records.values()):
        raise ValueError('published owned response records do not cover the actual bank')
    bank = copy.deepcopy(stored_bank)
    world = plan.get('scalar_field_basis', {}).get('role') == 'split_off_on_scalar_binding'
    paths,carriers,responses,guards = {},{},[],[]
    for domain,row in zip(domains,bank['dynamic_roles'],strict=True):
        role = 'accelerator_main' if domain=='parent' else domain
        row.update(role=role,instance_index=(4 if world else 3) if domain=='parent' else 5)
        records = frontend_records[domain]
        for member,record in records.items():
            if Path(record['path']).name != ('frontend' if domain=='parent' else 'frontend_entrance_refinement')+'.'+member+'.pa':
                raise ValueError('published response basename differs from canonical field member')
        carriers['accelerator' if domain=='parent' else domain] = records['carrier_off']
        rf_members = [working_point_member_id(point) for point in field_design['working_points'] if point['kind']=='rf_reference']
        paths[role] = dict(rf_differential_pa_paths=[records[key]['path'] for key in rf_members],
                          **({'pulse_delta_pa_path':records['pulse_delta']['path']} if 'pulse_delta' in records else {}))
        definition = next(value for value in field_design['domains'] if value['domain_id']==domain)
        grid = dict(definition['dimensions'],**{f'd{a}_mm':definition['cell_mm_xyz'][a] for a in 'xyz'})
        responses.extend(dict(domain=domain,kind=key,path=record['path'],grid=grid)
                         for key,record in records.items() if key!='carrier_off')
        guards.extend(records.values())
    static_rows = []
    if set(downstream_assets) != {'flight_tube','reflectron','detector'}:
        raise ValueError('tracing needs all actual downstream field roles')
    for role,index in ([('flight_tube',2),('reflectron',3),('detector',5)] if world
                       else [('flight_tube',1),('reflectron',2),('detector',4)]):
        asset = downstream_assets[role]
        record = asset['carrier_record']
        carriers[role] = record
        guards.extend(asset['family_records'])
        if record not in asset['family_records']:
            guards.append(record)
        representation = ('standalone_voltageized_static_pa' if role == 'reflectron'
                          else 'run_private_native_static_family' if record['path'].lower().endswith('.pa0')
                          else 'analytic_zero_ground_standalone')
        static_rows.append(dict(role=role,instance_index=index,
            representation=representation, carrier_pa_basename=Path(record['path']).name,
            **({} if role=='reflectron' else {'family_members':[Path(value['path']).name for value in asset['family_records']]})))
    static = dict(schema_version=1,role=DOWNSTREAM_STATIC_ASSET_ROLE,
        runtime_representation=DOWNSTREAM_STATIC_ASSET_REPRESENTATION,
        receipt={key:downstream_receipt[key] for key in ('path','bytes','sha256')},static_roles=static_rows)
    if geometry.get('role') != 'simion_split_oa_tof_geometry':
        raise ValueError('native assembly Program requires independently resolved OA and TOF')
    multipoles = tuple(name for name in geometry['electrode_bindings'] if name != geometry['oa_instance_id'])
    tof = geometry['tof_instance_id']
    ids = [row['particle_id'] for row in plan['rows']]
    metadata = {}
    observation = plan['observations'].get('native_field_observation')
    selected_observation = None
    if observation is not None and observation['eligible_batch_anchor_particle_id'] in ids:
        selected_observation = dict(specification=observation, evidence_context=dict(
            phase='public_trace', clock_epoch_id=document['drive']['clock']['clock_epoch_id'],
            mother_particle_ids=copy.deepcopy(plan['source_provenance']['mother_particle_ids']),
            field_records=copy.deepcopy(frontend_records),
            field_manifest_identity=copy.deepcopy(plan['field_manifest_identity'])))
        if plan.get('scalar_field_basis') is not None:
            selected_observation['evidence_context']['scalar_sources'] = {
                name: copy.deepcopy(item['records']) for name, item in plan['scalar_field_basis']['bases'].items()}
        if observation['domain_id'] in downstream_assets:
            selected_observation['evidence_context']['observation_basis'] = 'native_entry_gradient_no_extra_query'
            selected_observation['evidence_context']['static_carrier_record'] = copy.deepcopy(downstream_assets[observation['domain_id']]['carrier_record'])
    scalar = plan.get('scalar_field_basis')
    if scalar is not None:
        for item in scalar['bases'].values():
            guards.extend(item['records'].values())
            for level in item.get('refinement_windows', []): guards.extend(level['records'].values())
        unique = {}; distinct = []
        for record in guards:
            key = os.path.normcase(str(Path(record['path']).resolve()))
            identity = (record['bytes'], record['sha256'], record.get('retention_role'))
            if key in unique:
                if unique[key] != identity: raise ValueError('conflicting immutable input record: ' + key)
                continue
            unique[key] = identity; distinct.append(record)
        guards = distinct
    program = build_successor_program({key:document['components_resolved'][key] for key in multipoles},
        field_design,document['components_resolved'][tof],frontend_geometry=geometry,flight=plan['flight'],
        birth_times_us=[row['instrument_time_us'] for row in plan['rows']],particle_ids=ids,
        initial_velocities_mm_per_us=[[row['velocity_'+a+'_m_s']/1000 for a in 'xyz'] for row in plan['rows']],
        original_birth_times_us=[row['particle_birth_time_us'] for row in plan['rows']],
        absolute_deadlines_us=[plan['absolute_deadlines_us_by_particle_id'][pid] for pid in ids],
        standalone_dynamic_field_bank=bank,standalone_dynamic_field_paths=paths,downstream_static_fields=static,
        build_metadata=metadata,plane_observations=plan['observations']['plane_observations'] or None,
        consumed_plane_events=plan['propagation']['consumed_plane_events'],propagation_stop=plan['propagation']['stop'],
        prepared_model=model,field_intervention=plan['observations'].get('field_intervention'),
        pulse_discovery=plan['observations'].get('pulse_discovery'),
        field_manifest_identity=plan.get('field_manifest_identity'),
        field_product_id=plan.get('discovery_field_product_id'),
        **({'field_observation':selected_observation} if selected_observation is not None else {}),
        **({'scalar_field_basis':scalar} if scalar is not None else {}),**native_sources, discovery_resolver=discovery_resolver, split_facts=split_facts,field_facts=field_facts)
    return dict(program=program,build_metadata=metadata,carriers=carriers,response_fields=responses,
                immutable_input_records=list(guards),flight=plan['flight'])


def _collect_unit_field_observation(plan, batches, logs, render_unit):
    """Bind native unit metadata to current inputs before parsing final logs."""
    from msplatform.adapters.simion.tracing_field_observation import collect_native_field_observations
    observation=plan['observations']['native_field_observation']
    source_rows={row['particle_id']:row for row in plan['rows']}
    if len(plan['units'])!=len(batches):raise ValueError('tracing observation units differ')
    expected={}
    for unit,case in zip(plan['units'],batches,strict=True):
        if unit['expected_particle_ids']!=case['expected_particle_ids']:
            raise ValueError('tracing observation unit identity differs')
        if observation['eligible_batch_anchor_particle_id'] not in unit['expected_particle_ids']:
            continue
        rebuilt=render_unit(unit)
        actual=case.get('build_metadata',{}).get('native_field_observation')
        if rebuilt is None or rebuilt!=actual or rebuilt['specification']!=observation:
            raise ValueError('tracing unit observation context differs from current verified inputs')
        expected[tuple(unit['expected_particle_ids'])]=rebuilt['context']
    def expected_context(case):return expected[tuple(case['expected_particle_ids'])]
    return collect_native_field_observations(logs,batches,source_rows,observation,expected_context)


def prepare_tracing_unit(model, subset, *, field_design, stored_bank, frontend_records,
                         downstream_assets, downstream_receipt, native_sources,
                         terminal_recorder_source, native_run, compiled, field_workbench_record,
                         run_directory, native_path_resource, ip_mr_admission, neutral_admission,
                         world_projection, canonical_run_directory, discovery_resolver=None, split_facts=None, field_facts=None,
                         canonical_neutral_layout=None):
    """Project one admitted unit to exact native controls and a workbench plan."""
    from msplatform.adapters.simion.terminal_recording import append_terminal_recorder
    controls = _render_tracing_controls(model,subset,field_design=field_design,stored_bank=stored_bank,
        frontend_records=frontend_records,downstream_assets=downstream_assets,downstream_receipt=downstream_receipt,
        native_sources=native_sources,discovery_resolver=discovery_resolver,split_facts=split_facts,field_facts=field_facts)
    controls['program'] = append_terminal_recorder(controls['program'],
        recorder_source=terminal_recorder_source,native_run=native_run)
    controls['build_metadata']['terminal_evidence'] = dict(schema_version=1,native_run=native_run)
    native_plan = plan_tracing_workbench(compiled,field_design=field_design,
        components_resolved=require_prepared_model(model)['components_resolved'],
        carriers=controls['carriers'],response_fields=controls['response_fields'],
        field_workbench_record=field_workbench_record,run_directory=run_directory,
        program=controls['program'],native_source_rows=subset['native_source_rows'],
        native_path_resource=native_path_resource,ip_mr_admission=ip_mr_admission,
        neutral_admission=neutral_admission,program_metadata=controls['build_metadata'],
        world_projection=world_projection,canonical_run_directory=canonical_run_directory,field_facts=field_facts,
        canonical_neutral_layout=canonical_neutral_layout)
    return controls,native_plan


def tracing_control_guard_paths(plan, run_directory):
    """Return the native control files that must guard the IOB preparation."""
    root = Path(run_directory)
    spec_name = ('tracing_world_iob.lua' if plan.get('scalar_field_basis', {}).get('role') == 'split_off_on_scalar_binding'
                 else 'tracing_iob.lua')
    paths = [root/'inputs'/spec_name]
    if plan['flight'].get('tracing_kind') in {'ip_mr', 'neutral_sampled'}:
        paths.append(root/'inputs/sampled_basis.json')
    return paths


def tracing_prepare_arguments(operation, *, native_source_directory, resource_names, executable,
                              allow_asynchronous_io):
    """Encode a native preparation command using already frozen resources."""
    from msplatform.adapters.simion.native_io import apply_native_io_mode
    arguments = [str(Path(native_source_directory)/Path(value).name)
                 if Path(value).name in resource_names else value for value in operation['arguments']]
    return apply_native_io_mode([str(executable),*arguments],allow_asynchronous_io=allow_asynchronous_io)


def tracing_fly_arguments(executable, workbench, *, allow_asynchronous_io):
    """Encode the existing headless Fly command with trajectory retention off."""
    from msplatform.adapters.simion.native_io import apply_native_io_mode
    return apply_native_io_mode([str(executable),'--nogui','--noprompt',
        'fly','--retain-trajectories','0',str(workbench)],allow_asynchronous_io=allow_asynchronous_io)


def require_tracing_workbench_completion(stdout_bytes, operation):
    """Require the actual native build/reopen marker, never infer completion."""
    if operation['success_marker'].encode() not in stdout_bytes:
        raise ValueError('tracing workbench completion marker is absent')
