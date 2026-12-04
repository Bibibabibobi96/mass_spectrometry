"""Provider-derived scientific electrode drives, independent of any backend."""

import math
from typing import Any, Mapping
from collections.abc import Iterable

from msplatform.contracts.electrode_sources import physical_voltage_value


def _rf_common_dc(resolved: dict, source: dict) -> tuple[float, float]:
    return (physical_voltage_value(resolved, source['common_mode_pointer']),
            physical_voltage_value(resolved, source['dc_amplitude_pointer']))


def scientific_multipole_drive(resolved: dict) -> dict[str, dict]:
    """Project the provider's real physical RF/DC sources, without flight numerics."""
    from msplatform.components.rf_multipole.electrode_topology import build_electrode_topology

    result = {}
    for row in build_electrode_topology(resolved):
        source = row['voltage_source']
        if source['kind'] == 'static':
            value = dict(kind='static', voltage_v=physical_voltage_value(resolved, source['pointer']))
        else:
            drive = resolved['drive']
            polarity = 1 if source['rf_group'] == 1 else -1
            common, dc = _rf_common_dc(resolved, source)
            value = dict(kind='rf', common_mode_v=common,
                dc_v=polarity * dc, polarity=polarity,
                waveform=drive['waveform'], frequency_hz=drive['frequency_Hz'], phase_rad=drive['phase_rad'],
                rf_amplitude_v=drive['rf_amplitude_V_zero_to_peak_per_group'])
        result[row['electrode_group_id']] = value
    return result


def multipole_voltage_rows(
    resolved: dict, rows: Iterable[tuple[int, dict]],
) -> tuple[dict[int, float], dict[int, int]]:
    """Apply the one existing common/DC/polarity calculation in its original order."""
    carrier, groups = {}, {}
    for solver, source in rows:
        if source['kind'] == 'static':
            carrier[solver] = physical_voltage_value(resolved, source['pointer'])
        elif source['kind'] == 'rf_drive':
            common, dc = _rf_common_dc(resolved, source)
            group = source['rf_group']
            carrier[solver] = common + (dc if group == 1 else -dc)
            groups[solver] = group
        else:
            raise ValueError('physical electrode voltage source kind is unsupported')
    return carrier, groups


def _exact(value: Any, fields: set[str], label: str) -> None:
    if not isinstance(value, Mapping) or set(value) != fields:
        raise ValueError(f'{label} fields differ')


def _finite(value: Any, label: str) -> float:
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError(f'{label} must be finite')
    return float(value)


def validate_multipole_groups(groups: Mapping, expected: Mapping) -> None:
    _exact(groups, set(expected), 'model drive instances')
    for instance, expected_rows in expected.items():
        _exact(groups[instance], set(expected_rows), f'{instance} scientific groups')
        rf_contract = None
        for group, template in expected_rows.items():
            row = groups[instance][group]
            _exact(row, set(template), f'{instance}.{group} drive')
            if row['kind'] != template['kind']:
                raise ValueError(f'{instance}.{group}: physical drive kind differs')
            for key, value in row.items():
                if key not in {'kind', 'waveform'}:
                    _finite(value, f'{instance}.{group}.{key}')
            if row['kind'] == 'static' and template['voltage_v'] == 0. and group in {'common_ground', 'grounded_shell'}:
                if row['voltage_v'] != 0.:
                    raise ValueError('declared common ground must remain zero')
            if row['kind'] == 'pulse' and row['off_voltage_v'] != 0.:
                raise ValueError('selected OA policy requires all-zero OFF voltage')
            if row['kind'] == 'rf':
                if (row['waveform'] not in {'sine', 'cosine'} or row['frequency_hz'] <= 0
                        or row['rf_amplitude_v'] < 0 or row['polarity'] != template['polarity']):
                    raise ValueError('RF waveform/frequency/amplitude/polarity differs')
                contract = tuple(row[key] for key in ('waveform', 'frequency_hz', 'phase_rad', 'rf_amplitude_v'))
                if rf_contract is not None and rf_contract != contract:
                    raise ValueError('one RF provider requires one physical differential waveform')
                rf_contract = contract
