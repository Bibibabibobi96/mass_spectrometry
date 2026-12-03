"""Bind explicit RF source/mode inputs to the existing paired ION11 constructors."""
from __future__ import annotations

import json
from pathlib import Path
from msplatform.inputs.rf_mass_scan import paired_source_masses
from msplatform.particle_release.paired_mass_scan import (
    generate_paired_case_tables, generate_paired_particle_table, load_particle_rows, paired_case_table_paths,
)
from msplatform.io.file_identity import file_sha256


def _check_outputs(outputs: list[Path], sources: tuple[Path, Path]) -> None:
    # Resolved paths catch dot/symlink aliases; samefile also catches hard links.
    # Content equality alone must not reject independent files with equal bytes.
    for index, target in enumerate(outputs):
        for other in (*sources, *outputs[:index]):
            if target.resolve() == other.resolve() or (
                    target.exists() and other.exists() and target.samefile(other)):
                raise ValueError('RF mass-scan output aliases an input or another output: ' + str(target))


def generate_simion_scan(source_path: Path, mode_path: Path, destination: Path, metadata_path: Path) -> dict:
    """Build the paired multi-mass SIMION table and original provenance metadata."""
    mode = json.loads(mode_path.read_text(encoding='utf-8'))
    masses = paired_source_masses(mode)
    expected_per_mass = len(load_particle_rows(source_path))
    _check_outputs([destination, metadata_path], (source_path, mode_path))
    return generate_paired_particle_table(source_path, destination, metadata_path, masses, expected_per_mass,
        dict(mode=str(mode_path.resolve()), mode_sha256=file_sha256(mode_path)))


def generate_comsol_cases(source_path: Path, mode_path: Path, output_directory: Path, metadata_path: Path) -> dict:
    """Build one compact COMSOL case per mass from the same authoritative source rows."""
    mode = json.loads(mode_path.read_text(encoding='utf-8'))
    masses = paired_source_masses(mode)
    particles_per_mass = len(load_particle_rows(source_path))
    _check_outputs([*paired_case_table_paths(output_directory, masses), metadata_path], (source_path, mode_path))
    cases = generate_paired_case_tables(source_path, output_directory, masses, particles_per_mass)
    metadata = dict(schema_version=1, role='rf_quadrupole_comsol_paired_mass_cases',
        pairing='every mass uses the same source rows in the same order', particles_per_mass=particles_per_mass,
        cases=cases)
    metadata_path.write_text(json.dumps(metadata, indent=2)+'\n', encoding='utf-8')
    return metadata
