"""Declared OA diagnostic source sampling and unchanged census science."""
from __future__ import annotations

from dataclasses import dataclass
import math
from numbers import Real

from msplatform.analysis.detector_census import analyze_detector_census
from msplatform.contracts.field_intervention import _case


def _finite(value, label, *, positive=False):
    if isinstance(value,bool) or not isinstance(value,Real) or not math.isfinite(value) or (value<=0 if positive else value<0):
        raise ValueError(label+' must be finite and '+('positive' if positive else 'nonnegative'))


@dataclass(frozen=True)
class OaDiagnosticSourceAnchor:
    """Original declared diagnostic beam anchor; independent of field intervention flags."""

    mass_amu: float = 524.0
    charge: int = 1
    energy_mean_ev: float = 5.0
    center_xyz_mm: tuple[float,float,float] = (-48.8,0.0,-18.42918680341103)

    def __post_init__(self):
        _finite(self.mass_amu,'mass_amu',positive=True)
        _finite(self.energy_mean_ev,'energy_mean_ev')
        if type(self.charge) is not int or self.charge != 1:
            raise ValueError('OA field diagnostics retain the original +1 source species scope')
        if (not isinstance(self.center_xyz_mm,tuple) or len(self.center_xyz_mm)!=3
                or any(isinstance(v,bool) or not isinstance(v,Real) or not math.isfinite(v) for v in self.center_xyz_mm)):
            raise ValueError('center_xyz_mm requires three finite real coordinates')


@dataclass(frozen=True)
class OaSweepSource(OaDiagnosticSourceAnchor):
    """Original full Gaussian-box source, with explicit author sampling parameters."""

    energy_std_ev: float = 0.4
    half_width_xyz_mm: tuple[float,float,float] = (0.5,0.5,0.5)

    def __post_init__(self):
        super().__post_init__()
        _finite(self.energy_std_ev,'energy_std_ev')
        if not isinstance(self.half_width_xyz_mm,tuple) or len(self.half_width_xyz_mm)!=3:
            raise ValueError('half_width_xyz_mm requires three nonnegative finite widths')
        for value in self.half_width_xyz_mm:_finite(value,'half_width_xyz_mm')


def validate_sweep_cases(cases):
    """Validate the existing composable Ez selectors and unique original case IDs."""
    if not isinstance(cases,(list,tuple)) or not cases:
        raise ValueError('At least one diagnostic case is required.')
    identifiers=[]
    for case in cases:
        name,_=_case(case)
        if name in identifiers:raise ValueError('Diagnostic case IDs must be unique ASCII identifiers.')
        identifiers.append(name)
    return tuple(dict(case) for case in cases)


def analyze_intervention_census(initial,crossings,*,case,log_path,particle_table,particle_count,detector_radius_mm):
    """Apply the existing neutral equal-ID census and preserve null/width policy."""
    case_id,_=_case(case)
    frame,summary=analyze_detector_census(initial,crossings,log_path=log_path,ion_path=particle_table,
        mode=case_id,distribution='shared',detector_radius_mm=detector_radius_mm,allow_incomplete_census=False)
    if summary['Emitted']!=particle_count:
        raise ValueError('Diagnostic source particle count differs from its frozen run control.')
    return frame,summary
