"""Explicit recorded IP length/voltage response, independent of archived studies."""
from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path

from msplatform.io.manifest_records import validate_file_record
from msplatform.io.strict_json import load_json_object


@dataclass(frozen=True)
class IonProcessorExtractionCase:
    case_id: str
    label: str
    source_manifest: dict

    def __post_init__(self):
        if any(not isinstance(value, str) or not value.strip() for value in (self.case_id, self.label)):
            raise ValueError("extraction response requires explicit case identity and label")
        record = validate_file_record(self.source_manifest, "extraction response source manifest")
        if not Path(record["path"]).is_absolute() or Path(record["path"]).name != "run_manifest.json":
            raise ValueError("extraction response requires an absolute source manifest")
        object.__setattr__(self, "source_manifest", record)


@dataclass(frozen=True)
class IonProcessorExtractionResponseRequest:
    cases: tuple[IonProcessorExtractionCase, ...]
    reference_case_id: str
    lp_lengths_mm: tuple[float, float]
    lift_voltages_v: tuple[float, float]
    particle_count: int
    extraction_planes_z_mm: tuple[float, ...] | None = None

    def __post_init__(self):
        if not isinstance(self.cases, (tuple, list)) or len(self.cases) != 4 or any(
                not isinstance(case, IonProcessorExtractionCase) for case in self.cases):
            raise TypeError("four typed extraction response cases required")
        if len({case.case_id for case in self.cases}) != 4 or len({case.label for case in self.cases}) != 4:
            raise ValueError("extraction response case identities and labels must be unique")
        if self.reference_case_id not in {case.case_id for case in self.cases}:
            raise ValueError("reference_case_id must explicitly select a source")
        if type(self.particle_count) is not int or self.particle_count <= 0:
            raise ValueError("particle_count must be a positive integer")
        for name in ("lp_lengths_mm", "lift_voltages_v"):
            values = tuple(getattr(self, name))
            if len(values) != 2 or len(set(values)) != 2 or any(
                    isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value)
                    or (name == "lp_lengths_mm" and value <= 0) for value in values):
                raise ValueError(name + " requires two explicit distinct finite levels")
            object.__setattr__(self, name, values)
        if self.extraction_planes_z_mm is not None:
            planes = tuple(self.extraction_planes_z_mm)
            if not planes or len(set(planes)) != len(planes) or any(
                    isinstance(z, bool) or not isinstance(z, (int, float)) or not math.isfinite(z) or z < 0 for z in planes
                    ) or list(planes) != sorted(planes, reverse=True):
                raise ValueError("extraction planes require finite unique descending nonnegative positions")
            object.__setattr__(self, "extraction_planes_z_mm", planes)
        object.__setattr__(self, "cases", tuple(self.cases))


def read_extraction_response_request(path: Path) -> IonProcessorExtractionResponseRequest:
    document = load_json_object(path)
    if not isinstance(document.get("cases"), list):
        raise ValueError("extraction response request requires a cases array")
    document["cases"] = tuple(IonProcessorExtractionCase(**case) for case in document["cases"])
    return IonProcessorExtractionResponseRequest(**document)
