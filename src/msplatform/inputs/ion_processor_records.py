"""Explicit recorded IP population selection, without a second output owner."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from msplatform.io.manifest_records import validate_file_record


@dataclass(frozen=True)
class IonProcessorRecordedAnalysisRequest:
    source_manifest: Mapping[str, Any]

    def __post_init__(self):
        record = validate_file_record(self.source_manifest, "IP recorded analysis source")
        path = Path(record["path"])
        if not path.is_absolute() or path.name != "run_manifest.json":
            raise ValueError("IP analysis requires an absolute exact source manifest")
        object.__setattr__(self, "source_manifest", record)
