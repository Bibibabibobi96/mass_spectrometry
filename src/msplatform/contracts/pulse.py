"""Pure pulse authoring and field-reference projection."""
from __future__ import annotations

import copy
import math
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
