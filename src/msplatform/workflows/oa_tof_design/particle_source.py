"""Validate and generate OA-TOF ION11 sources through the public workflow CLI."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
from typing import Any

from msplatform.io.file_identity import file_sha256
from msplatform.particle_release import dotnet_gaussian_box_ion11 as generator
from msplatform.particle_release.dotnet_gaussian_box_ion11 import (
    _serialized_particle_source,
    generate_particle_source,
)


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


def _write_json_atomically(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    payload = json.dumps(value, indent=2, sort_keys=True) + "\n"
    temporary.write_text(payload, encoding="utf-8")
    os.replace(temporary, path)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate or byte-validate the OA SIMION ION11 source (11-column ASCII CSV with CRLF).",
        epilog=("Charge is signed integer charge state z in elementary-charge units, not coulombs; "
                "mass is amu, not m/z. Energies are kinetic eV, not energy per charge. "
                "Sampling preserves the historical seeded .NET Framework System.Random-compatible sequence "
                "and draw order, not a NumPy RNG. Byte validation proves deterministic reproduction, "
                "not statistical or solver qualification."),
    )
    parser.add_argument("--particle-count", type=int, default=100, help="Number of source rows; ordinary legacy standard counts are 100 or 1000.")
    parser.add_argument("--mass-amu", type=float, default=524, help="Particle mass in amu, not mass-to-charge ratio.")
    parser.add_argument("--charge", type=int, default=1, help="Signed nonzero integer charge state z in units of elementary charge e; not coulombs.")
    parser.add_argument("--energy-mean-ev", type=float, default=5, help="Mean of the underlying Gaussian kinetic-energy input in eV; not eV per charge.")
    parser.add_argument("--energy-std-ev", type=float, default=0.4, help="Underlying Gaussian kinetic-energy standard deviation in eV; positive-energy rejection is unchanged.")
    parser.add_argument("--half-width-mm", type=float, default=0.5, help="Default Cartesian source-box half-width in mm for each axis.")
    parser.add_argument("--half-width-x-mm", type=float, help="Explicit x half-width in mm; otherwise use --half-width-mm.")
    parser.add_argument("--half-width-y-mm", type=float, help="Explicit y half-width in mm; otherwise use --half-width-mm.")
    parser.add_argument("--half-width-z-mm", type=float, help="Explicit z half-width in mm; otherwise use --half-width-mm.")
    parser.add_argument("--center-x-mm", type=float, default=-48.8, help="Caller-frame source-box center x in mm.")
    parser.add_argument("--center-y-mm", type=float, default=0.0, help="Caller-frame source-box center y in mm.")
    parser.add_argument("--center-z-mm", type=float, default=-18.42918680341103, help="Caller-frame source-box center z in mm.")
    parser.add_argument("--seed", type=int, default=20260713, help="Integer seed for the historical .NET Framework-compatible sequence; not a NumPy seed stream.")
    parser.add_argument("--output", type=Path, required=True, help="ION11 source path, generated or checked byte-for-byte in --validate-existing mode.")
    parser.add_argument("--allow-nonstandard-diagnostic-count", action="store_true", help="Explicitly permit other positive counts for diagnostics; no new qualification.")
    parser.add_argument("--validate-existing", action="store_true", help="Rebuild from these inputs and byte-check the existing ION11 file instead of writing it.")
    parser.add_argument("--validation-report", type=Path, help="JSON report path, required only with --validate-existing.")
    args = parser.parse_args()
    if args.particle_count not in (100, 1000) and not args.allow_nonstandard_diagnostic_count:
        raise ValueError("Standard particle count must be N=100 or N=1000; use the explicit diagnostic override otherwise")
    half_widths = tuple(
        args.half_width_mm if value is None else value
        for value in (args.half_width_x_mm, args.half_width_y_mm, args.half_width_z_mm)
    )
    generation_arguments = {
        "particle_count": args.particle_count,
        "mass_amu": args.mass_amu,
        "charge": args.charge,
        "energy_mean_ev": args.energy_mean_ev,
        "energy_std_ev": args.energy_std_ev,
        "half_width_xyz_mm": half_widths,
        "center_xyz_mm": (args.center_x_mm, args.center_y_mm, args.center_z_mm),
        "seed": args.seed,
    }
    if args.validate_existing:
        if args.validation_report is None:
            parser.error("--validate-existing requires --validation-report")
        validation = validate_particle_source(source_path=args.output, **generation_arguments)
        _write_json_atomically(args.validation_report, validation)
        print(f"validated={args.output.resolve()} N={args.particle_count} sha256={validation['source_sha256']}")
    else:
        if args.validation_report is not None:
            parser.error("--validation-report requires --validate-existing")
        lines = generate_particle_source(**generation_arguments)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_bytes(_serialized_particle_source(lines))
        print(f"generated={args.output.resolve()} N={args.particle_count} mass_amu={args.mass_amu} charge={args.charge} seed={args.seed}")


if __name__ == "__main__":
    main()
