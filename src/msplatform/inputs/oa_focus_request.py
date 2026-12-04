"""The original-birth OA focus flight request shared by all evaluators."""
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping


@dataclass(frozen=True)
class FocusFlightRequest:
    pa_build_manifest: Mapping
    runtime_controller: Path
    campaign: Mapping
    release_spec: Mapping
    field_mode: str = "native"
