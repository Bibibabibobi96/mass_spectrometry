"""Authenticate explicit birth producers and discovery pilots for native tracing."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Mapping

from msplatform.adapters.simion.prepared_model import require_prepared_model, model_geometry


def validate_birth_authority(authority: Mapping, particles: Mapping) -> dict:
    """Verify explicit recorded-birth producer and its selected small inputs."""
    from msplatform.io.manifest_records import validate_file_record, verify_record, require_completed_terminal_publication
    if (not isinstance(authority, Mapping) or set(authority) != {'manifest', 'records'}
            or not isinstance(authority['records'], Mapping) or not authority['records']
            or not isinstance(particles, Mapping) or particles.get('role') != 'canonical_recorded_birth_realization'):
        raise ValueError('birth authority requires a recorded birth, manifest and explicit records')
    manifest = validate_file_record(authority['manifest'], 'birth producer manifest')
    if not Path(manifest['path']).is_absolute():
        raise ValueError('birth producer manifest path must be absolute')
    verify_record('birth producer manifest', manifest)
    path = Path(manifest['path'])
    require_completed_terminal_publication(path)
    document = json.loads(path.read_text(encoding='utf-8-sig'))
    if document.get('role') != 'simulation_run_manifest' or document.get('status') != 'success':
        raise ValueError('birth producer must be a terminal successful run')
    inputs, outputs = document.get('inputs'), document.get('outputs')
    if not isinstance(inputs, dict) or not isinstance(outputs, list):
        raise ValueError('birth producer manifest lacks input/output records')
    bound = [*inputs.values(), *outputs]
    records = {}
    for name, value in authority['records'].items():
        if not isinstance(name, str) or not name.strip():
            raise ValueError('birth authority record names must be explicit')
        record = validate_file_record(value, name)
        if not Path(record['path']).is_absolute():
            raise ValueError('birth authority paths must be absolute')
        if not any(isinstance(item, Mapping) and item.get('path') == record['path']
                   and item.get('bytes') == record['bytes']
                   and str(item.get('sha256', '')).upper() == record['sha256'].upper() for item in bound):
            raise ValueError('birth authority record is not bound by its producer')
        verify_record(name, record)
        records[name] = record
    selected = particles['recorded_source']['record']
    if not any(record['path'] == selected['path'] and record['bytes'] == selected['bytes']
               and record['sha256'].upper() == selected['sha256'].upper() for record in records.values()):
        raise ValueError('birth authority must bind the actual recorded source')
    return {'manifest': manifest, 'records': records}


def resolve_discovery_selection(discovery, model, *, field_manifest_record=None, field_product_id=None, provenance=None):
    """Recompute a pulse from a completed, manifest-bound original-birth pilot."""
    import json
    from msplatform.analysis.pulse_selection import select_discovery_pulse
    from msplatform.results.trajectory_product import read_trajectory_product, trajectory_particle_tracer
    from msplatform.adapters.simion.model_types import CompiledPreparedModel
    from msplatform.adapters.simion.tracing_program import discovery_pilot_pulse

    if not isinstance(discovery, Mapping) or set(discovery) != {'phase', 'author', 'pilot'} or discovery['phase'] != 'selected':
        raise ValueError('selected discovery requires its author and published pilot')
    author = discovery['author']
    document = require_prepared_model(model)
    pilot_author = {'phase': 'discovery', 'author': author}
    discovery_pilot_pulse(pilot_author, document['drive']['pulse'])
    pilot = read_trajectory_product(discovery['pilot'])
    if trajectory_particle_tracer(pilot) != 'simion':
        raise ValueError('discovery pilot requires a SIMION tracing product')
    def read(key):
        return json.loads(pilot.data_path(key).read_text(encoding='utf-8-sig'))
    from msplatform.io.simion_single_flight_facts import FORMAT as FACTS_FORMAT, ROLE as FACTS_ROLE
    from msplatform.results.simion_trajectory import (
        read_single_flight_collection_facts, require_current_simion_collection,
    )
    collection, observations, source = read('collection'), read('observations'), read('source_provenance')
    require_current_simion_collection(collection)
    pilot_model = CompiledPreparedModel(pilot.data_path('compiled_model').read_text(encoding='utf-8-sig'))
    if require_prepared_model(pilot_model) != document:
        raise ValueError('discovery pilot model differs from the selected field model')
    if (collection.get('native_complete') is not True
            or collection.get('observation_complete') is False or collection.get('pulse_discovery') != pilot_author
            or observations.get('pulse_discovery') != pilot_author
            or observations.get('observation_times_us') != author['candidate_times_us']
            or collection.get('effective_flight', {}).get('pulse') != {'mode': 'held_off'}
            or collection.get('clock_epoch_id') != document['drive']['clock']['clock_epoch_id']
            or collection.get('model_identity_sha256') != document['model_identity_sha256']
            or collection.get('source_provenance_record') != pilot.data_records['source_provenance']
            or source.get('state_kind') != 'source_birth'):
        raise ValueError('discovery pilot is incomplete or differs from the frozen author, model or clock')
    if field_manifest_record is not None:
        previous = collection.get('field_reference', {}).get('manifest', {})
        if (any(k not in previous or k not in field_manifest_record for k in ('bytes', 'sha256'))
                or any(str(previous[k]).lower() != str(field_manifest_record[k]).lower() for k in ('bytes', 'sha256'))):
            raise ValueError('discovery pilot and selected tracing field identities differ')
        if not isinstance(field_product_id, str) or collection['field_reference'].get('product_id') != field_product_id:
            raise ValueError('discovery pilot and selected tracing field product IDs differ')
    keys = ('mother_particle_ids', 'mother_records', 'mother_fates', 'clock_authority_sha256')
    if provenance is not None and any(source.get(k) != provenance.get(k) for k in keys):
        raise ValueError('discovery pilot and selected tracing original mother or clock differ')
    ids = source.get('mother_particle_ids')
    if (pilot.product_schema_version != 2 or not isinstance(ids, list) or source.get('execution_particle_ids') != ids
            or pilot.metadata.get('single_flight_facts_format') != FACTS_FORMAT):
        raise ValueError('discovery pilot requires current typed single-flight facts for the original mother')
    collection = read_single_flight_collection_facts(collection, ids, pilot.data_record(FACTS_ROLE))
    birth_rows = [row for row in collection['canonical_events'] if row['event'] == 'source_release']
    births = {row['particle_id']: row['instrument_time_us'] for row in birth_rows}
    terminals = {row['particle_id']: row['instrument_time_us'] for row in collection['native_terminals']}
    if (len(birth_rows) != len(ids) or len(collection['native_terminals']) != len(ids)
            or set(births) != set(ids) or set(terminals) != set(ids)):
        raise ValueError('discovery pilot birth and terminal evidence must cover the original mother')
    from msplatform.contracts.particle_state import binary64_serialization_close
    mother = source.get('mother_records', [])
    if ([row.get('particle_id') for row in mother] != ids
            or any(not binary64_serialization_close(births[row['particle_id']], row['particle_birth_time_us'])
                   for row in mother)):
        raise ValueError('discovery pilot native births differ from the frozen original mother')
    decision = select_discovery_pulse(births_us=births, terminal_times_us=terminals,
        snapshots=collection['native_shared_states'], candidate_times_us=author['candidate_times_us'],
        frontend_geometry=model_geometry(model, downstream_drive=True).frontend_geometry,
        pulse_width_us=author['width_us'], input_records={
            'collection': pilot.data_records['collection'], 'request': pilot.data_records['observations'],
            'frontend_geometry': pilot.data_records['compiled_model']})
    if decision['status'] != 'success':
        raise ValueError('discovery pilot has no supported eligible pulse candidate')
    return dict(decision=decision, effective_pulse=dict(mode='timed',
        time_us=decision['actual_pulse_time_us'], width_us=author['width_us']))
