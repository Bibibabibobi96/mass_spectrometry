"""Convert verified SIMION collection facts into solver-neutral SI records."""
from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

from msplatform.contracts.particle_events import COORDINATES, LIVE_DEADLINE_DETAIL, terminal_outcome
from msplatform.contracts.particle_state import binary64_serialization_close
from msplatform.contracts.particle_physics import CONSTANTS


def _unique(rows: Sequence[Mapping[str, Any]], label: str) -> dict[int, Mapping[str, Any]]:
    result = {}
    for row in rows:
        pid = row['particle_id']
        if type(pid) is not int or pid <= 0 or pid in result:
            raise ValueError(f'{label} has invalid or duplicate particle identity')
        result[pid] = row
    return result


def _close(a: float, b: float) -> bool:
    return binary64_serialization_close(float(a), float(b))


def _assembly_native_contact(outcome, phases, observed):
    """Bind native contact by capture order; terminate and action clocks can differ."""
    contact = outcome.get('native_preaction_contact')
    pre, post, final = (phases.get(event) for event in
                        ('other_actions_before', 'other_actions_after', 'terminate'))
    if (outcome['category'] != 'native_splat_observed' or observed.get('reason') != 'unknown'
            or outcome.get('request_boundary') is not None or outcome.get('accepted_endpoint') is not None
            or not all(isinstance(row, Mapping) for row in (contact, pre, post, final))):
        return False
    first_line, terminal_line = contact.get('raw_line_number'), observed.get('raw_line_number')
    instance = observed['instance']
    return (type(first_line) is int and type(terminal_line) is int and 0 < first_line < terminal_line
            and contact.get('log') == observed.get('log') is not None
            and contact.get('reason') == 'native_splat_minus_one'
            and type(instance) is int and instance > 0
            and all(row.get('instance') == instance and row.get('particle_id') == observed['particle_id']
                    and row.get('ion') == observed['ion'] for row in (contact, pre, post, final))
            and pre['capture_sequence'] < post['capture_sequence'] < final['capture_sequence']
            and pre['native_run'] == post['native_run'] == final['native_run']
            and pre['ion_run'] == post['ion_run'] == final['ion_run']
            and pre['splat'] == post['splat'] == -1 and final['splat'] in (None, -1)
            and contact['instrument_time_us'] == pre['instrument_time_us'] == post['instrument_time_us']
            and all(contact[key] == pre[key] == post[key] == final[key] for key in COORDINATES))


def _matches_final_native_step(action, final, *, time_key, step_key):
    callback_time = action.get(time_key)
    step = action.get(step_key, 0.0)
    if (type(callback_time) not in (float, int) or type(step) not in (float, int)
            or not math.isfinite(callback_time) or not math.isfinite(step) or step < 0
            or action.get('instance') != final['instance']
            or any(action.get(key) != final[key] for key in COORDINATES)):
        return False
    final_time = final['instrument_time_us']
    return (final_time <= callback_time and
            (final_time >= callback_time - step or _close(final_time, callback_time - step)))


