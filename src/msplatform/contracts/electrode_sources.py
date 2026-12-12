"""Shared physical electrode voltage and proven-contact contracts."""

import math
from typing import Any


GROUND_POTENTIAL_V = 0.0


def require_grounded_potential(value: Any, label: str) -> float:
    """Return 0 V or reject values that would expose a biased shield."""
    if (
        not isinstance(value, (int, float))
        or isinstance(value, bool)
        or not math.isfinite(float(value))
        or float(value) != GROUND_POTENTIAL_V
    ):
        raise ValueError(f"{label} must be exactly 0 V (grounded)")
    return GROUND_POTENTIAL_V


def physical_voltage_value(document: dict, pointer: str) -> float:
    """Read finite volts from an escaped pointer; reject missing or invalid values.

    This preserves the existing electrode lookup semantics and performs no I/O.
    """
    value: object = document
    for token in pointer.split('/')[1:]:
        token = token.replace('~1', '/').replace('~0', '~')
        if isinstance(value, dict) and token in value:
            value = value[token]
        elif isinstance(value, list) and token.isdecimal() and int(token) < len(value):
            value = value[int(token)]
        else:
            raise ValueError(f'physical electrode voltage source is missing: {pointer}')
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f'physical electrode voltage source is not finite: {pointer}')
    return float(value)

def validate_contact_voltages(contacts, groups):
    """Require an identical static potential on proven contacting groups."""
    for contact in contacts:
        values = [groups[side['instance_id']][side['electrode_group_id']]
                  for side in (contact['first'], contact['second'])]
        if any(value['kind'] != 'static' for value in values) or values[0]['voltage_v'] != values[1]['voltage_v']:
            raise ValueError('contacting conductor groups require exactly equal static voltages')
