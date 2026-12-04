"""Recorded terminal facts and cause-conservative scientific reconciliation."""
from __future__ import annotations

import copy
import math
from collections.abc import Mapping

EVENTS = ('initialize', 'other_actions_before', 'other_actions_after', 'terminate')
COORDINATES = ('x_mm', 'y_mm', 'z_mm', 'vx_mm_per_us', 'vy_mm_per_us', 'vz_mm_per_us')
CLOCKS = ('raw_birth_us', 'raw_tof_us', 'raw_step_us', 'source_origin_us',
          'pipeline_clock_us', 'instrument_time_us')
UNITS = {'time': 'us', 'position': 'mm', 'velocity': 'mm/us'}


def validate_terminal_snapshot(value):
    if not isinstance(value, Mapping):
        raise ValueError('terminal snapshot must be an object')
    row = dict(value)
    for name in ('particle_id', 'ion', 'capture_sequence'):
        if name in row and (type(row[name]) is not int or row[name] < (0 if name == 'capture_sequence' else 1)):
            raise ValueError('invalid terminal ' + name)
    for name in ('ion_run', 'instance', 'splat', 'grouped'):
        if name in row and row[name] is not None and type(row[name]) is not int:
            raise ValueError('invalid terminal ' + name)
    if row.get('instance') is not None and row['instance'] < 0:
        raise ValueError('invalid terminal instance')
    if row.get('ion_run') is not None and row['ion_run'] < 1:
        raise ValueError('invalid terminal ion_run')
    if row.get('grouped') not in (None, 0, 1):
        raise ValueError('invalid terminal grouped')
    if 'native_run' in row and (not isinstance(row['native_run'], str) or not row['native_run']):
        raise ValueError('invalid terminal native_run')
    if 'event' in row and row['event'] not in EVENTS:
        raise ValueError('invalid terminal event')
    for name in (*CLOCKS, *COORDINATES):
        if name in row and row[name] is not None and (type(row[name]) not in (int, float) or not math.isfinite(row[name])):
            raise ValueError('nonfinite or invalid terminal ' + name)
    return copy.deepcopy(row)



def reconcile_terminal_evidence(terminal: Mapping, pre_action: Mapping | None = None,
                                post_action: Mapping | None = None, request: Mapping | None = None,
                                native_event: Mapping | None = None) -> dict:
    """Preserve recorded facts and report relationships without assigning cause."""
    values = [None if x is None else validate_terminal_snapshot(x) for x in (terminal, pre_action, post_action, request, native_event)]
    terminal, pre, post, request, native = values
    if terminal is None:
        raise ValueError('terminal snapshot required')
    for key in ('particle_id', 'ion', 'native_run', 'ion_run'):
        seen = [x[key] for x in values if x is not None and key in x and x[key] is not None]
        if len(set(seen)) > 1:
            raise ValueError('terminal evidence identity differs: ' + key)
    sequences = [x['capture_sequence'] for x in values if x is not None and 'capture_sequence' in x]
    if len(set(sequences)) != len(sequences):
        raise ValueError('duplicate terminal capture sequence')
    def relation(row):
        if row is None:
            return 'absent'
        a, b = row.get('instrument_time_us'), terminal.get('instrument_time_us')
        return 'unavailable' if a is None or b is None else ('before' if a < b else 'after' if a > b else 'equal')
    def exact(row, keys):
        if row is None:
            return 'absent'
        if any(row.get(k) is None or terminal.get(k) is None for k in keys):
            return 'unavailable'
        return 'equal' if all(row[k] == terminal[k] for k in keys) else 'different'
    before = None if pre is None else pre.get('splat')
    after = None if post is None else post.get('splat')
    changed = None if before is None or after is None else before == 0 and after != 0
    return {'physical_cause': 'unknown', 'observation_status': 'not_supplied', 'terminal_6d_complete': all(terminal.get(k) is not None for k in COORDINATES),
            'raw_clock_available': {k: terminal.get(k) is not None for k in CLOCKS},
            'pre_action_time_relation': relation(pre), 'post_action_time_relation': relation(post),
            'pre_action_6d': exact(pre, COORDINATES), 'post_action_6d': exact(post, COORDINATES),
            'pre_action_instance': exact(pre, ('instance',)), 'post_action_instance': exact(post, ('instance',)),
            'native_splat_before': before, 'native_splat_after': after, 'program_changed_stop': changed,
            'program_changed_stop_scope': 'retained_other_actions_pair_only',
            'facts': dict(terminal=terminal, pre_action=pre, post_action=post, request=request, native_event=native)}



