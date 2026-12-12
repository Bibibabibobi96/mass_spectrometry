"""Physical static and pulse voltage rules for scientific OA electrode groups."""
from __future__ import annotations

import math
from typing import Any, Mapping


def _exact(value: Any, fields: set[str], label: str) -> None:
    if not isinstance(value, Mapping) or set(value) != fields:
        raise ValueError(f'{label} fields differ')


def _finite(value: Any, label: str) -> float:
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError(f'{label} must be finite')
    return float(value)


def validate_oa_drive(drive: Mapping[str, Any], mappings: Mapping) -> bool:
    """Validate the authored OA voltage program, including whether it requires pulse timing."""
    if not isinstance(drive, Mapping):
        raise ValueError('independent OA drive requires explicit clock and groups')
    _exact(drive, {'groups', 'clock'} | ({'pulse'} if 'pulse' in drive else set()), 'independent OA model drive')
    group_drives = drive['groups']
    _exact(group_drives, set(mappings), 'independent OA drive instances')
    pulsed = False
    for instance, groups in mappings.items():
        _exact(group_drives[instance], set(groups), f'{instance} scientific groups')
        for group in groups:
            row = group_drives[instance][group]
            if not isinstance(row, Mapping) or row.get('kind') not in {'static', 'pulse'}:
                raise ValueError('independent OA groups require static or pulse drives')
            pulse = row['kind'] == 'pulse'
            _exact(row, {'kind', 'off_voltage_v', 'on_voltage_v'} if pulse else {'kind', 'voltage_v'},
                f'{instance}.{group} drive')
            for key, value in row.items():
                if key != 'kind':
                    _finite(value, f'{instance}.{group}.{key}')
            if group == 'grounded_shield' and (pulse or row['voltage_v'] != 0.):
                raise ValueError('declared grounded shield must remain static zero')
            pulsed |= pulse
    if pulsed != ('pulse' in drive):
        raise ValueError('independent OA pulse timing must match its actual pulse groups')
    return pulsed
