"""Explicit recorded source requests for OA peak and SIMION recording analysis."""
from collections.abc import Mapping
from dataclasses import dataclass
import math
from pathlib import Path


@dataclass(frozen=True)
class OaPeakSingleRequest:
    input: Path
    nominal_mass_da: float
    label: str | None = None
    detector_center_x_mm: float | None = None
    detector_center_y_mm: float | None = None
    column_overrides: Mapping[str, str] | None = None
    declared_event: str | None = None
    result_schema_version: int = 3
    export_detected_observations: bool = False
    contract: Path | None = None

    def __post_init__(self):
        if not isinstance(self.input, Path) or (self.contract is not None and not isinstance(self.contract, Path)):
            raise TypeError('OA peak inputs must be explicit paths')
        if isinstance(self.nominal_mass_da, bool) or not isinstance(self.nominal_mass_da, (float, int)) or not math.isfinite(self.nominal_mass_da) or self.nominal_mass_da <= 0:
            raise ValueError('OA peak nominal mass must be finite and positive')
        for value in (self.detector_center_x_mm, self.detector_center_y_mm):
            if value is not None and (isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value)):
                raise ValueError('OA detector center must be finite')
        if self.column_overrides is not None and (not isinstance(self.column_overrides, Mapping) or any(
                not isinstance(key, str) or not isinstance(value, str) or not value for key, value in self.column_overrides.items())):
            raise ValueError('column overrides must map names to nonempty column names')
        if type(self.result_schema_version) is not int or self.result_schema_version not in (3, 4):
            raise ValueError('unsupported peak result schema_version')
        if type(self.export_detected_observations) is not bool:
            raise ValueError('export_detected_observations must be an explicit boolean')


@dataclass(frozen=True, kw_only=True)
class OaPeakSimionRecordingRequest(OaPeakSingleRequest):
    expected_particles: int
    expected_pa_instance: int
    expected_detector_z_mm: float
    detector_radius_mm: float
    program_state: str = 'on'

    def __post_init__(self):
        super().__post_init__()
        if type(self.expected_particles) is not int or self.expected_particles <= 0:
            raise ValueError('recording particle count must be a positive integer')
        if type(self.expected_pa_instance) is not int:
            raise ValueError('recording PA instance must be an integer')
        if (isinstance(self.expected_detector_z_mm, bool) or not isinstance(self.expected_detector_z_mm, (float, int))
                or not math.isfinite(self.expected_detector_z_mm)):
            raise ValueError('expected detector position must be finite')
        if (isinstance(self.detector_radius_mm, bool) or not isinstance(self.detector_radius_mm, (float, int))
                or not math.isfinite(self.detector_radius_mm) or self.detector_radius_mm <= 0):
            raise ValueError('detector radius must be positive and finite')
        if self.program_state not in ('on', 'off'):
            raise ValueError('program state must be on or off')
