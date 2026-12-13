"""SIMION GEM emitters and native PA geometry planning for the MR analyzer."""
from __future__ import annotations

import copy
import math
import struct
from typing import Any, Iterable, Mapping

from msplatform.adapters.simion.gem_primitives import extrude_polygon_bands
from msplatform.contracts.native_grid import _grid_shape
from msplatform.components.multi_reflection_tof.geometry_contract import CENTRAL_GROUND_ELECTRODE_ID

IP_PROVIDER = "ion_processor"


def _number(value: float) -> str:
    return f"{value:.12g}"


def _box(values: Iterable[float]) -> str:
    return "box3D(" + ",".join(_number(value) for value in values) + ")"


def _mirror_lines(resolved: dict[str, object], id_map: Mapping[int, int] | None = None) -> list[str]:
    lines = [
        "  ; Each active mirror electrode has its own CAD 580 x 30-mm bounded aperture.",
        "  ; The aperture terminates before both y ends and does not pass through end plates in z.",
    ]
    for electrode in resolved["mirror_electrodes"]:
        native_id = electrode["id"] if id_map is None else id_map[electrode["id"]]
        if "polygon_yz_mm" in electrode:
            lines.extend(_mirror_polygon_lines(electrode, native_id))
            continue
        lines.extend((
            f"  e({native_id}) {{",
            f"    {_box(electrode['box'])}",
            f"    notin_inside {{ {_box(electrode['beam_slot'])} }}",
            "  }",
        ))
    return lines


def _mirror_polygon_lines(solid: dict, electrode_id: int) -> list[str]:
    """Emit the tilted solid and independently x-bounded holes via official GEM primitives.

    Uses the existing extrude_yz/polyline path, supported by SIMION 2020
    examples/geometry/disc_segmented.gem; no AABB is emitted as a tilted solid.
    """
    lines = [f"  e({electrode_id}) {{",
             *(f"    {term}" for term in extrude_polygon_bands(solid["x"], solid["polygon_yz_mm"]))]
    for hole in solid["holes"]:
        lines.extend(f"    notin_inside {{ {term} }}" for term in
                     extrude_polygon_bands(hole["x"], hole["polygon_yz_mm"]))
    return [*lines, "  }"]


def _mirror_ground_shield_lines(resolved: dict[str, object], id_map: Mapping[int, int] | None = None, shield_ids: tuple[int, int] | None = None) -> list[str]:
    """Emit the CAD-derived inner grounded mirror end plates as shared 0-V ID 15."""
    if resolved.get("mirror_convergence_transform") is not None:
        lines = []
        for index, shield in enumerate(resolved["mirror_ground_shields"]):
            lines.extend(_mirror_polygon_lines(shield, CENTRAL_GROUND_ELECTRODE_ID if shield_ids is None else shield_ids[index]))
        for closure in resolved["mirror_e_closures"]:
            lines.extend(_mirror_polygon_lines(closure, closure["id"] if id_map is None else id_map[closure["id"]]))
        return lines
    inner_slot = _box(resolved["mirror_inner_shield_slot"])
    if shield_ids is not None:
        lines = []
        for shield, native_id in zip(resolved["mirror_ground_shields"], shield_ids, strict=True):
            lines.extend((f"  e({native_id}) {{", f"    {_box(shield['box'])}"))
            if shield["role"] == "inner_stripe_facing_4mm_slot":
                lines.append(f"    notin_inside {{ {inner_slot} }}")
            lines.append("  }")
        for closure in resolved["mirror_e_closures"]:
            lines.extend((f"  e({id_map[closure['id']]}) {{", f"    {_box(closure['box'])}", "  }"))
        return lines
    lines = [
        "  ; CAD inner end plates: Stripe-facing 5-mm shields have 4-mm slots.",
        f"  e({CENTRAL_GROUND_ELECTRODE_ID}) {{",
    ]
    for shield in resolved["mirror_ground_shields"]:
        lines.append(f"    {_box(shield['box'])}")
        if shield["role"] == "inner_stripe_facing_4mm_slot":
            lines.append(f"    notin_inside {{ {inner_slot} }}")
    lines.append("  }")
    for closure in resolved["mirror_e_closures"]:
        lines.extend((f"  e({closure['id']}) {{", f"    {_box(closure['box'])}", "  }"))
    return lines


