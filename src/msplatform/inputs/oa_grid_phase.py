"""Explicit recorded inputs for OA grid-phase comparison."""
from dataclasses import dataclass
from pathlib import Path

@dataclass(frozen=True)
class OaGridPhaseRequest:
    manifest: Path
    robustness_reference: Path | None = None

    def __post_init__(self):
        if not isinstance(self.manifest, Path) or (self.robustness_reference is not None and not isinstance(self.robustness_reference, Path)):
            raise TypeError("grid-phase inputs require explicit paths")