def _live_rf_deadline(outcome, phases, final, collected):
    request = outcome.get('request_boundary')
    before = phases.get('other_actions_before')
    after = phases.get('other_actions_after')
    if (not isinstance(request, Mapping) or request.get('reason') != 'absolute_deadline'
            or before is None or before.get('splat') != 0 or after is None or after.get('splat') != 1
            or before['instrument_time_us'] != outcome.get('deadline_instrument_time_us')
            or final['splat'] not in (None, 1) or not 0 < final['instance'] == before['instance']
            or collected.get('reason') != 'deadline' or outcome.get('native_preaction_contact') is not None):
        return False
    state = ('particle_id', 'ion', 'instrument_time_us', 'instance', *COORDINATES)
    def same_state(left, right):
        return all(left.get(key) == right.get(key) for key in state)

    identity = ('particle_id', 'ion', 'native_run', 'ion_run', 'raw_birth_us', 'source_origin_us')
    seq = before.get('capture_sequence')
    if (not same_state(request, before) or not same_state(after, before) or not same_state(collected, final)
            or any(before.get(key) is None or any(row.get(key) != before[key]
                for row in (phases['initialize'], after, final)) for key in identity)
            or type(seq) is not int or after.get('capture_sequence') != seq + 1
            or final.get('capture_sequence') != seq + 2):
        return False
    if same_state(before, final):
        return True
    # SIMION can record terminal state at the start of the last step after an
    # exact live endpoint triggers splat=1. Prove that link without moving either timestamp.
    step = before.get('raw_step_us')
    raw_time = before.get('raw_tof_us')
    return (type(step) in (int, float) and step > 0 and step == after.get('raw_step_us')
            and type(raw_time) in (int, float) and raw_time == after.get('raw_tof_us')
            and raw_time - step == final.get('raw_tof_us')
            and before['instrument_time_us'] - step == final['instrument_time_us'])


def _coordinates(row: Mapping[str, Any]) -> tuple[list[float], list[float], float]:
    values = [float(row[key]) for key in ('x_mm', 'y_mm', 'z_mm',
              'vx_mm_per_us', 'vy_mm_per_us', 'vz_mm_per_us', 'instrument_time_us')]
    if not all(math.isfinite(x) for x in values):
        raise ValueError('native state must contain finite 6D and experiment time')
    return [x * 1e-3 for x in values[:3]], [v * 1e3 for v in values[3:6]], values[6] * 1e-6


def _snapshot_matches_source(snapshot: Mapping[str, Any], row: Mapping[str, Any]) -> bool:
    return (_close(snapshot['instrument_time_us'], row['instrument_time_us']) and
            all(_close(snapshot[f'{axis}_mm'], row[f'position_{axis}_mm']) and
                _close(snapshot[f'v{axis}_mm_per_us'], row[f'velocity_{axis}_m_s'] / 1000)
                for axis in 'xyz'))


def _state_row(pid: int, species: str, state: Mapping[str, Any], *, backend_version: str) -> dict[str, Any]:
    position, velocity, time = _coordinates(state)
    return dict(particle_id=pid, species_id=species, position_m=position, velocity_m_s=velocity, time_s=time,
                physical_outcome='unknown', stop_reason='normal', component_id=None, electrode_id=None,
                surface_id=None, attribution_method='unavailable', attribution_status='unavailable', started=True,
                backend_version=backend_version, native_termination_code=None, native_entity_id=None, detail=None)


def _accepted_detector_contact(row, final, contact_step, contains):
    callback_time, step = contact_step
    start = row.get('step_start_instrument_time_us')
    end = row.get('step_end_instrument_time_us')
    before, after = row.get('signed_distance_before_mm'), row.get('signed_distance_after_mm')
    return (row['method'] == 'accepted_step_linear_interpolation' and row['direction'] == 'inward'
            and all(type(v) in (int, float) and math.isfinite(v) for v in (start, end, before, after))
            and type(step) in (int, float) and math.isfinite(step) and step > 0 and before > 0 >= after
            and start < row['instrument_time_us'] <= end
            and end == callback_time == final['instrument_time_us']
            and _close(start, callback_time - step)
            and all(row.get(f'step_end_{key}') == final[key] for key in COORDINATES)
            and contains(tuple(row[key] for key in ('x_mm', 'y_mm', 'z_mm'))) is True)


