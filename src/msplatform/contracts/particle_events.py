"""Engineering-unit section-event columns shared by RF and IP observations.

This deployed event protocol is distinct from neutral transfer-state snapshots
and from SI initial/terminal particle-data products. Event vocabulary and scientific
acceptance belong to each component, not to this column-order contract.
"""

import copy
import math
from collections.abc import Mapping

PARTICLE_STATE_COLUMNS = [
    "particle_id", "event", "status", "terminal_reason", "time_us", "elapsed_time_us",
    "rf_phase_rad", "axial_z_mm", "transverse_x_mm", "transverse_y_mm",
    "velocity_axial_m_s", "velocity_x_m_s", "velocity_y_m_s", "kinetic_energy_eV",
    "radial_position_mm", "divergence_angle_deg", "max_rod_radius_mm",
]


# Existing project-world observation columns; distinct from the SI state product.
PROJECT_PHASE_SPACE_COLUMNS = ("x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us")

# Timed project-world native observation states, including the measured potential.
PROJECT_TIMED_STATE_FIELDS = ("t_us", *PROJECT_PHASE_SPACE_COLUMNS, "potential_v")

# Project-position source/derivative coordinates: mm and m/s, in this exact order.
POSITION_MM_VELOCITY_M_PER_S_FIELDS = (
    "x_mm", "y_mm", "z_mm", "vx_m_per_s", "vy_m_per_s", "vz_m_per_s",
)


EVENTS = ('initialize', 'other_actions_before', 'other_actions_after', 'terminate')
COORDINATES = ('x_mm', 'y_mm', 'z_mm', 'vx_mm_per_us', 'vy_mm_per_us', 'vz_mm_per_us')
CLOCKS = ('raw_birth_us', 'raw_tof_us', 'raw_step_us', 'source_origin_us',
          'pipeline_clock_us', 'instrument_time_us')
UNITS = {'time': 'us', 'position': 'mm', 'velocity': 'mm/us'}

# Shared terminal detail marker; adapters establish evidence from their native clocks.
LIVE_DEADLINE_DETAIL = '; alive_at_time_limit'


def terminal_outcome(*, detected: bool, surface_contact: bool = False, time_limit: bool = False) -> tuple[str, str]:
    """Project verified evidence into the common SI outcome and stop reason.

    No native code, coordinate, entity association, or missing observation
    establishes evidence here. Those facts are admitted by the source owner.
    """
    physical = 'detected' if detected else 'surface_hit' if surface_contact else 'unknown'
    return physical, 'time_limit' if time_limit else 'normal'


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
