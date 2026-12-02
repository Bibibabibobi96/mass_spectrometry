"""Byte validation of the original deterministic two-zone OA ION11 source."""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any
from msplatform.io.file_identity import file_sha256
from msplatform.particle_release import dotnet_gaussian_box_ion11 as generator
from msplatform.particle_release.dotnet_gaussian_box_ion11 import _serialized_particle_source, generate_particle_source


def validate_particle_source(
    *,
    source_path: Path,
    particle_count: int,
    mass_amu: float,
    charge: int,
    energy_mean_ev: float,
    energy_std_ev: float,
    half_width_xyz_mm: tuple[float, float, float],
    center_xyz_mm: tuple[float, float, float],
    seed: int,
) -> dict[str, Any]:
    """Rebuild and byte-validate an OA ION source from its frozen inputs."""
    expected = _serialized_particle_source(
        generate_particle_source(
            particle_count=particle_count,
            mass_amu=mass_amu,
            charge=charge,
            energy_mean_ev=energy_mean_ev,
            energy_std_ev=energy_std_ev,
            half_width_xyz_mm=half_width_xyz_mm,
            center_xyz_mm=center_xyz_mm,
            seed=seed,
        )
    )
    actual = source_path.read_bytes()
    if actual != expected:
        raise ValueError("ION source differs from the deterministic source rebuilt from frozen inputs")
    digest = hashlib.sha256(actual).hexdigest().upper()
    generator_path = Path(generator.__file__).resolve()
    return {
        "schema_version": 1,
        "role": "oa_tof_deterministic_particle_source_validation",
        "status": "success",
        "source_path": str(source_path.resolve()),
        "source_sha256": digest,
        "generator_path": str(generator_path),
        "generator_sha256": file_sha256(generator_path),
        "particle_count": particle_count,
        "mass_amu": mass_amu,
        "charge": charge,
        "energy_mean_ev": energy_mean_ev,
        "energy_std_ev": energy_std_ev,
        "half_width_xyz_mm": list(half_width_xyz_mm),
        "center_xyz_mm": list(center_xyz_mm),
        "seed": seed,
        "serialization": "ascii_crlf_ion11",
    }
