"""Pure projection of the original OA birth cohort into an explicit local PA frame."""
from __future__ import annotations
import math
from typing import Any,Mapping
from msplatform.contracts.particle_physics import kinetic_energy_ev

_PROJECTION_FIELDS = {
    "source_frame", "workbench_mapping", "local_pa_span_mm", "iob_origin_rule",
    "local_exit_z_mm", "focus_plane_padding_mm", "positive_z_enclosure_padding_mm", "semantics",
}


def _finite(value: object, label: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{label} must be finite")
    try:
        result = float(value)
    except (TypeError, ValueError) as error:
        raise ValueError(f"{label} must be finite") from error
    if not math.isfinite(result):
        raise ValueError(f"{label} must be finite")
    return result

def source_interval(plan: Mapping[str,Any], local_exit_z_mm: float) -> tuple[float, float]:
    if plan.get("role") != "orthogonal_accelerator_component_focus_pa_plan":
        raise ValueError("provider focus plan identity is invalid")
    domain=plan["numerical_domain"]
    layout=plan["layout"]
    planned_exit = _finite(domain.get("local_exit_z_mm"), "provider plan local exit")
    if not math.isclose(planned_exit, local_exit_z_mm, rel_tol=0.0, abs_tol=1.0e-9):
        raise ValueError("provider plan local exit differs from resolved projection")
    # Derive the interval from the owned electrode planes.  Older PA plans
    # serialized their source centre in the exit-adjacent region; accepting that
    # metadata would reintroduce the coordinate error while the PA fields remain
    # physically identical and safely reusable.
    gap_1 = _finite(layout.get("gap_1_mm"), "provider first-gap length")
    gap_2 = _finite(layout.get("gap_2_mm"), "provider second-gap length")
    minimum = gap_2
    maximum = gap_2 + gap_1
    if not minimum < maximum:
        raise ValueError("provider source interval is invalid")
    return minimum, maximum

def project_focus_source(rows,*,spec,projection,provider_plan):
    """Preserve contiguous source IDs, first-gap membership, units and exit-z shift."""
    mapping = projection
    if (
        mapping.get("source_frame") != spec["frame_id"]
        or mapping.get("workbench_mapping") != "identity_xyz_with_local_exit_z_translation_v1"
        or mapping.get("iob_origin_rule") != "x_mirror_plane__negative_half_y__local_z_zero_v1"
        or set(mapping) != _PROJECTION_FIELDS
        or not isinstance(mapping.get("local_pa_span_mm"), list)
        or len(mapping["local_pa_span_mm"]) != 3
    ):
        raise ValueError("component SIMION projection contract is unsupported")
    spans = tuple(_finite(value, "component SIMION PA span") for value in mapping["local_pa_span_mm"])
    if min(spans) <= 0.0:
        raise ValueError("component SIMION PA span is invalid")
    exit_z = _finite(mapping["local_exit_z_mm"], "resolved local exit")
    source_minimum, source_maximum = source_interval(provider_plan, exit_z)
    beams: list[dict[str, Any]] = []
    source_states: list[dict[str, Any]] = []
    for expected, row in enumerate(rows, 1):
        source_z = _finite(row["z_mm"], "release source z")
        if not source_minimum < source_z < source_maximum:
            raise ValueError("release source is outside the provider first acceleration gap")
        vx, vy, vz = (_finite(row[key], key) for key in ("vx_m_s", "vy_m_s", "vz_m_s"))
        mass = _finite(row["mass_amu"], "release mass")
        energy = kinetic_energy_ev(mass, vx, vy, vz)
        time_of_birth = _finite(row["birth_time_s"], "release birth time") * 1.0e6
        x, y = _finite(row["x_mm"], "release x"), _finite(row["y_mm"], "release y")
        z = source_z + exit_z
        beams.append({"tob": time_of_birth, "mass": mass,
                      "charge": int(row["charge_state"]), "x": x, "y": y, "z": z,
                      "direction": (vx, vy, vz), "ke": energy, "cwf": 1, "color": 3})
        source_states.append({"particle_id": expected, "t": time_of_birth, "x": x, "y": y, "z": z,
                              "vx": vx * 1.0e-3, "vy": vy * 1.0e-3, "vz": vz * 1.0e-3, "ke": energy})
    return dict(beams=beams,source_states=source_states,mapping=mapping,
        provider_source_exit_interval_mm=[source_minimum,source_maximum])