def native_result_rows(source_rows: Mapping[int, Mapping[str, Any]], collection: Mapping[str, Any], *,
                       backend_version: str, observation_bindings: Mapping[str, Mapping[str, Any]],
                       observation_times_us: Sequence[float], constants: Mapping[str, Any],
                       detector_instance: int | None, contact_attribution=None, contact_detector=None) -> dict[str, Any]:
    """Project verified SIMION births and native 6D observations into SI rows.

    Each plane ID requires an explicit physical binding. This projection does
    not materialize a public result or grant qualification.
    """
    if not isinstance(backend_version, str) or not backend_version:
        raise ValueError('native backend version is required')
    if not isinstance(constants, Mapping) or dict(constants) != dict(CONSTANTS):
        raise ValueError('native conversion requires the explicitly frozen supported constant set')
    detector_requested = any(isinstance(binding, Mapping) and binding.get('kind') == 'detector'
                             for binding in observation_bindings.values())
    if ((detector_requested and (type(detector_instance) is not int or detector_instance <= 0))
            or (detector_instance is not None and (type(detector_instance) is not int or detector_instance <= 0))):
        raise ValueError('detector workbench instance must be explicitly bound')
    ids = list(source_rows)
    if not ids or any(type(pid) is not int or pid <= 0 for pid in ids):
        raise ValueError('frozen source requires unique positive particle IDs')
    if collection.get('native_complete') is not True or collection.get('observation_complete') is False:
        raise ValueError('incomplete native execution or observation evidence')
    terminal = _unique(collection['native_terminals'], 'native terminals')
    taxonomy = _unique(collection['census']['terminal_taxonomy']['particle_outcomes'], 'terminal taxonomy')
    evidence = collection['terminal_evidence']
    if evidence.get('status') != 'recorded_v1':
        raise ValueError('verified V1 actual native birth/terminal evidence is required')
    raw = _unique(evidence['particle_evidence'], 'terminal evidence')
    if any(set(part) != set(ids) for part in (terminal, taxonomy, raw)):
        raise ValueError('source, terminal, taxonomy and actual birth identities must close')
    for name, binding in observation_bindings.items():
        if (not isinstance(name, str) or not name or set(binding) != {'component_id','surface_id','electrode_id','kind'}
                or not all(isinstance(binding[k], str) and binding[k] for k in ('component_id','surface_id'))
                or binding['kind'] not in {'detector','observation'}
                or (binding['electrode_id'] is not None and not isinstance(binding['electrode_id'], str))):
            raise ValueError('plane identity binding is incomplete or invalid')
    contact_bindings = {}
    if contact_detector is not None:
        if (detector_requested or not isinstance(contact_detector, Mapping)
                or set(contact_detector) != {'observation_ids', 'instance', 'electrode_id', 'contains'}
                or type(contact_detector['instance']) is not int or contact_detector['instance'] <= 0
                or not isinstance(contact_detector['electrode_id'], str) or not contact_detector['electrode_id']
                or not callable(contact_detector['contains']) or not callable(contact_attribution)):
            raise ValueError('contact detector requires one explicitly bound native slot and active aperture')
        selected = contact_detector['observation_ids']
        if (not isinstance(selected, Mapping) or set(selected) != set(ids)
                or any(type(pid) is not int or not isinstance(name, str) or name not in observation_bindings
                       for pid, name in selected.items())
                or len(set(selected.values())) != len(ids)):
            raise ValueError('contact detector requires distinct observations for the exact birth cohort')
        contact_bindings = {pid: observation_bindings[name] for pid, name in selected.items()}
        identities = {(row['component_id'], row['surface_id']) for row in contact_bindings.values()}
        if len(identities) != 1 or any(row['kind'] != 'observation' for row in contact_bindings.values()):
            raise ValueError('contact detector requires its exact accepted-step observation bindings')
    requested = list(observation_times_us)
    if any(type(t) not in (int, float) or not math.isfinite(t) for t in requested) or requested != sorted(set(requested)):
        raise ValueError('selected experiment times must be unique, finite and sorted')
    detector_records_present = 'plane_observations' in collection and 'canonical_events' in collection
    planes = collection.get('plane_observations', {'status': 'complete', 'rows': []})
    if planes.get('status') != 'complete':
        raise ValueError('plane observations are incomplete')
    by_particle: dict[int, list[tuple[Mapping[str, Any], Mapping[str, Any]]]] = {pid: [] for pid in ids}
    for row in planes['rows']:
        pid, name = row['particle_id'], row['observation_id']
        if pid not in by_particle or name not in observation_bindings or row['direction'] not in {'inward','outward'}:
            raise ValueError('plane observation identity/direction lacks its explicit binding')
        by_particle[pid].append((row, observation_bindings[name]))
    phase_origin = collection.get('mr_phase_origin')
    if phase_origin is not None and phase_origin['particle_id'] not in by_particle:
        raise ValueError('MR mirror turn references a foreign particle')
    samples = {}
    for row in collection.get('native_shared_states', []):
        pid, actual_time = row['particle_id'], row['instrument_time_us']
        target = actual_time
        if target not in requested and row.get('reason') == 'accepted_native_endpoint':
            matches = [time for time in requested if binary64_serialization_close(actual_time, time)]
            if len(matches) == 1:
                target = matches[0]
        key = (pid, target)
        if pid not in source_rows or target not in requested or key in samples:
            raise ValueError('native trajectory sample identity/time is undeclared or duplicate')
        if not source_rows[pid]['instrument_time_us'] <= actual_time <= terminal[pid]['instrument_time_us']:
            raise ValueError('native trajectory sample is outside the actual lifetime')
        samples[key] = row
    detector_events = _unique([row for row in collection.get('canonical_events', [])
                               if row.get('event') == 'detector_crossing'], 'native detector events')
    if not set(detector_events) <= set(ids):
        raise ValueError('native detector event references a foreign particle')
    initial_rows, terminal_rows, event_rows, sample_rows, missing_detector = [], [], [], [], []
    for pid in ids:
        source = source_rows[pid]
        if source.get('particle_id') != pid or source.get('parent_particle_id') is not None or source.get('generation') != 0:
            raise ValueError('only explicitly identified primary births are supported')
        record = raw[pid]['raw']
        phases = {item['event']: item for item in record['records']}
        if record.get('status') != 'recorded_v1' or len(phases) != len(record['records']):
            raise ValueError('native callback evidence is incomplete or duplicated')
        if 'initialize' not in phases or 'terminate' not in phases or not _snapshot_matches_source(phases['initialize'], source):
            raise ValueError('actual native birth differs from frozen source')
        native_terminal, final = terminal[pid], phases['terminate']
        if any(not _close(final[k], native_terminal[k]) for k in ('instrument_time_us','x_mm','y_mm','z_mm','vx_mm_per_us','vy_mm_per_us','vz_mm_per_us')) or final['instance'] != native_terminal['instance']:
            raise ValueError('terminal 6D callback differs from collected native terminal')
        species = source['species_id']
        mass = float(source['mass_amu']) * CONSTANTS['atomic_mass_constant_kg']
        charge_state, weight = source['charge_state'], float(source['particle_weight'])
        if type(charge_state) is not int or charge_state == 0 or mass <= 0 or not math.isfinite(mass) or not math.isfinite(weight) or weight <= 0:
            raise ValueError('native species mass/charge/weight invalid')
        start_p, start_v, start_t = _coordinates(phases['initialize'])
        initial_rows.append(dict(particle_id=pid, species_id=species, position_m=start_p, velocity_m_s=start_v,
                                 time_s=start_t, mass_kg=mass, charge_state=charge_state,
                                 charge_c=charge_state * CONSTANTS['elementary_charge_c'], weight=weight,
                                 parent_particle_id=None, lineage_status='primary_birth'))
        end_time = float(native_terminal['instrument_time_us'])
        if end_time < source['instrument_time_us']:
            raise ValueError('native terminal precedes actual birth')
        crossings = sorted(by_particle[pid], key=lambda entry: (entry[0]['instrument_time_us'], entry[0]['observation_id']))
        detection = [(row, binding) for row, binding in crossings if binding['kind'] == 'detector']
        native_detector = taxonomy[pid]['category'] == 'detector_crossing'
        if native_detector:
            if pid not in detector_events or native_terminal['instance'] != detector_instance:
                raise ValueError('native detector taxonomy lacks its bound detector instance/event')
            if detector_requested and len(detection) != 1:
                missing_detector.append(pid)
        elif pid in detector_events:
            raise ValueError('native detector event conflicts with terminal taxonomy')
        detected = native_detector and len(detection) == 1
        result = _state_row(pid, species, native_terminal, backend_version=backend_version)
        result['native_termination_code'] = None if final['splat'] is None else str(final['splat'])
        category = taxonomy[pid]['category']
        result['detail'] = 'native_category=' + str(category) + '; native_instance=' + str(native_terminal['instance'])
        outcome = taxonomy[pid]
        time_limit = category in {'programmatic_age_stop', 'programmatic_deadline_stop', 'timeout_splat'}
        if category == 'programmatic_age_stop':
            request = taxonomy[pid].get('request')
            # A late callback can bound a time stop, but cannot witness the exact deadline.
            if (isinstance(request, Mapping) and request.get('preaction_splat') == 0
                    and request.get('deadline_instrument_time_us') == request.get('callback_instrument_time_us')
                    == final['instrument_time_us'] and request.get('callback_instance') == final['instance']
                    and all(request.get('callback_' + key) == final[key] for key in COORDINATES)):
                result['detail'] += LIVE_DEADLINE_DETAIL
        elif category == 'programmatic_deadline_stop' and _live_rf_deadline(
                taxonomy[pid], phases, final, native_terminal):
            result['detail'] += LIVE_DEADLINE_DETAIL
            observed_time = taxonomy[pid]['deadline_instrument_time_us']
            if observed_time != final['instrument_time_us']:
                result['detail'] += f'; observed_live_instrument_time_us={observed_time:.17g}'
        contact_step = None
        surface_contact = escaped = False
        assembly = collection.get('tracing_kind') == 'assembly_pulse'
        before, after = (phases.get(name) for name in ('other_actions_before', 'other_actions_after'))
        contact = outcome.get('native_preaction_contact')
        if assembly and not native_detector and not detection and _assembly_native_contact(outcome, phases, native_terminal):
            surface_contact = True
            contact_step = (before['instrument_time_us'], before.get('raw_step_us'))
            result['detail'] += '; native_preaction_contact'
        elif (not assembly and not time_limit and outcome.get('terminal_event') == 'non_detector_splat'
                and isinstance(contact, Mapping) and contact.get('splat') == -1
                and final['splat'] in (None, -1)
                and _matches_final_native_step(contact, final, time_key='callback_instrument_time_us',
                                               step_key='callback_step_us')):
            surface_contact = True
            contact_step = (contact['callback_instrument_time_us'], contact.get('callback_step_us', 0.0))
        elif category in {'unknown_native_terminal', 'native_splat_observed'}:
            # Callback-only evidence covers Programs without analyzer-specific wire.
            # Assembly splats deliberately cannot use this fallback: their wire binds
            # contact order to the original terminal record.
            if (before is not None and after is not None and before['splat'] == after['splat']
                    and final['splat'] in (None, before['splat']) and all(
                        _matches_final_native_step(row, final, time_key='instrument_time_us', step_key='raw_step_us')
                        for row in (before, after))):
                if not assembly and before['splat'] == -1 and final['instance'] > 0:
                    surface_contact = True
                    contact_step = (before['instrument_time_us'], before.get('raw_step_us', 0.0))
                elif before['splat'] == -3 and final['instance'] == 0:
                    escaped = True
        if surface_contact:
            result['native_termination_code'] = '-1'
        elif escaped:
            result['native_termination_code'] = '-3'
        promoted = None
        if detected:
            binding = detection[0][1]
            result.update(component_id=binding['component_id'],
                          electrode_id=binding['electrode_id'], surface_id=binding['surface_id'],
                          attribution_method='declared_plane_observation', attribution_status='known')
        elif surface_contact and contact_attribution is not None:
            if attribution := contact_attribution(final):
                result.update(attribution, attribution_method='native_collision_pa_definition',
                              attribution_status='known')
            contact_binding = contact_bindings.get(pid)
            if contact_binding is not None and final['instance'] == contact_detector['instance']:
                if result['electrode_id'] is None:
                    missing_detector.append(pid)
                elif (result['component_id'], result['electrode_id']) == (
                        contact_binding['component_id'], contact_detector['electrode_id']):
                    accepted = [row for row, _ in crossings if row['observation_id'] == selected[pid]
                                and _accepted_detector_contact(row, final, contact_step, contact_detector['contains'])]
                    if len(accepted) == 1:
                        promoted = accepted[0]
                        result['surface_id'] = contact_binding['surface_id']
                    else:
                        missing_detector.append(pid)
        result['physical_outcome'], result['stop_reason'] = terminal_outcome(
            detected=detected or promoted is not None, surface_contact=surface_contact, time_limit=time_limit)
        if escaped:
            result['physical_outcome'] = 'escaped'
        terminal_rows.append(result)
        particle_events = []
        for row, binding in crossings:
            if (row['instrument_time_us'] < source['instrument_time_us'] or
                    (row['instrument_time_us'] > end_time and not
                     (category == 'programmatic_focus_stop' and _close(row['instrument_time_us'],end_time)))):
                raise ValueError('plane observation outside native lifetime')
            event = _state_row(pid, species, row, backend_version=backend_version)
            event.update(event_kind=binding['kind'],
                         crossing_direction=1 if row['direction'] == 'outward' else -1,
                         component_id=binding['component_id'], electrode_id=binding['electrode_id'],
                         surface_id=binding['surface_id'], attribution_method=row['method'], attribution_status='known')
            if row is promoted:
                event.update(event_kind='detector', electrode_id=result['electrode_id'])
            if row is promoted or (detected and binding['kind'] == 'detector'):
                event['physical_outcome'] = result['physical_outcome']
            particle_events.append(event)
        if phase_origin is not None and phase_origin['particle_id'] == pid:
            binding = observation_bindings[phase_origin['observation_id']]
            turn = _state_row(pid, species, phase_origin, backend_version=backend_version)
            turn.update(event_kind='mr_phase_origin', crossing_direction=0,
                        component_id=binding['component_id'], attribution_status='known',
                        attribution_method=phase_origin['localization'])
            particle_events.append(turn)
        for row in collection.get('mr_stripe_phase', ()):
            if row['particle_id'] != pid:
                continue
            binding = observation_bindings[row['observation_id']]
            event = _state_row(pid, species, row, backend_version=backend_version)
            event.update(event_kind=row['event_kind'], crossing_direction=row['crossing_direction'],
                         component_id=binding['component_id'], attribution_status='known',
                         attribution_method=row['localization'])
            particle_events.append(event)
        event_rows.extend(dict(event, event_sequence=index)
                          for index, event in enumerate(sorted(particle_events, key=lambda event: event['time_s']), start=1))
        for time in requested:
            if source['instrument_time_us'] <= time <= end_time:
                key = (pid, time)
                if key not in samples:
                    raise ValueError('selected native trajectory observation is missing')
                sample_rows.append((pid, *_coordinates(samples[key])))
    return dict(initial_rows=initial_rows, terminal_rows=terminal_rows, event_rows=event_rows,
        sample_rows=sample_rows, ids=ids, detector_requested=detector_requested or bool(contact_bindings),
        missing_detector=missing_detector, detector_records_present=detector_records_present)
