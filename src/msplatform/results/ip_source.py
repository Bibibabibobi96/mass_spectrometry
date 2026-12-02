"""Read frozen standalone or historical IP source states without admitting a new run.

Historical injection data are observation/reanalysis inputs only. No package
admission, source publication, sampling override or native-run preparation lives here.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from msplatform.contracts.particle_state import load_component_particle_state_csv
from msplatform.particle_release._history import read_legacy_event_release_states
from msplatform.particle_release.release import generate_release_states

def release_states(admission: dict[str, Any]) -> list[dict[str, Any]]:
    """Project validated states; retain relative weights as non-dynamical metadata."""
    return [dict(particle_id=row["particle_id"], birth_time_s=row["particle_birth_time_us"] / 1e6,
                 arrival_time_us=row["instrument_time_us"], mass_amu=row["mass_amu"],
                 charge_state=row["charge_state"], species_id=row["species_id"], particle_weight=row["particle_weight"],
                 **{f"{axis}_mm": row[f"position_{axis}_mm"] for axis in "xyz"},
                 **{f"v{axis}_m_s": row[f"velocity_{axis}_m_s"] for axis in "xyz"})
            for row in admission["rows"]]


def frozen_release_states(run: Path, config: dict[str, Any], *, historical: bool = False) -> list[dict[str, Any]]:
    """Read actual injected states, selected historical events, or the current standalone source."""
    if "injected_source" not in config:
        if historical:
            return read_legacy_event_release_states(run/"simion/events.csv", config["source"])
        return generate_release_states(config["source"])
    rows = load_component_particle_state_csv(run/"inputs/injected_states.csv").rows if config["source"]["particle_count"] else []
    return sorted(release_states(dict(rows=rows)), key=lambda row: row["particle_id"])