def _stripe_lines(resolved: dict[str, object], id_map: Mapping[int, int] | None = None) -> list[str]:
    slot = _box(resolved["stripe_slot"])
    lines = ["  ; Four physical curved Stripe conductors; pairs (11,12) and (13,14) share biases."]
    for electrode in resolved["stripe_electrodes"]:
        native_id = electrode["id"] if id_map is None else id_map[electrode["id"]]
        lower, upper = electrode["x"]
        lines.extend((
            f"  e({native_id}) {{",
            *(f"    {term}" for term in extrude_polygon_bands([lower, upper], electrode["polygon_yz_mm"])),
            *(f"    {term}" for term in extrude_polygon_bands([lower, upper], electrode["terminal_polygon_yz_mm"])),
            # SIMION's official ``notin_inside`` preserves CAD-face nodes.
            # Thus a 4-mm channel retains metal at x=±2 mm, not ±3 mm.
            f"    notin_inside {{ {slot} }}",
            "  }",
        ))
    return lines


def _central_ground_lines(resolved: dict[str, object], id_map: Mapping[int, int] | None = None) -> list[str]:
    """Emit one whole native Foil-2 body minus its two rectangular windows."""
    native_id = CENTRAL_GROUND_ELECTRODE_ID if id_map is None else id_map[CENTRAL_GROUND_ELECTRODE_ID]
    lines = ["  ; Whole Ion-Foil-2 with native short cubic and planar end features; no added bridges.",
             f"  e({native_id}) {{"]
    for body in resolved["central_ground_electrodes"]:
        lines.extend(f"    {term}" for term in extrude_polygon_bands(body["x"], body["polygon_yz_mm"]))
    lines.extend(f"    notin_inside {{ {_box(slot)} }}" for slot in resolved["central_ground_slots"])
    lines.append("  }")
    return lines


def _prism_ground_shield_lines(resolved: dict[str, object], id_map: Mapping[int, int] | None = None) -> list[str]:
    """Emit finite-y grounded frames with CAD-audited apertures."""
    lines = [
        "  ; Grounded prism frames retain their CAD finite-y bodies and nested triangular apertures.",
    ]
    for shield in resolved["prism_ground_shields"]:
        outer = [term for section in shield["body_sections"]
                 for term in extrude_polygon_bands(section["x"], section["polygon_yz_mm"])]
        aperture = extrude_polygon_bands(shield["x"], shield["prism_clearance_polygon_yz_mm"])
        native_id = shield["id"] if id_map is None else id_map[shield["id"]]
        lines.append(f"  e({native_id}) {{")
        lines.extend(f"    {term}" for term in outer)
        lines.append("    notin_inside_or_on {")
        lines.extend(f"      {term}" for term in aperture)
        lines.append("    }")
        for slot in shield.get("rectangular_slots_mm", []):
            lines.append("    ; CAD slot subtraction leaves the finite end lands as one continuous grounded body.")
            lines.append(f"    notin_inside {{ {_box(slot)} }}")
        lines.append("  }")
    return lines


def ordinary_pa_file_bytes(dimensions: list[int], pitch_mm: list[float]) -> int:
    """Forecast SIMION's ordinary GEM-save header and double node payload.

    SIMION 2020 lib/python/SIMION/PA.py load/save: mode -1 stores the 32-byte
    fixed header and implicit unit pitch. Nonunit pitch selects mode -2 and
    adds three double pitches (56-byte header). This is not a PA parser and
    does not broaden the mode -2-only affine-composition consumer.
    """
    header_bytes = struct.calcsize("<iidiiii")
    if pitch_mm != [1, 1, 1]:
        header_bytes += 3 * struct.calcsize("<d")
    return header_bytes + math.prod(dimensions) * struct.calcsize("<d")