def attach_terminal_facts(result: dict, recorded: Mapping[int, Mapping]) -> dict:
    """Reconcile admitted terminal facts against the collected scientific states."""
    terminals = {row['particle_id']: row for row in result['native_terminals']}
    if set(recorded) != set(terminals):
        raise ValueError('raw terminal evidence cohort differs')
    outcomes = {row['particle_id']: row for row in result.get('census', {}).get(
        'terminal_taxonomy', {}).get('particle_outcomes', [])}
    facts = []
    classification_changed = False
    for pid, evidence in recorded.items():
        phases = {row['event']: row for row in evidence['records']}
        terminal = phases['terminate']
        observed = terminals[pid]
        # Both producers serialize the same native terminate reads at %.17g.
        for key in ('instrument_time_us', *COORDINATES):
            if terminal[key] is None or terminal[key] != observed[key]:
                raise ValueError(f'particle {pid}: terminal wire/native state differs: {key}')
        if terminal['instance'] != observed['instance']:
            raise ValueError(f'particle {pid}: terminal wire/native instance differs')
        reconciliation = reconcile_terminal_evidence(terminal,
            phases.get('other_actions_before'), phases.get('other_actions_after'))
        outcome = outcomes.get(pid)
        if outcome is not None:
            if outcome['category'] == 'programmatic_focus_stop':
                before,after=phases.get('other_actions_before'),phases.get('other_actions_after')
                endpoint=outcome.get('focus_action_endpoint',{})
                if (not isinstance(before,dict) or not isinstance(after,dict) or before['splat']!=0 or after['splat']!=1
                        or after['instance']!=terminal['instance']
                        or any(before[key]!=after[key] for key in ('instrument_time_us','instance',*COORDINATES))
                        or any(after[key]!=endpoint.get(key) for key in ('instrument_time_us',*COORDINATES))):
                    raise ValueError(f'particle {pid}: focus stop lacks matching native action and terminal endpoint')
            outcome['terminal_position_mm'] = {axis: terminal[axis + '_mm'] for axis in 'xyz'}
            outcome['terminal_velocity_mm_per_us'] = {
                axis: terminal['v' + axis + '_mm_per_us'] for axis in 'xyz'}
            before = reconciliation['native_splat_before']
            native_splat = (outcome['category'] == 'unknown_native_terminal'
                and type(before) is int and before != 0
                and before == reconciliation['native_splat_after']
                and reconciliation['program_changed_stop'] is False)
            if native_splat:
                outcome.update(category='native_splat_observed',
                    termination_reason='native_splat_before_program_action',
                    native_splat_code=before,
                    native_splat_code_source='retained_other_actions_pair',
                    physical_cause='not_resolved_from_splat_code_alone')
                if outcome.get('terminal_splat_availability') == 'not_read':
                    outcome['terminal_splat_availability'] = 'not_readable_at_terminate'
                classification_changed = True
        facts.append(dict(particle_id=pid, raw=evidence, reconciliation=reconciliation))
    if outcomes:
        counts = {}
        for outcome in outcomes.values():
            category = outcome['category']
            counts[category] = counts.get(category, 0) + 1
        result['census']['terminal_taxonomy']['category_counts'] = dict(sorted(counts.items()))
    result['terminal_evidence'] = dict(schema_version=1, status='recorded_v1', units=dict(UNITS),
        particle_evidence=facts, classification_changed=classification_changed)
    return result


def classify_tracing_terminals(ordered, *, births, terminals, focus_stops, cuts, ends,
                               deadlines, strict_birth_and_observations, contacts, observation):
    """Retain exhaustive request/endpoint categories without assigning unknown loss."""
    outcomes=[]
    for pid in ordered:
        terminal=terminals[pid]
        if terminal['instrument_time_us']<births[pid]['instrument_time_us']:raise ValueError('RF terminal precedes actual start')
        if pid in focus_stops:
            if terminal['reason']!='unknown' or pid in cuts or pid in ends:
                raise ValueError('OA focus stop conflicts with native terminal reason')
            category='programmatic_focus_stop'
        elif terminal['reason']=='deadline':
            if pid not in ends or ends[pid]['instrument_time_us']<deadlines[pid]:raise ValueError('RF deadline stop lacks request boundary evidence')
            category='unknown_native_terminal' if strict_birth_and_observations and pid in contacts else 'programmatic_deadline_stop'
        elif terminal['reason']=='accepted_cut':
            if pid not in cuts:raise ValueError('RF cut terminal lacks actual accepted-step plane evidence')
            if cuts[pid]['event_instrument_time_us']>deadlines[pid]:raise ValueError('RF accepted cut exceeds original deadline')
            category='handoff_cut_stop'
        else:
            if pid in cuts or pid in ends:raise ValueError('RF unknown terminal conflicts with explicit stopped endpoint')
            category='unknown_native_terminal'
        outcome=dict(particle_id=pid,category=category,instance_id=terminal['instance'],
            terminal_instrument_time_us=terminal['instrument_time_us'])
        if pid in focus_stops:
            plane=next(row for row in observation['rows'] if row['particle_id']==pid and row['observation_id']=='oa_focus_plane')
            outcome['focus_terminal_mode']=focus_stops[pid]['mode']
            outcome['focus_action_endpoint']={key:plane['step_end_'+key] for key in ('instrument_time_us','x_mm','y_mm','z_mm','vx_mm_per_us','vy_mm_per_us','vz_mm_per_us')}
        if terminal['reason']=='deadline':outcome['request_boundary']=copy.deepcopy(ends[pid])
        else:outcome['accepted_endpoint']=copy.deepcopy(cuts.get(pid))
        outcomes.append(outcome)
    return outcomes
