"""Independent native IP evaluation and sealed whole-unit replay requests."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class IonProcessorNativeRequest:
    source_profile: str = "functional"
    configuration_directory: Path | None = None
    native_field_run: Path | None = None


@dataclass(frozen=True)
class IonProcessorWholeUnitReplayRequest:
    source_manifest: Mapping[str, Any]
    configuration_directory: Path | None = None
