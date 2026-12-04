"""Explicit detector-analysis input reference, without analysis or I/O imports."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class DetectorAnalysisRequest:
    """Reference the existing detector-analysis input contract, without copying it."""

    request_path: Path
