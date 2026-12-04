"""Explicit recorded-input request for an OA peak comparison."""
from dataclasses import dataclass
from pathlib import Path
import math


@dataclass(frozen=True)
class OaPeakComparisonRequest:
    left: Path
    right: Path
    nominal_mass_da: float
    left_label: str = 'left'
    right_label: str = 'right'
    paired_particle_ids_required: bool = False
    bootstrap_resamples: int = 0
    bootstrap_seed: int = 20260715
    contract: Path | None = None

    def __post_init__(self):
        if isinstance(self.nominal_mass_da, bool) or not math.isfinite(self.nominal_mass_da) or self.nominal_mass_da <= 0:
            raise ValueError('nominal mass must be positive and finite')
        if not isinstance(self.left_label, str) or not isinstance(self.right_label, str) or not self.left_label or not self.right_label or self.left_label == self.right_label:
            raise ValueError('comparison labels must be distinct nonempty strings')
        if type(self.paired_particle_ids_required) is not bool or type(self.bootstrap_resamples) is not int or self.bootstrap_resamples < 0 or type(self.bootstrap_seed) is not int:
            raise ValueError('invalid comparison bootstrap parameters')
        if self.bootstrap_resamples and not self.paired_particle_ids_required:
            raise ValueError('Paired bootstrap requires explicit paired_particle_ids_required=True')
