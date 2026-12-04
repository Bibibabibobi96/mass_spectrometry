"""Explicit recorded inputs for OA transverse field diagnostics."""
from dataclasses import dataclass
from pathlib import Path

@dataclass(frozen=True)
class TransverseFieldRequest:
    samples: Path
    baseline: Path

    def __post_init__(self):
        if not isinstance(self.samples, Path) or not isinstance(self.baseline, Path):
            raise TypeError("transverse-field inputs require explicit paths")
