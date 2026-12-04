"""Compute the recorded N1 prism handoff observation without file ownership."""

import math

from msplatform.analysis.oa_mr_trial import _prism_handoff_event_prefix
from msplatform.components.multi_reflection_tof.prism_handoff import (
    observation_from_simion_events,
    prism_handoff_residuals,
)
from msplatform.contracts.particle_physics import kinetic_energy_ev


def centroid_event_rows(events, *, mass_amu):
    """Calculate the original probe's per-axis energies and signed yz angle."""
    position = [f'{axis}_mm' for axis in 'xyz']
    velocity_keys = [f'v{axis}_mm_us' for axis in 'xyz']
    result = []
    for event in events:
        if not all(key in event for key in (*position, *velocity_keys)):
            continue
        velocity = [float(event[key]) * 1000 for key in velocity_keys]
        axes = {f'E{axis}_eV': kinetic_energy_ev(mass_amu,
                *(velocity[i] if i == j else 0 for i in range(3)))
                for j, axis in enumerate('xyz')}
        result.append(dict(event=event['kind'], instrument_time_us=event['t_us'],
            **{key: event[key] for key in (*position, *velocity_keys)}, **axes,
            K_eV=kinetic_energy_ev(mass_amu, *velocity),
            signed_angle_yz_degrees=math.degrees(math.atan2(velocity[1], velocity[2]))))
    return result


def centroid_probe_handoff(events, source, *, target_positive_mirror_turn_y_mm,
                           target_low_field_tangent_ratio_vy_over_vz):
    """Project a verified particle-1 event sequence onto the original two targets.

    Incomplete or invalid handoffs retain their reason; this calculation does
    not authenticate the input, qualify a population, or evaluate a potential.
    """
    stage = {'status': 'incomplete', 'particle_id': 1}
    try:
        measured = observation_from_simion_events(_prism_handoff_event_prefix(events), source, ion_number=1)
        residuals = dict(prism_handoff_residuals(measured,
            target_positive_mirror_turn_y_mm=target_positive_mirror_turn_y_mm,
            target_tangent_ratio_vy_over_vz=target_low_field_tangent_ratio_vy_over_vz))
        stage.update(status='observed', residuals=residuals,
            p2_low_field_reference_state=dict(position_mm=measured.p2_shield_low_field_reference.position_mm,
                                              velocity_mm_per_us=measured.p2_shield_low_field_reference.velocity_mm_per_us),
            positive_mirror_turn_state=dict(position_mm=measured.positive_mirror_turn.position_mm,
                                            velocity_mm_per_us=measured.positive_mirror_turn.velocity_mm_per_us))
    except ValueError as error:
        stage['reason'] = str(error)
    return stage
