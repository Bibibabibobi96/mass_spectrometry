"""Independent comparisons of explicitly selected, recorded IP populations."""
from __future__ import annotations

import copy
from dataclasses import dataclass
import math
from pathlib import Path
from typing import Any, Mapping

from msplatform.io.manifest_records import validate_file_record
from msplatform.io.strict_json import load_json_object


@dataclass(frozen=True)
class IonProcessorGeometryCase:
    case_id: str
    label: str
    source_manifest: Mapping[str, Any]
    contour_mode: str
    configuration_changes: tuple[Mapping[str, Any], ...] = ()

    def __post_init__(self):
        for name in ("case_id", "label", "contour_mode"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"geometry case {name} must be a nonempty string")
        record = validate_file_record(self.source_manifest, "geometry source manifest")
        if not Path(record["path"]).is_absolute() or Path(record["path"]).name != "run_manifest.json":
            raise ValueError("geometry source must select an absolute run manifest")
        if not isinstance(self.configuration_changes, (list, tuple)):
            raise TypeError("configuration_changes must be an explicit sequence")
        object.__setattr__(self, "source_manifest", record)
        object.__setattr__(self, "configuration_changes", tuple(copy.deepcopy(self.configuration_changes)))


@dataclass(frozen=True)
class IonProcessorGeometryComparisonRequest:
    cases: tuple[IonProcessorGeometryCase, ...]
    reference_case_id: str
    particle_count: int
    extraction_planes_z_mm: tuple[float, ...]
    time_focus_diagnostics: Mapping[str, Any] | None = None
    aperture_acceptance: Mapping[str, Any] | None = None

    def __post_init__(self):
        if not isinstance(self.cases, (list, tuple)) or not 1 <= len(self.cases) <= 4 or any(
                not isinstance(case, IonProcessorGeometryCase) for case in self.cases):
            raise TypeError("one to four typed recorded geometry cases required")
        cases = tuple(self.cases)
        if len({case.case_id for case in cases}) != len(cases) or len({case.label for case in cases}) != len(cases):
            raise ValueError("complete unique geometry case IDs and labels required")
        reference = [case for case in cases if case.case_id == self.reference_case_id]
        if len(reference) != 1 or reference[0].configuration_changes:
            raise ValueError("reference_case_id must name one unchanged reference")
        if type(self.particle_count) is not int or self.particle_count <= 0:
            raise ValueError("particle_count must be a positive integer")
        planes = tuple(self.extraction_planes_z_mm)
        if (not planes or any(isinstance(z, bool) or not isinstance(z, (int, float)) or not math.isfinite(z) or z < 0 for z in planes)
                or len(set(planes)) != len(planes) or list(planes) != sorted(planes, reverse=True)):
            raise ValueError("extraction planes must be finite unique nonnegative descending z")
        object.__setattr__(self, "cases", cases)
        object.__setattr__(self, "extraction_planes_z_mm", planes)
        for name in ("time_focus_diagnostics", "aperture_acceptance"):
            value = getattr(self, name)
            if value is not None and not isinstance(value, Mapping):
                raise TypeError(f"{name} must be an explicit mapping")
            object.__setattr__(self, name, copy.deepcopy(value))


def read_geometry_comparison_request(path: Path) -> IonProcessorGeometryComparisonRequest:
    """Read the current typed request shape; archived declaration fields are rejected."""
    document = load_json_object(path)
    if not isinstance(document.get("cases"), list):
        raise ValueError("geometry comparison request requires an object with a cases array")
    if any(not isinstance(case, dict) for case in document["cases"]):
        raise ValueError("geometry comparison cases must be objects")
    document["cases"] = tuple(IonProcessorGeometryCase(**case) for case in document["cases"])
    return IonProcessorGeometryComparisonRequest(**document)
