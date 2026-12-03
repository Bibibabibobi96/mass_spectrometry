"""Explicit recorded inputs for OA truncation diagnostics."""
from dataclasses import dataclass
import math
from pathlib import Path


@dataclass(frozen=True)
class OaTruncationRequest:
    left: Path
    right: Path
    settings: Path
    left_label: str = "COMSOL"
    right_label: str = "SIMION"
    nominal_mass_da: float = 524.0
    geometry: Path | None = None

    def __post_init__(self):
        if any(not isinstance(value, Path) for value in (self.left, self.right, self.settings)):
            raise TypeError("truncation inputs must be explicit paths")
        if self.geometry is not None and not isinstance(self.geometry, Path):
            raise TypeError("truncation geometry must be an explicit path")
        if (not isinstance(self.left_label, str) or not isinstance(self.right_label, str)
                or not self.left_label.strip() or not self.right_label.strip()
                or self.left_label == self.right_label):
            raise ValueError("Truncation comparisons require two distinct nonempty solver labels")
        if (isinstance(self.nominal_mass_da, bool) or not isinstance(self.nominal_mass_da, (int, float))
                or not math.isfinite(self.nominal_mass_da) or self.nominal_mass_da <= 0):
            raise ValueError("Truncation nominal mass must be finite and positive")
