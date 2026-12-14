"""Validate complete canonical original births, independently of the tracer or assembly."""
from __future__ import annotations

import copy
from typing import Mapping

from msplatform.contracts.clock import ClockIdentity
from msplatform.contracts.particle_mother import ParticleMother
from msplatform.contracts.particle_state import validate_component_particle_state_rows


def _mother_records(records):
    """Decode only canonical JSON decimal keys; never generate replacement IDs."""
    result = {}
    for key, row in records.items():
        if isinstance(key, str) and key.isascii() and key.isdecimal() and str(int(key)) == key:
            key = int(key)
        if type(key) is not int or key <= 0 or key in result or row['particle_id'] != key:
            raise ValueError('source mother has an invalid or duplicate canonical ID')
        result[key] = copy.deepcopy(row)
    return result


def validate_birth_source(packet: Mapping) -> tuple[list, ParticleMother, ClockIdentity]:
    """Validate the complete canonical birth cohort independently of geometry."""
    return _validate_birth_source(packet)


def _validate_birth_source(packet, *, recorded_birth_snapshot=None):
    if isinstance(packet, Mapping) and packet.get('role') == 'canonical_recorded_birth_realization':
        from .authoring import _load_recorded_release
        source = packet['recorded_source']
        rebuilt = _load_recorded_release(source['record'], clock=ClockIdentity(**packet['clock']),
            snapshot=recorded_birth_snapshot,
            frame_id=source['frame_id'], source_component_id=source['source_component_id'],
            species_id=source['species_id'], species_kind=source['species_kind'], relative_weights=source['relative_weights'],
            instrument_origin_us=source['instrument_origin_us'], expected_particle_ids=source['expected_particle_ids'])
        if (set(packet) != set(rebuilt) or packet['schema_version'] != rebuilt['schema_version']
                or packet['state_kind'] != rebuilt['state_kind'] or packet['rows'] != rebuilt['rows']
                or packet['clock'] != rebuilt['clock'] or packet['recorded_source'] != rebuilt['recorded_source']
                or set(packet['mother']) != {'records', 'fates'}
                or _mother_records(packet['mother']['records']) != _mother_records(rebuilt['mother']['records'])
                or packet['mother']['fates'] != rebuilt['mother']['fates']):
            raise ValueError('recorded birth realization differs from its bound source and interpretation')
        count = len(source['expected_particle_ids'])
    else:
        count = None
    if (not isinstance(packet, Mapping) or type(packet.get('schema_version')) is not int
            or packet['schema_version'] != 1 or packet.get('role') not in {'canonical_release_realization', 'canonical_recorded_birth_realization'}
            or packet.get('state_kind') != 'source_birth'):
        raise ValueError('tracing birth source requires the actual canonical release realization')
    rows = validate_component_particle_state_rows(packet['rows']).rows
    records = _mother_records(packet['mother']['records'])
    ids = [row['particle_id'] for row in rows]
    if set(ids) != set(records) or len(rows) != (count if count is not None else packet['realization']['spec']['particle_count']):
        raise ValueError('birth source must contain the complete actually released mother')
    for row in rows:
        original = records[row['particle_id']]
        if row['state_event'] != 'source_birth' or original.get('state_event') != 'source_birth':
            raise ValueError('birth source and original mother must contain only source_birth events')
        if row['instrument_time_us'] != original['particle_birth_time_us'] or row['particle_age_us'] != 0:
            raise ValueError('birth source state must be at its original birth with zero age')
    mother = ParticleMother({pid:records[pid] for pid in ids}, copy.deepcopy(packet['mother']['fates']))
    return rows, mother, ClockIdentity(**packet['clock'])
