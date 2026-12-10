"""Project one frozen Assembly and original-birth cohort into COMSOL trace inputs."""
from __future__ import annotations

import copy
import math
from typing import Any

from msplatform.adapters.comsol.assembly_electrostatic_model import validate_request
from msplatform.adapters.comsol.geometry_execution import resolve_geometry_request
from msplatform.assembly.electrostatic_domain import ElectrostaticDomain
from msplatform.contracts.pulse import project_pulsed_voltage_groups, voltage_drive_study
from msplatform.contracts.rigid_transform import FramedPosition, FramedVector, RigidTransform
from msplatform.physics import CONSTANTS


def compile_comsol_inputs(instrument: Any, particles: Any, *, composition: dict, drive: dict, physics: dict,
                          numerics: dict, release: dict, recording: dict, species: list[dict]) -> dict:
    """Resolve one real source batch, complete field requests and pulse timing.

    This validates compilation only; geometry, mesh, field and CPT execution and
    scientific accuracy remain distinct native evidence requirements.
    """
    if physics['field_model'] != 'external_electrostatic_linear':
        raise ValueError('COMSOL requires the linear external electrostatic field model')
    if 'field_domain' in physics:
        if 'boundary_policy' in physics or set(numerics['geometry']) != {'geometry_validation'} or set(numerics['fields']) != {'mesh'}:
            raise ValueError('shared field domain cannot be combined with legacy boundary definitions')
        domain = ElectrostaticDomain.from_document(physics['field_domain'],
            frame_id=instrument.composition_plan['assembly_frame_id'])
        geometry = {'outer_box_mm': domain.outer_box_mm,
                    'geometry_validation': copy.deepcopy(numerics['geometry']['geometry_validation'])}
        fields = {'relative_permittivity': domain.relative_permittivity,
                  'exterior': {'kind': 'zero_charge', 'normal_displacement_c_m2': domain.exterior_value},
                  'mesh': copy.deepcopy(numerics['fields']['mesh'])}
    else:
        if physics['boundary_policy'] != 'comsol_finite_exterior_potential':
            raise ValueError('COMSOL requires explicit finite exterior potential boundary policy')
        geometry = numerics['geometry']
        if set(geometry) != {'outer_box_mm', 'geometry_validation'}:
            raise ValueError('COMSOL requires explicit outer box and geometry validation')
        fields = numerics['fields']
        if set(fields) != {'relative_permittivity', 'exterior', 'mesh'}:
            raise ValueError('COMSOL requires explicit permittivity, exterior and mesh')
        if fields['exterior'].get('kind') != 'potential':
            raise ValueError('COMSOL finite exterior requires an explicit potential')
    projection = resolve_geometry_request(instrument, **geometry)['projection']
    pulse = drive['pulse']
    if set(pulse) != {'mode', 'time_us', 'width_us'} or pulse['mode'] != 'timed':
        raise ValueError('COMSOL currently requires an explicit timed pulse')
    on, width = pulse['time_us'], pulse['width_us']
    if any(type(v) not in (int, float) or not math.isfinite(v) for v in (on, width)) or width <= 0:
        raise ValueError('COMSOL pulse time and width must be finite and ordered')
    voltages = {'off': [], 'on': []}
    pulse_groups = []
    for instance, groups in drive['groups'].items():
        for group, value in groups.items():
            kind = value.get('kind')
            if kind == 'static' and set(value) == {'kind', 'voltage_v'}:
                low = high = value['voltage_v']
            elif kind == 'pulse' and set(value) == {'kind', 'off_voltage_v', 'on_voltage_v'}:
                low, high = value['off_voltage_v'], value['on_voltage_v']
                if low != 0:
                    raise ValueError('COMSOL pulse OFF voltages must be zero')
                pulse_groups.append({'instance_id': instance, 'electrode_group_id': group})
            else:
                raise ValueError('unsupported COMSOL electrode drive')
            for state, voltage in (('off', low), ('on', high)):
                voltages[state].append({'instance_id': instance, 'electrode_group_id': group, 'voltage_v': voltage})
    if not pulse_groups:
        raise ValueError('COMSOL requires explicit pulse electrode groups')
    requests = {name: validate_request(projection, {'group_voltages': values, **copy.deepcopy(fields),
                                                    'study': {'kind': 'stationary'}})
                for name, values in voltages.items()}
    native_electrode_voltages = project_pulsed_voltage_groups(pulse, groups=projection['electrode_groups'],
        off_rows=requests['off']['group_voltages'], on_rows=requests['on']['group_voltages'])
    field_study = voltage_drive_study(row['waveform'] for row in native_electrode_voltages)
    if field_study != 'transient':
        raise ValueError('COMSOL pulse requires an actual voltage change')
    rows = copy.deepcopy(particles.to_dict()['rows'])
    if not rows:
        raise ValueError('COMSOL requires original source births')
    if any(type(row['particle_id']) is not int or not 0 < row['particle_id'] <= 2**53 for row in rows):
        raise ValueError('COMSOL JSON particle IDs must be positive integers at most 2**53')
    source_id = rows[0]['source_component_id']
    instances = composition['instances']
    matches = [instance for instance in instances if instance['instance_id'] == source_id]
    if len(matches) != 1 or any(row['source_component_id'] != source_id for row in rows):
        raise ValueError('COMSOL source batch requires one assembly source instance')
    transform = RigidTransform.from_contract(matches[0]['transform'])
    for row in rows:
        if row['state_event'] != 'source_birth' or row['parent_particle_id'] is not None:
            raise ValueError('COMSOL requires original primary births')
        position = transform.transform_position(FramedPosition(row['frame_id'], tuple(row[f'position_{a}_mm'] for a in 'xyz')))
        velocity = transform.transform_vector(FramedVector(row['frame_id'], tuple(row[f'velocity_{a}_m_s'] for a in 'xyz')))
        row['frame_id'] = position.frame_id
        for axis, value in zip('xyz', position.coordinates_mm, strict=True):
            row[f'position_{axis}_mm'] = value
        for axis, value in zip('xyz', velocity.components, strict=True):
            row[f'velocity_{axis}_m_s'] = value
    if any((r['instrument_time_us'], r['species_id'], r['mass_amu'], r['charge_state'], r['clock_epoch_id']) !=
           (rows[0]['instrument_time_us'], rows[0]['species_id'], rows[0]['mass_amu'], rows[0]['charge_state'], rows[0]['clock_epoch_id']) for r in rows):
        raise ValueError('COMSOL requires one species and common birth time per batch')
    releases = release.get('species_requests', [release])
    selected = [item for item in releases if item['species_id'] == rows[0]['species_id']]
    if len(selected) != 1 or selected[0]['release_spec']['sampling'].get('constants_id') != CONSTANTS['version']:
        raise ValueError('COMSOL source constants version must match the actual birth generator')
    tracing = numerics['tracing']
    validation = tracing['birth_validation']
    if set(validation) != {'position_atol_m', 'velocity_atol_m_s'} or any(type(v) not in (int, float) or not math.isfinite(v) or v <= 0 for v in validation.values()):
        raise ValueError('COMSOL needs explicit positive SI birth comparison tolerances')
    times = recording['observation_times_us']
    end = tracing['end_policy']
    end_time = (rows[0]['instrument_time_us'] + end['maximum_particle_age_us'] if 'maximum_particle_age_us' in end
                else end['absolute_instrument_end_us'])
    if (not isinstance(times, list) or len(times) < 2 or times[0] != rows[0]['instrument_time_us'] or times[-1] != end_time
            or times[-1] <= on + width or on < times[0] or any(type(t) not in (int, float) or not math.isfinite(t) for t in times)
            or any(a >= b for a, b in zip(times, times[1:]))):
        raise ValueError('COMSOL observations must start at birth and end at the declared horizon after pulse')
    return {'geometry': copy.deepcopy(geometry), 'projection': projection, 'requests': requests,
            'pulse_groups': pulse_groups, 'drive': {'on_us': on, 'off_us': on + width},
            'field_study': field_study, 'native_electrode_voltages': native_electrode_voltages,
            'source': {'rows': rows, 'clock': selected[0]['clock'], 'constants_version': CONSTANTS['version'],
                       'species': [item for item in species
                                   if item['species_id'] in {row['species_id'] for row in rows}]},
            'numerics': copy.deepcopy(tracing['comsol']), 'birth_validation': copy.deepcopy(validation),
            'observation_times_us': list(times)}
