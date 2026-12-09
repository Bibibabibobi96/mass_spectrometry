"""Read historical bare-mirror SIMION period observations without execution."""
from __future__ import annotations

import math
import re
from pathlib import Path

from msplatform.contracts.machine_contracts import ContractError


PERIOD_EVENT = re.compile(
    r"MRTOF_MIRROR_PERIOD ion=(?P<ion>\d+) target_energy_ev=(?P<energy>[-+0-9.eE]+) "
    r"period_us=(?P<period>[-+0-9.eE]+) turns=(?P<turns>\d+) "
    r"x_mm=(?P<x>[-+0-9.eE]+) y_mm=(?P<y>[-+0-9.eE]+) z_mm=(?P<z>[-+0-9.eE]+) "
    r"vx_mm_us=(?P<vx>[-+0-9.eE]+) vy_mm_us=(?P<vy>[-+0-9.eE]+) "
    r"vz_mm_us=(?P<vz>[-+0-9.eE]+)"
)
FLY_COMPLETED = re.compile(
    r"(?:^|,)(?:Fly'm complete\. Splats:|Fly completed\.)\s*(?P<splats>\d+)(?:\s+splats)?",
    re.MULTILINE,
)


_ENERGY_FIELDS = frozenset(('reference_energy_ev', 'launch_energy_ev', 'nominal_readback_delta_ev', 'relativity'))


def _fields(line: str) -> dict[str, str]:
    result = {}
    for token in line.split():
        key, separator, value = token.partition('=')
        if not separator or not key or not value or key in result:
            raise ContractError('native observation field is malformed or duplicated')
        result[key] = value
    return result


def _energy_reference(fields: dict[str, str], nominal: float) -> dict[str, float | int]:
    if not _ENERGY_FIELDS.issubset(fields):
        raise ContractError('native launch energy reference is incomplete')
    try:
        result = {key: int(fields[key]) if key == 'relativity' else float(fields[key]) for key in _ENERGY_FIELDS}
    except (ValueError, TypeError) as error:
        raise ContractError('native launch energy reference has invalid fields') from error
    reference, actual, delta = (result[key] for key in
                                ('reference_energy_ev', 'launch_energy_ev', 'nominal_readback_delta_ev'))
    # The frozen native launch readback contract retains its 1e-9 eV bound;
    # reference is computed independently of the observed particle velocity.
    if (not all(math.isfinite(value) for value in (nominal, reference, actual, delta))
            or reference < 0 or actual < 0 or result['relativity'] not in (0, 1)
            or delta != reference - nominal or abs(actual - reference) > 1e-9):
        raise ContractError('native launch energy differs from independent reference')
    return result


def _require_completion(text: str, *, particle_count: int, prefix: str) -> None:
    if prefix + '_TIMEOUT' in text or prefix + '_TERMINAL' in text:
        raise ContractError('native observation reports an incomplete terminal particle')
    completion = list(FLY_COMPLETED.finditer(text))
    if len(completion) != 1 or int(completion[0].group('splats')) != particle_count:
        raise ContractError('native observation did not terminate the complete probe cohort')


