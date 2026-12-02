"""Selected RF exit population and a verified source without a supported exit."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np


@dataclass(frozen=True)
class ExitState:
    label: str
    source_path: Path
    source_sha256: str
    event: str
    statuses: tuple[str, ...]
    source_particle_count: int
    source_particle_ids: tuple[str, ...]
    selected_particle_ids: tuple[str, ...]
    values: dict[str, np.ndarray]

    @property
    def selected_count(self) -> int:
        return len(self.values["transverse_x_mm"])


@dataclass(frozen=True)
class NoExitState:
    """Validated source/cohort with no supported exit rows; never a plotted state."""
    label: str
    source_path: Path
    source_particle_count: int
    source_particle_ids: tuple[str, ...]
    status: str = "not_applicable"
    reason: str = "no_supported_exit_state_rows"
