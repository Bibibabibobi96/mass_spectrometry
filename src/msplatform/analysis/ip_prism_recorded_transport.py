"""Pure saved-state snapshots and Hamiltonian drift of recorded IP–prism tracks."""
from __future__ import annotations
from typing import Any
import numpy as np
from msplatform.analysis import ip_prism_phase_space as phase_space
from msplatform.contracts.particle_events import PROJECT_TIMED_STATE_FIELDS

def prepare_common_time_snapshots(cases: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Interpolate only between saved states at shared, automatically chosen times.

    Five times span the common all-particle birth-to-first-terminal support.
    This keeps actual instrument-clock correlations and never extrapolates.
    """
    lower = max(row["t_us"] for case in cases for row in case["births"].values())
    upper = min(row["t_us"] for case in cases for row in case["terminals"].values())
    if lower > upper:
        return []
    result = []
    for index, time_us in enumerate(np.linspace(lower, upper, 5)):
        for case in cases:
            for pid, track in case["tracks"].items():
                times = np.array([row["t_us"] for row in track])
                if not times[0] <= time_us <= times[-1]:
                    raise ValueError("Snapshot extrapolation forbidden")
                row = {"case_id": case["case"]["case_id"], "snapshot_index": index,
                       "particle_id": pid, "t_us": float(time_us)}
                row.update({key: float(np.interp(time_us, times, [state[key] for state in track])) for key in PROJECT_TIMED_STATE_FIELDS[1:]})
                result.append(row)
    return result


def _energy_drift_rows(cases: list[dict[str, Any]], mass_u: float, charge_state: int) -> list[dict[str, Any]]:
    result = []
    for case in cases:
        for scope, tracks in (("canonical_lifetime", case["tracks"]), ("all_raw_observations_with_interpolation_halo", case["raw_tracks"])):
            for pid, track in tracks.items():
                values = phase_space.phase_space_quantities(track, mass_u)
                energy = values["kinetic_energy_ev"] + charge_state * values["potential_v"]
                difference = energy - energy[0]
                terminal_index = next(index for index, row in enumerate(track) if row["event"] == "terminal")
                result.append({"case_id": case["case"]["case_id"], "particle_id": pid,
                               "observation_scope": scope,
                               "sample_count": len(track), "birth_hamiltonian_ev": float(energy[0]),
                               "terminal_minus_birth_ev": float(difference[terminal_index]),
                               "last_observation_minus_birth_ev": float(difference[-1]),
                               "max_absolute_drift_ev": float(np.max(np.abs(difference))),
                               "drift_sigma_ev": float(np.std(difference)),
                               "drift_range_ev": float(np.ptp(difference)),
                               "qualification": "observed_static_K_plus_qV_drift_no_tolerance_or_pass_claim"})
    return result
