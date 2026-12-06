"""Generate the fixed paired realization of the SIMION built-in quad source."""

from __future__ import annotations

from msplatform.contracts.transport_interface import transport_observations


import argparse
import json
import math
from pathlib import Path
from typing import Any

import numpy as np

from msplatform.contracts.particle_physics import AMU_KG, ELEMENTARY_CHARGE_C
from msplatform.contracts.particle_count import validate_positive_particle_count
from msplatform.particle_release.numpy_ion11_box import (
    render_numpy_ion11_box_table,
    sample_numpy_ion11_box_latent,
)
from msplatform.io.release_state_table import (
    read_release_state_table, release_state_identity, write_release_state_table,
)


SEED = 20260716
MASTER_COUNT = 1000


OFFICIAL_SOURCE_PATH = Path(__file__).resolve().parent / "variants" / "quadrupole" / "config" / "official_particle_source.json"


def _official_distribution() -> dict[str, Any]:
    """Read the declared source parameters; particle_release owns the sampler."""
    source = json.loads(OFFICIAL_SOURCE_PATH.read_text(encoding="utf-8-sig"))
    if not isinstance(source, dict):
        raise ValueError("official particle source must be an object")
    return source


def generate(count: int = 100) -> np.ndarray:
    validate_positive_particle_count(count)
    source = _official_distribution()
    latent = sample_numpy_ion11_box_latent(
        distribution=source,
        seed=SEED,
        particle_count=count,
        master_particle_count=MASTER_COUNT,
    )
    energy = source["kinetic_energy_eV"]
    return render_numpy_ion11_box_table(
        latent=latent,
        mass_amu=float(source["mass_amu"]),
        charge_state=int(source["charge_state"]),
        axial_mm=float(source["position_mm"]["axial"]),
        energy_min_ev=float(energy["min"]),
        energy_max_ev=float(energy["max"]),
        cwf=float(source["cwf"]),
        color=float(source["color"]),
    )


def generate_canonical(count: int, resolved_design: dict[str, object]) -> list[dict[str, int | float]]:
    """Project the official local ION11 realization onto the governed release plane."""
    source = generate(count)
    release_z_mm = float(
        transport_observations(resolved_design)["release_plane_z_mm"]  # type: ignore[index]
    )
    rows: list[dict[str, int | float]] = []
    for particle_id, values in enumerate(source, start=1):
        birth_us, mass_amu, charge_state = values[:3]
        transverse_1_mm, transverse_2_mm = values[4:6]
        azimuth_rad = math.radians(values[6])
        elevation_rad = math.radians(values[7])
        energy_eV = values[8]
        speed_m_s = math.sqrt(
            2.0 * energy_eV * ELEMENTARY_CHARGE_C / (mass_amu * AMU_KG)
        )
        axial_fraction = math.cos(elevation_rad) * math.cos(azimuth_rad)
        transverse_1_fraction = math.cos(elevation_rad) * math.sin(azimuth_rad)
        transverse_2_fraction = math.sin(elevation_rad)
        rows.append(
            {
                "particle_id": particle_id,
                "birth_time_s": float(birth_us * 1e-6),
                "x_mm": float(transverse_2_mm),
                "y_mm": float(-transverse_1_mm),
                "z_mm": float(release_z_mm),
                "vx_m_s": float(-speed_m_s * transverse_1_fraction),
                "vy_m_s": float(-speed_m_s * transverse_2_fraction),
                "vz_m_s": float(speed_m_s * axial_fraction),
                "mass_amu": float(mass_amu),
                "charge_state": int(charge_state),
            }
        )
    return rows


def write_canonical(
    output: Path, count: int, resolved_design_path: Path
) -> None:
    resolved = json.loads(resolved_design_path.read_text(encoding="utf-8-sig"))
    write_release_state_table(output, generate_canonical(count, resolved))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", type=Path)
    parser.add_argument("--check-canonical", type=Path)
    parser.add_argument("--resolved-design", type=Path)
    parser.add_argument("--particles", type=int, default=100)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--canonical-output", type=Path)
    args = parser.parse_args()
    generated = generate(args.particles)
    if args.check:
        current = np.loadtxt(args.check, delimiter=",")
        if current.shape != generated.shape or not np.allclose(current, generated, atol=5e-10, rtol=0):
            raise SystemExit("fixed particle table does not match seed/distribution contract")
    elif args.output or not args.canonical_output:
        output = args.output or Path(f"official_fixed_{args.particles}.ion")
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open("w", encoding="ascii", newline="\n") as stream:
            np.savetxt(stream, generated, delimiter=",", fmt="%.12g")
    if args.check_canonical or args.canonical_output:
        if args.resolved_design is None:
            parser.error("--resolved-design is required for canonical output or check")
        target = args.check_canonical or args.canonical_output
        if args.check_canonical:
            expected = generate_canonical(
                args.particles, json.loads(args.resolved_design.read_text(encoding="utf-8-sig")),
            )
            actual = read_release_state_table(args.check_canonical)
            if release_state_identity(actual) != release_state_identity(expected):
                raise SystemExit("canonical particle table differs from governed source")
        else:
            write_canonical(target, args.particles, args.resolved_design)
    if args.check or args.check_canonical:
        print("STATUS=PASS")


if __name__ == "__main__":
    main()
