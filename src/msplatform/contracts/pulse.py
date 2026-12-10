"""Pure pulse authoring and field-reference projection."""
from __future__ import annotations

import copy
import math
import sys
from collections.abc import Mapping
from typing import Any


def field_reference_drive(drive: Mapping[str, Any]) -> dict:
    """Derive one fixed OFF/ON field model without selecting the final pulse time."""
    result = copy.deepcopy(dict(drive))
    pulse = result.get("pulse")
    if not isinstance(pulse, dict) or pulse.get("mode") != "discover":
        return result
    if set(pulse) != {"mode", "width_us", "candidate_times_us"}:
        raise ValueError("discovery pulse fields differ")
    width, times = pulse["width_us"], pulse["candidate_times_us"]
    if (type(width) not in (int, float) or not math.isfinite(width) or width <= 0
            or not isinstance(times, list) or not times
            or any(type(t) not in (int, float) or not math.isfinite(t) or not math.isfinite(t + width)
                   or t + width <= t for t in times)
            or any(a >= b for a, b in zip(times, times[1:]))):
        raise ValueError("discovery requires finite ordered candidate times and a positive pulse width")
    result["pulse"] = {"mode": "timed", "time_us": times[0], "width_us": width}
    return result


def validate_pulse_timing(pulse: Mapping[str, Any]) -> None:
    """Require the authored held or finite timed pulse, with a representable end."""
    if not isinstance(pulse, Mapping) or pulse.get('mode') not in {'timed', 'held_off', 'held_on'}:
        raise ValueError('model pulse mode is unsupported')
    expected = {'mode', 'time_us', 'width_us'} if pulse['mode'] == 'timed' else {'mode'}
    if set(pulse) != expected:
        raise ValueError('model pulse fields differ')
    if pulse['mode'] == 'timed':
        for key in ('time_us', 'width_us'):
            if type(pulse[key]) not in (int, float) or not math.isfinite(pulse[key]):
                raise ValueError('pulse '+key+' must be finite')
        start, width = (float(pulse[key]) for key in ('time_us', 'width_us'))
        if width <= 0 or not math.isfinite(start + width) or start + width <= start:
            raise ValueError('pulse width/end must be positive and finite')


def _finite_voltage_value(value: Any) -> bool:
    return type(value) in (int, float) and -sys.float_info.max <= value <= sys.float_info.max


def voltage_waveform_study(waveform: Mapping[str, Any]) -> str:
    """Validate a prescribed electrode voltage; return the required field study."""
    if not isinstance(waveform, Mapping):
        raise ValueError('voltage waveform must be an object')
    kind = waveform.get('kind')
    if kind == 'constant' and set(waveform) == {'kind', 'voltage_v'}:
        if _finite_voltage_value(waveform['voltage_v']):
            return 'stationary'
    elif kind == 'pulse' and set(waveform) == {
        'kind', 'off_v', 'on_v', 'start_us', 'width_us', 'rise_us', 'fall_us',
    }:
        if all(_finite_voltage_value(value) for key, value in waveform.items() if key != 'kind'):
            start, width = float(waveform['start_us']), float(waveform['width_us'])
            rise, fall = waveform['rise_us'], waveform['fall_us']
            end = start + width
            if (math.isfinite(end) and end > start and rise >= 0 and fall >= 0
                    and rise + fall <= width
                    and (not rise or start < start + rise <= end)
                    and (not fall or start <= end - fall < end)):
                return 'stationary' if waveform['off_v'] == waveform['on_v'] else 'transient'
    elif kind == 'sine' and set(waveform) == {'kind', 'offset_v', 'amplitude_v', 'frequency_hz', 'phase_rad'}:
        if all(_finite_voltage_value(value) for key, value in waveform.items() if key != 'kind'):
            offset, amplitude = waveform['offset_v'], waveform['amplitude_v']
            if (amplitude >= 0 and waveform['frequency_hz'] > 0
                    and _finite_voltage_value(offset + amplitude) and _finite_voltage_value(offset - amplitude)):
                return 'stationary' if amplitude == 0 else 'transient'
    elif kind == 'table' and set(waveform) == {'kind', 'times_us', 'voltages_v', 'extrapolation'}:
        times, volts = waveform['times_us'], waveform['voltages_v']
        if (isinstance(times, list) and isinstance(volts, list) and len(times) == len(volts) >= 2
                and all(_finite_voltage_value(value) for value in times)
                and all(_finite_voltage_value(value) for value in volts)
                and all(a < b and _finite_voltage_value(b - a) for a, b in zip(times, times[1:]))
                and waveform['extrapolation'] in ('hold', 'error')):
            return 'stationary' if all(v == volts[0] for v in volts[1:]) else 'transient'
    raise ValueError('invalid prescribed electrode voltage waveform')


def voltage_drive_study(waveforms) -> str:
    """One varying group selects a transient field in the same model."""
    studies = {voltage_waveform_study(waveform) for waveform in waveforms}
    if not studies:
        raise ValueError('an electrode drive requires at least one group')
    return 'transient' if 'transient' in studies else 'stationary'


def pulse_voltage_waveform(pulse: Mapping[str, Any], *, off_v: float, on_v: float) -> dict:
    """Project the existing resolved pulse clock and actual electrode voltages."""
    validate_pulse_timing(pulse)
    if not _finite_voltage_value(off_v) or not _finite_voltage_value(on_v):
        raise ValueError('pulse endpoint voltages must be finite')
    if pulse['mode'] != 'timed' or off_v == on_v:
        return {'kind': 'constant', 'voltage_v': on_v if pulse['mode'] == 'held_on' else off_v}
    return {'kind': 'pulse', 'off_v': off_v, 'on_v': on_v, 'start_us': pulse['time_us'],
            'width_us': pulse['width_us'], 'rise_us': 0, 'fall_us': 0}


def project_pulsed_voltage_groups(pulse, *, groups, off_rows, on_rows) -> list[dict]:
    """Bind the normalized voltage waveforms to exact geometry order, not row position."""
    def keyed(rows):
        result = {(row['instance_id'], row['electrode_group_id']): row['voltage_v'] for row in rows}
        if len(result) != len(rows):
            raise ValueError('voltage endpoint rows require unique electrode group identities')
        return result

    off, on = keyed(off_rows), keyed(on_rows)
    order = [(row['instance_id'], row['electrode_group_id']) for row in groups]
    if len(set(order)) != len(order) or set(order) != off.keys() or set(order) != on.keys():
        raise ValueError('voltage endpoint rows must cover the exact geometry electrode groups')
    return [{'instance_id': instance, 'electrode_group_id': group,
             'waveform': pulse_voltage_waveform(pulse, off_v=off[instance, group], on_v=on[instance, group])}
            for instance, group in order]
