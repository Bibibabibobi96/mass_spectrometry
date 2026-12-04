"""Project a frozen timed SIMION collection into a Cartesian COMSOL release."""

from __future__ import annotations

import csv
import json
import math
from pathlib import Path
from typing import Any

from msplatform.io.file_identity import file_sha256
from msplatform.contracts.particle_physics import kinetic_energy_ev


def _finite(row: dict[str, Any], name: str) -> float:
    value = float(row[name])
    if not math.isfinite(value):
        raise ValueError(f"canonical event {name} must be finite")
    return value


def _write_cartesian_release(path: Path, rows: list[list[str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x', encoding='utf-8', newline='') as handle:
        writer = csv.writer(handle, lineterminator='\n')
        writer.writerow(('particle_id', 'mass_amu', 'charge_state', 'x_mm', 'y_mm', 'z_mm',
                         'vx_m_per_s', 'vy_m_per_s', 'vz_m_per_s', 'kinetic_energy_eV'))
        writer.writerows(rows)


def write_pulse_cartesian_release(selection: dict, *, frame_id: str,
                                  release_output_path: Path, metadata_output_path: Path) -> dict:
    """Encode the admitted paired pulse cohort for COMSOL Cartesian release."""
    release_rows, species = [], None
    for row in selection['rows']:
        pid = row['particle_id']
        original = selection['states'][pid]
        mass, charge = original['mass_amu'], original['charge_state']
        if type(mass) not in (int, float) or not math.isfinite(mass) or mass <= 0 or charge != 1 or type(charge) is not int:
            raise ValueError('current Cartesian pulse source requires a finite positive mass and charge +1')
        if species is None:
            species = (mass, charge)
        elif species != (mass, charge):
            raise ValueError('current Cartesian pulse source requires one explicit species')
        position = tuple(_finite(row, f'{axis}_mm') for axis in 'xyz')
        velocity = tuple(1000 * _finite(row, f'v{axis}_mm_per_us') for axis in 'xyz')
        energy = _finite(row, 'kinetic_energy_eV')
        if not math.isclose(kinetic_energy_ev(mass, *velocity), energy, rel_tol=2e-6, abs_tol=1e-6):
            raise ValueError(f'particle {pid} velocity and kinetic energy disagree')
        values = (pid, mass, charge, *position, *velocity, energy)
        release_rows.append([str(value) if isinstance(value, int) else format(value, '.17g') for value in values])
    if release_output_path.resolve() == metadata_output_path.resolve():
        raise ValueError('pulse source outputs must be distinct')
    if release_output_path.exists() or metadata_output_path.exists():
        raise FileExistsError('pulse source output already exists')
    _write_cartesian_release(release_output_path, release_rows)
    metadata = dict(schema_version=2, role='paired_pulse_cartesian_source', status='PASS',
        clock_epoch_id=selection['clock'].clock_epoch_id, clock_authority_sha256=selection['clock'].authority_sha256,
        frame_id=frame_id, model_identity_sha256=selection['model']['model_identity_sha256'],
        capture_time_us=selection['source_time_us'], selected_particle_ids=selection['selected_particle_ids'],
        mother_particle_ids=selection['mother_particle_ids'], mass_amu=species[0], charge_state=species[1],
        output=dict(path=str(release_output_path.resolve()), sha256=file_sha256(release_output_path),
                    bytes=release_output_path.stat().st_size))
    metadata_output_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with metadata_output_path.open('x', encoding='utf-8', newline='\n') as stream:
            json.dump(metadata, stream, indent=2, allow_nan=False)
            stream.write('\n')
    except Exception:
        release_output_path.unlink(missing_ok=True)
        raise
    return metadata


if __name__ == '__main__':
    raise SystemExit('the historical pre-pulse export command is retired')
