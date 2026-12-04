"""Pure sampled trajectory reach and terminal classification."""
from __future__ import annotations
import math
from collections import Counter
from typing import Iterable, Mapping, Sequence


def axial_reach_profile(
    tracks: Mapping[int, tuple[Sequence[float], Sequence[float]]],
    lower_z_mm: float,
    upper_z_mm: float,
) -> tuple[list[float], list[int]]:
    """Return a step profile of unique ions that reached each axial position."""
    if not math.isfinite(lower_z_mm) or not math.isfinite(upper_z_mm):
        raise ValueError("axial reach limits must be finite")
    if upper_z_mm <= lower_z_mm:
        raise ValueError("upper axial reach limit must exceed lower limit")

    maxima = [max(z_values) for z_values, _ in tracks.values() if z_values]
    current = sum(maximum >= lower_z_mm for maximum in maxima)
    losses = Counter(
        maximum for maximum in maxima if lower_z_mm < maximum < upper_z_mm
    )
    edges = [lower_z_mm]
    values: list[int] = []
    for position, count in sorted(losses.items()):
        values.append(current)
        edges.append(position)
        current -= count
    values.append(current)
    edges.append(upper_z_mm)
    return edges, values


def classify_terminal_rows(rows: Iterable[Mapping[str, str]], track_ids: set[int]) -> tuple[dict[str, set[int]], int]:
    """Classify sampled tracks by Program code; count terminal rows without tracks.

    Code 0 is unknown, 1 reached the terminal plane, 2 hit the time limit and
    3 lost gas support. No code separately identifies physical wall loss.
    Missing final rows remain unknown; duplicate IDs and unknown codes fail.
    """
    codes: dict[int, int] = {}
    for row in rows:
        particle_id, code = int(row["ion_number"]), int(row["splat"])
        if particle_id in codes:
            raise ValueError(f"duplicate terminal ion number: {particle_id}")
        if code not in (0, 1, 2, 3):
            raise ValueError(f"unknown terminal code: {code}")
        codes[particle_id] = code
    groups: dict[str, set[int]] = {name: set() for name in ("arrived", "unknown", "timeout", "coverage_loss")}
    names = {0: "unknown", 1: "arrived", 2: "timeout", 3: "coverage_loss"}
    for particle_id in track_ids:
        groups[names[codes.get(particle_id, 0)]].add(particle_id)
    return groups, len(codes.keys() - track_ids)
