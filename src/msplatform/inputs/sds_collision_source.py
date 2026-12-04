"""Explicit current CFD-to-SDS technical output selection."""
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class SDSCollisionSourceRequest:
    source_reference_path: Path
    interface_path: Path
    output_dir: Path

    def __post_init__(self):
        if any(not isinstance(value, Path) for value in (
                self.source_reference_path, self.interface_path, self.output_dir)):
            raise TypeError('SDS collision source requires explicit Path inputs and output directory')
