"""Explicit selection of a sealed recorded local distance producer."""
from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class RecordedPrismDistanceObservationsRequest:
    source_run: Path
    include_field_figures: bool = True

    def __post_init__(self) -> None:
        object.__setattr__(self, "source_run", Path(self.source_run).resolve(strict=True))
        if not (self.source_run / "run_manifest.json").is_file():
            raise ValueError("recorded distance observations require an explicit sealed source run")
        if type(self.include_field_figures) is not bool:
            raise ValueError("include_field_figures must be boolean")

    def validate_artifact_root(self, artifact_root: Path) -> Path:
        root = Path(artifact_root).resolve()
        if root.is_relative_to(self.source_run):
            raise ValueError("distance observation Store must be outside the immutable source")
        return root
