"""Convert the solver-neutral multipole particle table to SIMION FLY2 and Lua states."""

from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path

from msplatform.contracts.particle_physics import (
    AMU_KG,
    ELEMENTARY_CHARGE_C,
    kinetic_energy_ev,
)
from msplatform.components.rf_multipole.source_validation import load_validated_source
from msplatform.adapters.simion.particle_source_wire import render_source_states, render_standard_beams
from msplatform.components.rf_multipole.interface_geometry import transport_numerical_domain


def _ion11_rows(
    source: Path,
    *,
    particle_id_min: int | None = None,
    particle_id_max: int | None = None,
) -> list[list[str]]:
    rows = list(csv.reader(source.read_text(encoding="utf-8-sig").splitlines()))
    for index, row in enumerate(rows, start=1):
        if len(row) != 11:
            raise ValueError(f"row {index} has {len(row)} columns, expected 11")
    if particle_id_min is not None or particle_id_max is not None:
        if (
            particle_id_min is None
            or particle_id_max is None
            or particle_id_min < 1
            or particle_id_max < particle_id_min
        ):
            raise ValueError("ION11 particle ID batch interval is invalid")
        rows = rows[particle_id_min - 1 : particle_id_max]
        if len(rows) != particle_id_max - particle_id_min + 1:
            raise ValueError("ION11 particle ID batch interval is not a complete source slice")
    return rows


def render_ion11_fly2(
    source: Path,
    axial_offset_mm: float = 0.0,
    *,
    particle_id_min: int | None = None,
    particle_id_max: int | None = None,
) -> str:
    """Render the established eleven-column SIMION source without numeric drift."""
    rows = _ion11_rows(source, particle_id_min=particle_id_min, particle_id_max=particle_id_max)
    beams = []
    for row in rows:
        tob, mass, charge, x, y, z, az, el, energy, cwf, color = row
        if axial_offset_mm != 0.0:
            x = f"{float(x) + axial_offset_mm:.12g}"
        beams.append(
            {
                "tob": tob,
                "mass": mass,
                "charge": charge,
                "x": x,
                "y": y,
                "z": z,
                "ke": energy,
                "az": az,
                "el": el,
                "cwf": cwf,
                "color": color,
            }
        )
    return render_standard_beams(beams)


def render_ion11_source_states(
    source: Path,
    axial_offset_mm: float = 0.0,
    *,
    particle_id_min: int | None = None,
    particle_id_max: int | None = None,
) -> str:
    """Render exact pre-integration states in the established SIMION workbench frame."""
    states = []
    rows = _ion11_rows(source, particle_id_min=particle_id_min, particle_id_max=particle_id_max)
    for index, row in enumerate(rows, start=1):
        tob, mass, _, axial, transverse_1, transverse_2, azimuth, elevation, energy, _, _ = map(float, row)
        speed = math.sqrt(2 * energy * ELEMENTARY_CHARGE_C / (mass * AMU_KG))
        az, el = math.radians(azimuth), math.radians(elevation)
        v_sim = (
            speed * math.cos(el) * math.cos(az),
            speed * math.cos(el) * math.sin(az),
            speed * math.sin(el),
        )
        states.append(
            {
                "particle_id": index,
                "t": tob,
                "x": axial + axial_offset_mm,
                "y": transverse_1,
                "z": transverse_2,
                "vx": v_sim[0] / 1000,
                "vy": v_sim[2] / 1000,
                "vz": -v_sim[1] / 1000,
                "ke": energy,
            }
        )
    return render_source_states(states)


