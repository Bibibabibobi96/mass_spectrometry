"""Original finite OA pulse voltage projection and absolute observation-time policy."""
from __future__ import annotations

import math
from msplatform.io.strict_json import require_number

def project_role_voltages(table: dict, source_binding: dict, target_binding: dict) -> dict:
    """Project the existing actual electrical table without recomputing volts."""
    result = {}
    consumed = set()
    if set(source_binding) != set(target_binding):
        raise ValueError("source and static OA electrode roles differ")
    for role, source_ids in source_binding.items():
        target_ids = target_binding[role]
        if role != "accelerator_ring_ids":
            source_ids, target_ids = [source_ids], [target_ids]
        if len(source_ids) != len(target_ids):
            raise ValueError("source and static OA ring counts differ")
        for source_id, target_id in zip(source_ids, target_ids, strict=True):
            consumed.add(str(source_id))
            result[str(target_id)] = require_number(table[str(source_id)], "electrode voltage")
    if set(table) != consumed or len(result) != len(consumed):
        raise ValueError("actual OA voltage table does not cover its physical electrodes exactly")
    return result


def finite_pulse_condition(*, states, source_binding, target_binding, static_on_voltages_v,
                           pulse, source_time, observation_times_us):
    """Keep the recorded OFF/ON authority and both real pulse edges unchanged."""
    off = project_role_voltages(states["off_voltages_v"], source_binding, target_binding)
    on = project_role_voltages(states["operating_voltages_v"], source_binding, target_binding)
    if (states.get("pulse_voltage_policy_id") != "all_accelerator_electrodes_zero_before_pulse_v1"
            or any(value != 0 for value in off.values()) or on != static_on_voltages_v):
        raise ValueError("actual OA ON/OFF voltage authority differs from the static field")
    on_time = require_number(pulse["time_us"], "pulse on time")
    off_time = on_time + require_number(pulse["width_us"], "pulse width", minimum=0.0, strict_minimum=True)
    times = observation_times_us
    if not isinstance(times, list) or not times:
        raise ValueError("explicit observation times required")
    times = [require_number(value, "observation time") for value in times]
    if (source_time > on_time or not math.isfinite(off_time) or times[0] != source_time
            or any(right <= left for left, right in zip(times, times[1:]))
            or on_time not in times or off_time not in times or times[-1] <= off_time):
        raise ValueError("observation times must preserve source time and both pulse edges")
    return dict(off_voltages_v=off,on_voltages_v=on,on_us=on_time,off_us=off_time,observation_times_us=times)


def admitted_pulse_source_rows(selection: dict) -> dict:
    """Project validated 6D states for the current paired-pulse request.

    This request currently supports one +1 species; that limit is not a
    general OA or solver particle restriction. Velocity converts mm/us to m/s.
    """
    from msplatform.contracts.particle_physics import kinetic_energy_ev

    rows, species = [], None
    for row in selection['rows']:
        pid = row['particle_id']
        original = selection['states'][pid]
        mass, charge = original['mass_amu'], original['charge_state']
        if type(mass) not in (int, float) or not math.isfinite(mass) or mass <= 0 or charge != 1 or type(charge) is not int:
            raise ValueError('current Cartesian pulse source requires a finite positive mass and charge +1')
        if species is None:
            species = (mass, charge)
        elif species != (mass, charge):
            raise ValueError('current Cartesian pulse source requires one explicit species')
        def finite(name):
            value = float(row[name])
            if not math.isfinite(value):
                raise ValueError(f'canonical event {name} must be finite')
            return value
        position = tuple(finite(f'{axis}_mm') for axis in 'xyz')
        velocity = tuple(1000 * finite(f'v{axis}_mm_per_us') for axis in 'xyz')
        energy = finite('kinetic_energy_eV')
        if not math.isclose(kinetic_energy_ev(mass, *velocity), energy, rel_tol=2e-6, abs_tol=1e-6):
            raise ValueError(f'particle {pid} velocity and kinetic energy disagree')
        rows.append(dict(particle_id=pid, mass_amu=mass, charge_state=charge,
            **dict(zip(('x_mm','y_mm','z_mm'),position,strict=True)),
            **dict(zip(('vx_m_per_s','vy_m_per_s','vz_m_per_s'),velocity,strict=True)),
            kinetic_energy_eV=energy))
    if species is None:
        raise ValueError('current Cartesian pulse source cannot be empty')
    return dict(rows=rows, mass_amu=species[0], charge_state=species[1])
