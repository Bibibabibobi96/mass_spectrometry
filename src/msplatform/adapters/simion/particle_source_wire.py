"""SIMION FLY2, Lua clock, and particle-row projection."""
from __future__ import annotations

from typing import Any, Mapping, Sequence
from msplatform.contracts.machine_contracts import CandidateContractError
from msplatform.contracts.source_phase_space import finite_source_value, source_vector3, normalize_source_direction


def render_restart_fly2(rows: list[dict[str, str]]) -> str:
    """Render official individual-particle FLY2 direct-velocity definitions."""
    lines = ["particles {", "  coordinates = 0,"]
    for row in rows:
        position = ", ".join(row[f"position_{axis}_mm"] for axis in "xyz")
        velocity = ", ".join(
            format(float(row[f"velocity_{axis}_m_s"]) / 1000.0, ".17g")
            for axis in "xyz"
        )
        lines.append(
            "  standard_beam { tob = 0, mass = "
            + row["mass_amu"] + ", charge = " + row["charge_state"]
            + ", cwf = 1, color = 0, position = vector(" + position
            + "), velocity = vector(" + velocity + ") },"
        )
    lines.append("}")
    return "\n".join(lines) + "\n"


def canonical_clock_lua() -> str:
    """Retain row identity and source-origin-plus-elapsed instrument time."""
    return """local function single_flight_source_row_index()
  return ion_number+single_flight_particle_id_offset
end
local function single_flight_canonical_particle_id()
  local particle_id=single_flight_source_particle_id[single_flight_source_row_index()]
  assert(particle_id~=nil,'explicit single-flight row map is missing a source particle ID')
  return particle_id
end
local function single_flight_instrument_time_us()
  local origin=single_flight_time_origin_us[single_flight_source_row_index()]
  assert(origin~=nil,'absolute single-flight clock is missing particle time origin')
  return origin+ion_time_of_flight
end
local function single_flight_restore_source_velocity(velocities)
  local velocity=assert(velocities[single_flight_source_row_index()],
    'frozen source velocity row is missing')
  ion_vx_mm,ion_vy_mm,ion_vz_mm=velocity[1],velocity[2],velocity[3]
end
handoff_instrument_time_us=single_flight_instrument_time_us
"""


def project_direct_velocity(*, particle_id: int, time_us: float, position_mm: list[float],
                            velocity_m_s: list[float], energy_ev: float, mass_amu: float,
                            charge_state: int, beam_position_mm: list[float],
                            beam_direction: list[float], weight: float, color: int) -> tuple[dict[str, Any], dict[str, Any]]:
    """Project caller-selected 6D to a Lua state and direct-velocity standard beam.

    The caller owns coordinate transforms and clock epoch. The beam direction
    is supplied in its target frame; its magnitude is not used to infer energy.
    IDs here are solver ordinals, with original identity retained by the caller.
    """
    if any(len(values) != 3 for values in (position_mm, velocity_m_s, beam_position_mm, beam_direction)):
        raise ValueError("particle position and velocity require three components")
    state = dict(particle_id=particle_id, t=time_us, x=position_mm[0], y=position_mm[1], z=position_mm[2],
                 vx=velocity_m_s[0]/1000, vy=velocity_m_s[1]/1000, vz=velocity_m_s[2]/1000, ke=energy_ev)
    beam = dict(tob=time_us, mass=mass_amu, charge=charge_state, x=beam_position_mm[0], y=beam_position_mm[1],
                z=beam_position_mm[2], direction=beam_direction, ke=energy_ev, cwf=weight, color=color)
    return state, beam


def render_standard_beams(beams: list[dict[str, Any]]) -> str:
    """Render standard_beam records whose values are already in SIMION coordinates."""
    lines = ["particles {", "  coordinates = 0,"]
    for index, beam in enumerate(beams):
        comma = "," if index < len(beams) - 1 else ""
        lines.extend([
            "  standard_beam {", "    n = 1,", f"    tob = {beam['tob']},",
            f"    mass = {beam['mass']},", f"    charge = {beam['charge']},",
        ])
        if "direction" in beam:
            direction = beam["direction"]
            if not isinstance(direction, (list, tuple)) or len(direction) != 3:
                raise ValueError("standard beam direction must contain three components")
            lines.extend([
                f"    position = vector({beam['x']},{beam['y']},{beam['z']}),",
                f"    direction = vector({direction[0]},{direction[1]},{direction[2]}),",
                f"    ke = {beam['ke']},",
            ])
        else:
            lines.extend([
                f"    x = {beam['x']},", f"    y = {beam['y']},", f"    z = {beam['z']},",
                f"    ke = {beam['ke']},", f"    az = {beam['az']},", f"    el = {beam['el']},",
            ])
        lines.extend([
            f"    cwf = {beam['cwf']},", f"    color = {beam['color']}", f"  }}{comma}",
        ])
    lines.append("}")
    return "\n".join(lines) + "\n"


def render_source_states(states: list[dict[str, Any]], *, significant_digits: int = 15) -> str:
    """Render workbench states; 17 digits preserve binary64, default 15 is legacy."""
    if isinstance(significant_digits, bool) or not isinstance(significant_digits, int) or significant_digits not in (15, 17):
        raise ValueError("source-state significant_digits must be 15 or 17")
    precision = f".{significant_digits}g"
    lines = ["return {"]
    for state in states:
        lines.append(
            f"  [{int(state['particle_id'])}]={{t={state['t']:{precision}},x={state['x']:{precision}},"
            f"y={state['y']:{precision}},z={state['z']:{precision}},vx={state['vx']:{precision}},"
            f"vy={state['vy']:{precision}},vz={state['vz']:{precision}},ke={state['ke']:{precision}}" + "},"
        )
    lines.append("}")
    return "\n".join(lines) + "\n"


def render_bunch_fly2(states: Sequence[Mapping[str, Any]]) -> str:
    """Serialize every frozen state as its own SIMION ``n=1`` beam."""
    beams = []
    for state in states:
        position = source_vector3(state["position_workbench_mm"], "state position")
        direction = normalize_source_direction(source_vector3(state["direction_workbench"], "state direction"))
        charge = state.get("charge_e")
        if type(charge) is not int or charge == 0:
            raise CandidateContractError("state charge must be a nonzero integer")
        beams.append({
            "tob": f"{finite_source_value(state['tob_us'], 'state tob'):.17g}",
            "mass": f"{finite_source_value(state['mass_th'], 'state mass'):.17g}",
            "charge": str(charge),
            "x": f"{position[0]:.17g}", "y": f"{position[1]:.17g}", "z": f"{position[2]:.17g}",
            "direction": [f"{value:.17g}" for value in direction],
            "ke": f"{finite_source_value(state['kinetic_energy_ev'], 'state energy'):.17g}",
            "cwf": "1", "color": "0",
        })
    return render_standard_beams(beams)

def validate_bunch_fly2(fly2_text: str, count: int) -> None:
    """Require the declared source to use one explicit native beam per row."""
    if fly2_text.count("standard_beam {") != count or "circle_distribution" in fly2_text:
        raise CandidateContractError("bunch Fly2 is not an explicit per-particle source")
