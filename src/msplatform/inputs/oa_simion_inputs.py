"""Prepare SIMION wire inputs from an explicit OA resolved design and seed."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class SimionInputsRequest:
    """Explicit resolved design, output directory and source seed."""

    resolved_contract: dict
    output_dir: Path
    particle_source_seed: int
