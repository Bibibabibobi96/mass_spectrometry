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


SECTION_EVENT_STATUSES = ("alive", "transmitted", "lost", "timeout", "unknown")
SECTION_TERMINAL_REASONS = (
    "none", "acceptance_surface", "acceptance_radius", "acceptance_aperture",
    "electrode", "radial_escape", "backward_escape",
    "timeout", "solver_stop", "unknown",
    "time_window_end", "ended_without_loss_evidence", "terminal_cause_unresolved",
)


def _close(actual: float, expected: float, tolerance: float, label: str) -> None:
    if not math.isfinite(actual) or not math.isfinite(expected) or abs(actual - expected) > tolerance:
        raise AssertionError(f"{label}: actual={actual:.15g} expected={expected:.15g}")

def validate_section_event_rows(rows, sources, frequency_hz, phase_rad, *, enums,
                                columns=PARTICLE_STATE_COLUMNS, planes=()):
    """Validate a component-declared engineering-unit section-event cohort."""
    by_id: dict[int, dict[str, dict[str, str]]] = {}
    counts = {event: 0 for event in enums["event"]}
    for row in rows:
        particle_id = int(row["particle_id"])
        event = row["event"]
        if (event not in enums["event"] or row["status"] not in enums["status"]
                or row["terminal_reason"] not in enums["terminal_reason"]):
            raise AssertionError(f"invalid event/status/reason for particle {particle_id}")
        if event in by_id.setdefault(particle_id, {}):
            raise AssertionError(f"duplicate event {event} for particle {particle_id}")
        by_id[particle_id][event] = row
        counts[event] += 1
        if not all(math.isfinite(float(row[name])) for name in columns[4:]):
            raise AssertionError(f"non-finite state value for particle {particle_id} event {event}")
        if not 0 <= float(row["rf_phase_rad"]) < 2 * math.pi + 1e-12:
            raise AssertionError("RF phase outside [0, 2pi)")
        if float(row["kinetic_energy_eV"]) < 0 or float(row["radial_position_mm"]) < 0:
            raise AssertionError("negative energy or radius")

    if sorted(by_id) != sorted(sources):
        raise AssertionError("particle IDs do not match the input table")
    for particle_id, expected in sources.items():
        events = by_id[particle_id]
        if "source" not in events or "terminal" not in events:
            raise AssertionError(f"particle {particle_id} lacks source or terminal event")
        source = events["source"]
        for name, value in expected.items():
            tolerance = 1e-6 if name.startswith("velocity_") else 1e-9
            _close(float(source[name]), value, tolerance, f"particle {particle_id} source {name}")
        expected_phase = (2 * math.pi * frequency_hz * float(source["time_us"]) * 1e-6 + phase_rad) % (2 * math.pi)
        _close(float(source["rf_phase_rad"]), expected_phase, 1e-9, f"particle {particle_id} source RF phase")
        for event, expected_z, label in planes:
            if expected_z is not None and event in events:
                _close(float(events[event]["axial_z_mm"]), expected_z, 1e-9, label)
    return {
        "status": "PASS",
        "particles": len(sources),
        "rows": len(rows),
        "event_counts": counts,
        "source_identity": "PASS",
        "plane_identity": "PASS",
    }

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
