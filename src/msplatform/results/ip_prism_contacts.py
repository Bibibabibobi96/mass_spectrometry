"""Validate recorded lens-contact witnesses; never rebuild native geometry."""
from __future__ import annotations
from pathlib import Path
from msplatform.analysis import ip_prism_phase_space as phase_space
from msplatform.results.ip_prism_records import read_particle_rows, read_lens_component_records

def _validate_lens_contacts(directory: Path, terminals: dict[int, dict]) -> list[dict]:
    """Bind geometry-stop terminals to their exact native-step witnesses.

    The Lua kernel owns intersection geometry. This reader checks identity,
    first-contact interpolation and unmodified incoming native splat flags;
    it does not reinterpret a nearest PA node as a continuous collision.
    """
    path = directory / "lens_contacts.csv"
    expected = {pid for pid, row in terminals.items() if row["reason"] == "lens_contact"}
    if not path.is_file():
        if expected:
            raise ValueError("lens_contact terminal lacks its step-bracket evidence")
        return []
    contacts = phase_space.index_particle_rows(read_particle_rows(path), "lens contact witnesses")
    if contacts.keys() != expected:
        raise ValueError("lens contact witnesses/terminals disagree")
    if not contacts:
        return []
    rods = read_lens_component_records(directory / "geometry.json")
    return phase_space.validate_lens_contact_states(contacts, terminals, rods)
