"""Immutable explicit inputs for ideal-field RF L1 calculations, without native solvers."""
from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1] / 'components/rf_multipole'
DEFAULT_BASELINE = PROJECT_ROOT / 'variants/quadrupole/config/baseline.json'
DEFAULT_RESOLVED = PROJECT_ROOT / 'variants/quadrupole/config/resolved_design_mass_filter.json'
DEFAULT_MODE = PROJECT_ROOT / 'config/modes/quadrupole_mass_filter_reference.json'
DEFAULT_SOURCE = PROJECT_ROOT / 'variants/quadrupole/config/official_particle_source.json'


@dataclass(frozen=True)
class IdealRFMassFilterRequest:
    baseline_path: Path
    resolved_path: Path
    mode_path: Path
    source_path: Path

    def __post_init__(self):
        if any(not isinstance(value, Path) for value in (self.baseline_path, self.resolved_path, self.mode_path, self.source_path)):
            raise TypeError('ideal RF L1 inputs require four explicit Paths')


@dataclass(frozen=True)
class IdealRFMassFilterAnalysisRequest:
    parent_manifest_path: Path

    def __post_init__(self):
        if not isinstance(self.parent_manifest_path, Path) or self.parent_manifest_path.name != 'run_manifest.json':
            raise ValueError('ideal RF L1 analysis requires an explicit parent run_manifest.json')
