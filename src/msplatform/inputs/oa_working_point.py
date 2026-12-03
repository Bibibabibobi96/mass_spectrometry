"""Explicit recorded two-arm working-point comparison request."""

from dataclasses import dataclass
from collections.abc import Mapping
from pathlib import Path
import math
from msplatform.io.manifest_records import validate_file_record


@dataclass(frozen=True)
class OaWorkingPointComparisonRequest:
    inherited_manifest: Mapping
    adjusted_manifest: Mapping
    connector_gap_mm: float
    mother_count: int = 5000
    seed: int = 20260827
    resamples: int = 1000

    def __post_init__(self):
        for name in ("inherited_manifest", "adjusted_manifest"):
            record = validate_file_record(getattr(self, name), "recorded working-point manifest")
            if not Path(record["path"]).is_absolute() or Path(record["path"]).name != "run_manifest.json":
                raise ValueError("working-point source requires explicit absolute run manifest")
            object.__setattr__(self, name, record)
        if (
            type(self.connector_gap_mm) not in (int, float)
            or not math.isfinite(self.connector_gap_mm)
            or self.connector_gap_mm < 0
        ):
            raise ValueError("connector gap must be explicit, finite and nonnegative")
        if (
            type(self.mother_count) is not int
            or self.mother_count < 1
            or type(self.resamples) is not int
            or self.resamples < 1
            or type(self.seed) is not int
        ):
            raise ValueError("positive mother count/resamples and explicit integer seed required")
