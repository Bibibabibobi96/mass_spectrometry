"""Decode the exact recorded schema2 B--E axis potential/Ez CSV; no solver or model selection."""
from __future__ import annotations

import csv
from pathlib import Path
from typing import Sequence
import numpy as np
from msplatform.contracts.machine_contracts import CandidateContractError

def read_mirror_axis_response_samples(
    path: Path,
    *,
    groups: Sequence[str],
) -> dict[str, np.ndarray]:
    """Load the canonical schema-2 potential+Ez axis response basis."""

    try:
        with path.open(newline="", encoding="utf-8") as stream:
            rows = list(csv.DictReader(stream))
    except OSError as exc:
        raise CandidateContractError(f"axis response basis is unreadable: {path}") from exc
    expected_columns = {
        "z_mm",
        *(column for group in groups for column in (
            f"{group}_potential_v", f"{group}_ez_v_per_mm",
        )),
    }
    if not rows or set(rows[0]) != expected_columns:
        raise CandidateContractError(
            "axis response basis columns differ from the field-consistent B--E contract"
        )
    z = np.asarray([float(row["z_mm"]) for row in rows], dtype=float)
    potential_response = np.asarray([
        [float(row[f"{group}_potential_v"]) for group in groups]
        for row in rows
    ], dtype=float)
    ez_response = np.asarray([
        [float(row[f"{group}_ez_v_per_mm"]) for group in groups]
        for row in rows
    ], dtype=float)
    if (
        not np.all(np.isfinite(z))
        or not np.all(np.isfinite(potential_response))
        or not np.all(np.isfinite(ez_response))
        or not np.all(np.diff(z) > 0.0)
    ):
        raise CandidateContractError("axis response basis contains invalid or unordered samples")
    return dict(z_mm=z,response_v=potential_response,ez_response_v_per_mm=ez_response)
