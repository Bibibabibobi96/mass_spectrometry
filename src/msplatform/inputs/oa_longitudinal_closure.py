"""Explicit recorded inputs for OA longitudinal closure analysis."""
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class OaLongitudinalClosureRequest:
    comsol_axis: Path
    simion_axis: Path
    comparison: Path

    def __post_init__(self):
        if any(not isinstance(path, Path) for path in (self.comsol_axis, self.simion_axis, self.comparison)):
            raise TypeError('OA longitudinal closure requires explicit input paths')


@dataclass(frozen=True)
class OaAxialIdealClosureRequest:
    contract: Path
    output: Path | None = None

    def __post_init__(self):
        if not isinstance(self.contract, Path) or (self.output is not None and not isinstance(self.output, Path)):
            raise TypeError("OA axial ideal closure requires explicit paths")
