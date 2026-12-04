"""Explicit recorded RF comparison inputs, without execution-plan selection."""

from __future__ import annotations

import copy
from dataclasses import dataclass
from pathlib import Path
import re

from msplatform.io.manifest_records import validate_file_record


@dataclass(frozen=True)
class RFRecordedComparisonRequest:
    comparison: str
    sources: tuple[tuple[str, dict], ...]
    baseline_label: str
    bin_count: int = 24
    dpi: int = 200
    output_label: str = "comparison"

    def __post_init__(self):
        if self.comparison not in {"exit_state", "source_model"}:
            raise ValueError("unknown recorded RF comparison")
        if not isinstance(self.sources, tuple) or not 2 <= len(self.sources) <= (
            2 if self.comparison == "source_model" else 10
        ):
            raise ValueError("recorded RF comparison requires two to ten arms; source_model requires exactly two")
        labels, records = [], []
        for item in self.sources:
            if not isinstance(item, tuple) or len(item) != 2:
                raise ValueError("recorded RF sources require (label, FileRecord) pairs")
            label, record = item
            if not isinstance(label, str) or not label.strip() or label != label.strip():
                raise ValueError("recorded RF source labels must be nonempty and trimmed")
            value = validate_file_record(record, "source " + label)
            if not Path(value["path"]).is_absolute():
                raise ValueError("recorded RF inputs require absolute FileRecords")
            labels.append(label)
            records.append((label, copy.deepcopy(value)))
        if len(set(labels)) != len(labels) or self.baseline_label not in labels:
            raise ValueError("recorded RF source labels must be unique and include the baseline")
        for name, lower, upper in (("bin_count", 12, 64), ("dpi", 180, 300)):
            value = getattr(self, name)
            if type(value) is not int or not lower <= value <= upper:
                raise ValueError(f"{name} must be an integer in [{lower}, {upper}]")
        if (
            not isinstance(self.output_label, str)
            or not re.fullmatch(r"[\w.-]+", self.output_label)
            or self.output_label in {".", ".."}
        ):
            raise ValueError("recorded RF output_label must be a safe filename label")
        object.__setattr__(self, "sources", tuple(records))


@dataclass(frozen=True)
class RFNumericalConvergenceRequest:
    """Compare two published runs of the selected solver."""

    solver: str
    baseline_manifest: Path
    refined_manifest: Path


@dataclass(frozen=True)
class RFMassResponseComparisonRequest:
    """Compare the published COMSOL, SIMION and L1 mass responses."""

    comsol_manifest: Path
    simion_manifest: Path
    l1_manifest: Path