def _analyzer_geometry_lines(resolved: dict[str, object], *, native_group_ids: Mapping[str, int] | None = None) -> list[str]:
    """Emit the same analyzer solids with optional explicit scientific-group IDs."""
    id_map = None
    shield_ids = None
    if native_group_ids is not None:
        from msplatform.components.multi_reflection_tof.assembly_interface import _component_electrodes, _scientific_groups
        from msplatform.adapters.simion.rf_electrode_mapping import SIMION_MAX_ADJUSTABLE_ELECTRODE_ID
        electrodes = _component_electrodes(resolved)
        groups = _scientific_groups(resolved, electrodes)
        names = [row['electrode_group_id'] for row in groups]
        if (not isinstance(native_group_ids, Mapping) or set(native_group_ids) != set(names)
                or any(type(v) is not int or not 1 <= v <= SIMION_MAX_ADJUSTABLE_ELECTRODE_ID for v in native_group_ids.values())
                or len(set(native_group_ids.values())) != len(names)):
            raise ValueError('MR native IDs must uniquely cover all scientific groups')
        id_map = {electrode['component_electrode_id']:native_group_ids[group['electrode_group_id']]
                  for electrode, group in zip(electrodes, groups[:len(electrodes)], strict=True)}
        shield_ids = (native_group_ids['positive_mirror_ground_shield'], native_group_ids['negative_mirror_ground_shield'])
    lines: list[str] = []
    lines.extend(_mirror_lines(resolved, id_map))
    lines.extend(_mirror_ground_shield_lines(resolved, id_map, shield_ids))
    lines.extend(_stripe_lines(resolved, id_map))
    lines.extend(_central_ground_lines(resolved, id_map))
    lines.append("  ; CAD-constrained triangular prism electrodes, emitted after ground bodies.")
    for prism in resolved["prism_electrodes"]:
        terms = " ".join(term for part in prism["parts"] for term in extrude_polygon_bands(part["x"], part["polygon_yz_mm"]))
        native_id = prism['id'] if id_map is None else id_map[prism['id']]
        lines.append(f"  e({native_id}) {{ {terms} }}")
    lines.extend(_prism_ground_shield_lines(resolved, id_map))
    return lines


def build_collision_overlay_plan(source: dict[str, Any], domain: dict[str, Any]) -> dict[str, Any]:
    """Encode the admitted same-CSG occupancy with exact native storage forecast."""
    box, pitch, dimensions, probes = (domain[key] for key in ("box_mm", "pitch_mm", "dimensions", "priority_probes"))
    gem = ("; Same complete analyzer CSG; collision only, no Refine or Fast Adjust.\npa_define("
           + ",".join(map(str, dimensions)) + ",planar,x,electric_,,"
           + ",".join(format(v, ".17g") for v in pitch) + ",surface=fractional)\nlocate("
           + ",".join(format(-v, ".17g") for v in box[:3]) + ") {\n"
           + "\n".join(_analyzer_geometry_lines(source["geometry"])) + "\n}\n")
    pa_bytes = ordinary_pa_file_bytes(dimensions, pitch)
    # Fractional surface storage is unknown before native GEM conversion. Reserve
    # another full PA plus evidence; the owner still measures the actual output.
    committed = 2*pa_bytes + 16*1024**2
    return dict(box_mm=box, origin_mm=box[:3], pitch_mm=pitch, dimensions=dimensions,
                symmetry="x", pa_bytes=pa_bytes, committed_new_bytes=committed,
                surface_allowance_bytes=pa_bytes, priority_probes=copy.deepcopy(probes), gem=gem,
                refine_performed=False, fast_adjust_performed=False, refinable=False)


def assembly_grid_plan(box: list, pitch: list, boundary: str, convergence: float) -> dict:
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in pitch):
        raise ValueError("finite numeric assembly input required")
    pitch = [float(v) for v in pitch]
    if len(pitch) != 3 or any(v <= 0 for v in pitch):
        raise ValueError("MR grid requires three positive spacings")
    dimensions = _grid_shape(box, pitch)
    return {
        "box_mm": box,
        "pitch_mm": pitch,
        "dimensions": dimensions,
        "mirror_axes": ["x"],
        "surface": "fractional",
        "boundary_mode": boundary,
        "convergence_v": convergence,
        "ordinary_static_pa": True,
        "parent_label": None if boundary == "grounded_enclosure" else "parent",
    }