def read_period_events(log_path: Path, *, particle_count: int,
                       require_energy_reference: bool = False) -> dict[int, dict[str, float | int]]:
    """Decode the native log and require complete, unique native termination."""
    text = log_path.read_text(encoding="utf-8-sig")
    if require_energy_reference:
        _require_completion(text, particle_count=particle_count, prefix='MRTOF_MIRROR_PERIOD')
        expected = {'ion', 'target_energy_ev', 'period_us', 'turns', 'x_mm', 'y_mm', 'z_mm',
                    'vx_mm_us', 'vy_mm_us', 'vz_mm_us'}
        events = {}
        for line in re.findall(r'MRTOF_MIRROR_PERIOD\s+([^\r\n]+)', text):
            fields = _fields(line)
            if set(fields) != expected | _ENERGY_FIELDS:
                raise ContractError('native period observation fields differ')
            try:
                ion, turns = int(fields['ion']), int(fields['turns'])
                numeric = {key: float(fields[key]) for key in expected - {'ion', 'turns'}}
            except ValueError as error:
                raise ContractError('native period observation has invalid fields') from error
            if (ion in events or turns != 2 or not all(math.isfinite(value) for value in numeric.values())
                    or numeric['period_us'] <= 0 or numeric['vz_mm_us'] <= 0):
                raise ContractError('native period observation identity or values differ')
            event = dict(particle_id=ion, target_energy_ev=numeric.pop('target_energy_ev'),
                         period_us=numeric.pop('period_us'), turns=turns)
            event.update({'return_' + key: value for key, value in numeric.items()})
            event.update(_energy_reference(fields, event['target_energy_ev']))
            events[ion] = event
        if set(events) != set(range(1, particle_count + 1)):
            raise ContractError('native period observations do not cover the probe cohort')
        return events
    completion = list(FLY_COMPLETED.finditer(text))
    if len(completion) != 1 or int(completion[0].group("splats")) != particle_count:
        raise ContractError("mirror period flight did not terminate the complete probe cohort")
    events: dict[int, dict[str, float | int]] = {}
    for match in PERIOD_EVENT.finditer(text):
        ion = int(match.group("ion"))
        if ion in events:
            raise ContractError(f"duplicate mirror period event for ion {ion}")
        events[ion] = {
            "particle_id": ion,
            "target_energy_ev": float(match.group("energy")),
            "period_us": float(match.group("period")),
            "turns": int(match.group("turns")),
            "return_x_mm": float(match.group("x")),
            "return_y_mm": float(match.group("y")),
            "return_z_mm": float(match.group("z")),
            "return_vx_mm_us": float(match.group("vx")),
            "return_vy_mm_us": float(match.group("vy")),
            "return_vz_mm_us": float(match.group("vz")),
        }
    return events


def read_native_l1_events(log_path: Path, *, contract: dict) -> dict:
    """Decode stopped native returns; this observation does not grant scientific qualification."""
    particles = contract.get('particles')
    if not isinstance(particles, list) or len(particles) != 10:
        raise ContractError('native L1 probe requires its ten frozen particles')
    by_id = {}
    for row in particles:
        if not isinstance(row, dict) or type(row.get('particle_id')) is not int or row['particle_id'] in by_id:
            raise ContractError('native L1 probe particle identity is invalid')
        by_id[row['particle_id']] = row
    text = log_path.read_text(encoding='utf-8-sig')
    _require_completion(text, particle_count=len(by_id), prefix='MRTOF_NATIVE_L1')
    expected = {'ion', 'phase', 'direction_z', 'probe_kind', 'energy_ev', 'time_us', 'turns',
                'x_mm', 'y_mm', 'vx_mm_us', 'vy_mm_us', 'vz_mm_us'}
    events = {}
    for match in re.finditer(r'^MRTOF_NATIVE_L1\s+([^\r\n]+)', text, re.MULTILINE):
        fields = _fields(match.group(1))
        if set(fields) != expected | _ENERGY_FIELDS:
            raise ContractError('native L1 observation fields differ')
        try:
            ion, direction, turns = (int(fields[key]) for key in ('ion', 'direction_z', 'turns'))
            values = {key: float(fields[key]) for key in ('energy_ev', 'time_us', 'x_mm', 'y_mm',
                                                           'vx_mm_us', 'vy_mm_us', 'vz_mm_us')}
        except ValueError as error:
            raise ContractError('native L1 observation has invalid fields') from error
        phase = fields['phase']
        source = by_id.get(ion)
        if (source is None or phase not in ('first_return', 'full_return') or (ion, phase) in events
                or direction not in (-1, 1) or direction != source.get('direction_z')
                or fields['probe_kind'] != source.get('probe_kind')
                or turns != (1 if phase == 'first_return' else 2)
                or not all(math.isfinite(value) for value in values.values()) or values['time_us'] <= 0
                or values['energy_ev'] != source.get('energy_ev')
                or values['vz_mm_us'] * direction * (-1 if phase == 'first_return' else 1) <= 0):
            raise ContractError('native L1 observation differs from its frozen source or return phase')
        values.update(_energy_reference(fields, float(source['energy_ev'])))
        events[ion, phase] = dict(particle_id=ion, phase=phase, turns=turns, **values)
    if set(events) != {(ion, phase) for ion in by_id for phase in ('first_return', 'full_return')}:
        raise ContractError('native L1 observations do not cover both returns of every particle')
    for ion in by_id:
        first, full = events[ion, 'first_return'], events[ion, 'full_return']
        if full['time_us'] <= first['time_us'] or any(first[key] != full[key] for key in _ENERGY_FIELDS):
            raise ContractError('native L1 return order or energy references differ')
    return events
