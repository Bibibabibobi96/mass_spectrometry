"""Project validated RF source rows into the established SIMION representation."""
from msplatform.contracts.particle_physics import kinetic_energy_ev


def render_canonical_rows(rows, *, mass_amu: float, charge: int, transverse_origin_mm: float,
        axial_shift_mm: float, particle_id_min: int | None = None, particle_id_max: int | None = None,
        simion_particle_id_offset: int = 0) -> tuple[str, str, int]:
    if simion_particle_id_offset < 0:
        raise ValueError("SIMION particle ID offset must be non-negative")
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
        pa_x = transverse_origin_mm + float(row["x_mm"])
        pa_y = transverse_origin_mm + float(row["y_mm"])
        pa_z = axial_shift_mm + float(row["z_mm"])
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