def render_canonical_source(
    particles: Path,
    resolved_design: Path,
    *,
    source_family_path: Path | None = None,
    operating_point_id: str | None = None,
    expected_source_family_sha256: str | None = None,
    expected_kinetic_energy_ev: float | None = None,
    volume_snapshot_receipt_path: Path | None = None,
    release_spec_path: Path | None = None,
    release_receipt_path: Path | None = None,
    particle_id_min: int | None = None,
    particle_id_max: int | None = None,
    simion_particle_id_offset: int = 0,
) -> tuple[str, str, int]:
    """Project canonical particles into the SIMION workbench frame."""
    resolved = json.loads(resolved_design.read_text(encoding="utf-8-sig"))
    metadata, rows = load_validated_source(
        particles,
        resolved,
        source_family_path=source_family_path,
        operating_point_id=operating_point_id,
        expected_source_family_sha256=expected_source_family_sha256,
        expected_kinetic_energy_ev=expected_kinetic_energy_ev,
        volume_snapshot_receipt_path=volume_snapshot_receipt_path,
        release_spec_path=release_spec_path,
        release_receipt_path=release_receipt_path,
    )
    if simion_particle_id_offset < 0:
        raise ValueError("SIMION particle ID offset must be non-negative")
    mass_amu = float(metadata["mass_amu"])
    enclosure = resolved["geometry_mm"]["enclosure"]
    rectangular = enclosure["model"] == "rectangular_reference_enclosure_v1"
    domain = transport_numerical_domain(resolved)
    origin = 0.0 if rectangular else float(domain["radius_mm"])
    z_shift = 0.0 if rectangular else -float(domain["z_min_mm"])
    charge = int(resolved["particle_source"]["charge_state"])
    if particle_id_min is not None or particle_id_max is not None:
        if (
            particle_id_min is None
            or particle_id_max is None
            or particle_id_min < 1
            or particle_id_max < particle_id_min
        ):
            raise ValueError("particle ID batch interval is invalid")
        rows = [row for row in rows if particle_id_min <= int(row["particle_id"]) <= particle_id_max]
        if len(rows) != particle_id_max - particle_id_min + 1:
            raise ValueError("particle ID batch interval is not a complete canonical source slice")
    fly = ["particles {", "  coordinates = 0,"]
    states = ["return {"]
    for row in rows:
        vx, vy, vz = (float(row[key]) for key in ("vx_m_s", "vy_m_s", "vz_m_s"))
        ke = kinetic_energy_ev(mass_amu, vx, vy, vz)
        pa_x = origin + float(row["x_mm"])
        pa_y = origin + float(row["y_mm"])
        pa_z = z_shift + float(row["z_mm"])
        x, y, z = pa_z, -pa_y, pa_x
        wb_vx, wb_vy, wb_vz = vz, -vy, vx
        tob = float(row["birth_time_s"]) * 1e6
        fly.extend(
            [
                "  standard_beam {",
                f"    n=1, tob={tob:.12g}, mass={mass_amu:.12g}, charge={charge}, ke={ke:.12g},",
                f"    position=vector({x:.12g},{y:.12g},{z:.12g}),",
                f"    direction=vector({wb_vx:.12g},{wb_vy:.12g},{wb_vz:.12g}), cwf=1, color=3",
                "  },",
            ]
        )
        simion_particle_id = int(row["particle_id"]) - simion_particle_id_offset
        if simion_particle_id < 1:
            raise ValueError("SIMION particle ID offset exceeds the canonical source slice")
        states.append(
            f"  [{simion_particle_id}]={{t={tob:.12g},x={x:.12g},y={y:.12g},z={z:.12g},"
            f"vx={wb_vx / 1000:.12g},vy={wb_vy / 1000:.12g},vz={wb_vz / 1000:.12g},ke={ke:.12g}}},"
        )
    fly.append("}\n")
    states.append("}\n")
    return "\n".join(fly), "\n".join(states), len(rows)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--particles", required=True, type=Path)
    parser.add_argument("--resolved-design", required=True, type=Path)
    parser.add_argument("--source-family", type=Path)
    parser.add_argument("--operating-point")
    parser.add_argument("--expected-source-family-sha256")
    parser.add_argument("--expected-kinetic-energy-ev", type=float)
    parser.add_argument("--volume-snapshot-receipt", type=Path)
    parser.add_argument("--release-spec", type=Path)
    parser.add_argument("--release-receipt", type=Path)
    parser.add_argument("--particle-id-min", type=int)
    parser.add_argument("--particle-id-max", type=int)
    parser.add_argument("--simion-particle-id-offset", type=int, default=0)
    parser.add_argument("--fly2", required=True, type=Path)
    parser.add_argument("--source-states-lua", required=True, type=Path)
    args = parser.parse_args()
    args.fly2.parent.mkdir(parents=True, exist_ok=True)
    args.source_states_lua.parent.mkdir(parents=True, exist_ok=True)
    fly, states, count = render_canonical_source(
        args.particles,
        args.resolved_design,
        source_family_path=args.source_family,
        operating_point_id=args.operating_point,
        expected_source_family_sha256=args.expected_source_family_sha256,
        expected_kinetic_energy_ev=args.expected_kinetic_energy_ev,
        volume_snapshot_receipt_path=args.volume_snapshot_receipt,
        release_spec_path=args.release_spec,
        release_receipt_path=args.release_receipt,
        particle_id_min=args.particle_id_min,
        particle_id_max=args.particle_id_max,
        simion_particle_id_offset=args.simion_particle_id_offset,
    )
    args.fly2.write_text(fly, encoding="ascii")
    args.source_states_lua.write_text(states, encoding="ascii")
    print(f"MULTIPOLE_SIMION_SOURCE=PASS FORMAT=canonical PARTICLES={count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
