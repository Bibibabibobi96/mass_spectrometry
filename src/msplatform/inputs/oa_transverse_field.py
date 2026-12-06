"""Explicit recorded inputs for OA transverse field diagnostics."""
from dataclasses import dataclass
from pathlib import Path

@dataclass(frozen=True)
class TransverseFieldRequest:
    samples: Path
    baseline: Path
    historical_csv: bool = False

    def __post_init__(self):
        if not isinstance(self.samples, Path) or not isinstance(self.baseline, Path):
            raise TypeError("transverse-field inputs require explicit paths")
        if type(self.historical_csv) is not bool:
            raise TypeError("transverse-field history selection must be explicit")
