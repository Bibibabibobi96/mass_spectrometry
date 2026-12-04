"""Explicit preparation of the two independently useful dual-cone physical controls."""
from dataclasses import dataclass
from pathlib import Path


def _paths(request):
    for name, value in vars(request).items():
        if value is None and name in {"placement_path", "source_to_device_path", "simion_exe"}:
            continue
        if not isinstance(value, Path):
            raise TypeError(name + " requires an explicit Path")


@dataclass(frozen=True)
class C0InputPreparationRequest:
    output_dir: Path
    resolved_path: Path
    numerics_path: Path
    science_path: Path
    interface_path: Path
    environment_path: Path
    placement_path: Path | None = None
    simion_exe: Path | None = None

    def __post_init__(self):
        _paths(self)


@dataclass(frozen=True)
class SDSUniformInputPreparationRequest:
    output_dir: Path
    resolved_path: Path
    numerics_path: Path
    science_path: Path
    interface_path: Path
    gas_science_path: Path
    environment_path: Path
    source_spec_path: Path
    uniform_spec_path: Path
    collision_sds_dir: Path
    placement_path: Path | None = None
    source_to_device_path: Path | None = None
    simion_exe: Path | None = None

    def __post_init__(self):
        _paths(self)
