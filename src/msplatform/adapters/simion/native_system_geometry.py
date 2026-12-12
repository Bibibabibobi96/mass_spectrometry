"""Emit MR-owned static geometry projections for the native system runtime.

The pulsed runtime retains separate analyser/accelerator instances. The static
C0 projection instead consumes their frozen assembly and voltage authority;
it does not derive a second accelerator geometry or a trajectory qualification.
"""

from __future__ import annotations

import math
import re

from msplatform.adapters.simion.mr_geometry import _box, _number
from msplatform.adapters.simion.mr_geometry import _analyzer_geometry_lines
from msplatform.adapters.simion.mr_geometry import resolve_mr_geometry as resolve_geometry
from msplatform.contracts.machine_contracts import ModelContractError
from msplatform.contracts.native_grid import _grid_shape


def build_static_c0_gem(
    resolved_geometry: dict,
    voltage_authority: dict,
    numerical_grid: dict,
    *,
    boundary_mode: str,
    collision_electrode_group_ids: tuple[str, ...] | None = None,
) -> tuple[str, dict]:
    """Emit ordinary static GEM from frozen millimetre bodies and voltages.

    Grounded enclosure writes five zero-volt faces, never the x mirror plane.
    The local x-mirror/five-face mode writes no exterior electrodes: the public
    local builder supplies parent-field Dirichlet values on those five faces.
    Collision mode reuses the solid CSG, excludes ideal sheets and artificial
    boundaries, and uses disjoint electrode IDs instead of physical voltages.
    Official GEM reference: https://simion.com/info/gem_geometry_file.html
    """
    collision_only = collision_electrode_group_ids is not None
    geometry, authority, plan = resolved_geometry, voltage_authority, numerical_grid
    bounds, pitch = plan["box_mm"], plan["pitch_mm"]
    boundary = authority["boundary_contract"]
    if boundary_mode not in ("grounded_enclosure", "x_mirror_five_faces"):
        raise ValueError("Unsupported C0 boundary mode.")
    if (
        len(bounds) != 6
        or len(pitch) != 3
        or not all(math.isfinite(v) for v in (*bounds, *pitch))
        or any(v <= 0 for v in pitch)
        or any(bounds[i + 3] <= bounds[i] for i in range(3))
    ):
        raise ValueError("Finite positive C0 numerical grid required.")
    dimensions = _grid_shape(bounds, pitch)
    if (
        dimensions != plan["dimensions"]
        or plan["mirror_axes"] != ["x"]
        or plan["surface"] != "fractional"
    ):
        raise ValueError("C0 grid dimensions, x mirror or fractional surface differs.")
    if boundary["mode"] != "grounded_enclosure" or boundary["voltage_v"] != 0 or bounds[0] != 0:
        raise ValueError("C0 five-face voltage or x symmetry differs.")
    parent_bounds = boundary["box_mm"]
    if boundary_mode == "grounded_enclosure" and bounds != parent_bounds:
        raise ValueError("Grounded C0 domain differs from frozen boundary.")
    if any(bounds[i] < parent_bounds[i] or bounds[i + 3] > parent_bounds[i + 3] for i in range(3)):
        raise ValueError("Local C0 domain extends outside its parent boundary.")
    voltages = authority["analyzer_electrode_voltages_v"]
    if len(voltages) != 20 or not all(math.isfinite(v) for v in voltages):
        raise ValueError("Complete finite analyzer 20-slot voltage authority required.")
    components = {
        (v["component_namespace"], v["component_electrode_id"]): v["voltage_v"]
        for v in authority["component_voltages_v"]
    }
    if len(components) != len(authority["component_voltages_v"]):
        raise ValueError("Duplicate component voltage identity.")
    if not all(math.isfinite(v) for v in components.values()):
        raise ValueError("Complete finite component voltage authority required.")
    if collision_only and boundary_mode != "grounded_enclosure":
        raise ValueError("Collision carrier must cover the full frozen enclosure.")
    analyzer_collision_ids = {}
    collision_ids = {}
    if collision_only:
        # A Fly collision needs two marked rows. Subdivide only the axial
        # spacing of this carrier so movable thin rings cannot drop to one row.
        accelerator = authority["assembly"]["accelerator_resolved_electrodes"]
        frames = [row[key] for rows, key in ((accelerator["rings"], "outer_box_mm"),
                                             (accelerator["grid_supports"], "frame_outer_box_mm"))
                  for row in rows]
        if frames:
            thickness = min(row["z_max_mm"] - row["z_min_mm"] for row in frames)
            if not math.isfinite(thickness) or thickness <= 0:
                raise ValueError("Collision frames require finite positive axial thickness.")
            subdivisions = max(1, math.ceil(2 * pitch[2] / thickness))
            pitch = [*pitch[:2], pitch[2] / subdivisions]
            dimensions = _grid_shape(bounds, pitch)
        groups = collision_electrode_group_ids
        if (not isinstance(groups, tuple) or not groups
                or any(not isinstance(group, str) or not group for group in groups)
                or len(groups) != len(set(groups))):
            raise ValueError("Collision geometry needs unique ordered physical electrode groups.")
        analyzer_collision_ids = {group: i for i, group in enumerate(groups, 1)}
        collision_ids = {key: i for i, key in enumerate(sorted(components), len(groups) + 1)}
    lines = [
        "; Frozen collision occupancy, no field solution." if collision_only else
        "; Frozen C0 ordinary static geometry; no field or trajectory qualification.",
        "pa_define("
        + ",".join(map(str, dimensions))
        + ",planar,x,electrostatic,, "
        + ",".join(_number(v) for v in pitch)
        + ",surface=fractional)",
        "locate(" + ",".join(_number(-v) for v in bounds[:3]) + ") {",
    ]
    analyzer = _analyzer_geometry_lines(geometry, native_group_ids=analyzer_collision_ids or None)
    ids = [int(v) for v in re.findall(r"\be\((\d+)\)", "\n".join(analyzer))]
    if not collision_only and any(not 1 <= v <= 20 for v in ids):
        raise ValueError("Analyzer geometry ID outside its own 20-slot namespace.")
    for line in analyzer:
        lines.append(line if collision_only else
                     re.sub(r"\be\((\d+)\)", lambda m: "e(" + format(voltages[int(m[1]) - 1], ".17g") + ")", line))
    assembly = authority["assembly"]
    oa = assembly["accelerator_resolved_electrodes"]
    # Frozen coordinates are centred component coordinates. Map through provider PA then MR IOB.
    offset = [a + b for a, b in zip(oa["local_to_pa_translation_mm"], assembly["accelerator_iob_origin_mm"])]
    if offset[0] != 0 or oa["acceleration_direction"] != "-z":
        raise ValueError("OA x mirror/axis mapping differs.")
    records = []
    physical_samples = []

    def component_box(box: dict) -> list[float]:
        return [float(box[f"{axis}_{side}_mm"]) + offset[i] for side in ("min", "max") for i, axis in enumerate("xyz")]

    def emit(name: str, item: dict, outer_key: str, holes: tuple[str, ...] = ()) -> None:
        key = ("accelerator", item["component_electrode_id"])
        voltage = collision_ids[key] if collision_only else components[key]
        if not math.isfinite(voltage):
            raise ValueError("Nonfinite component voltage.")
        body = component_box(item[outer_key])
        lines.extend(
            [
                "  ; " + name + " namespace=accelerator id=" + str(key[1]),
                "  e(" + format(voltage, ".17g") + ") { " + _box(body),
            ]
        )
        for hole in holes:
            cut = component_box(item[hole])
            if hole == "aperture_box_mm":
                # Existing OA emitter extends cuts through both frame ends; never enlarge x/y.
                if collision_only:
                    def interior_index(axis, lo, hi):
                        i = round(((lo + hi) / 2 - bounds[axis]) / pitch[axis])
                        return i if lo < bounds[axis] + i * pitch[axis] < hi else None

                    x_metal = interior_index(0, cut[3], body[3])
                    x_void = interior_index(0, max(bounds[0], cut[0]), cut[3])
                    y = interior_index(1, cut[1], cut[4])
                    first_z = math.ceil((body[2] - bounds[2]) / pitch[2])
                    last_z = math.floor((body[5] - bounds[2]) / pitch[2])
                    if None in (x_metal, x_void, y) or last_z <= first_z:
                        raise ValueError(f"Collision grid cannot witness both metal rows and aperture of {name}.")
                    z = (first_z + last_z - 1) // 2
                    for label, x, z, eid in (("metal-low", x_metal, z, voltage),
                                              ("metal-high", x_metal, z + 1, voltage),
                                              ("aperture", x_void, z, 0)):
                        physical_samples.append(dict(label=name + "-" + label, gu=[x, y, z],
                            electrode_id=eid, potential_v=eid, metal=eid != 0))
                padding = body[5] - body[2]
                cut[2] -= padding
                cut[5] += padding
                operator = "notin_inside"
            else:
                # Existing grounded enclosure emitter uses notin, not an added closed exit cap.
                operator = "notin"
                if hole == "exit_opening_box_mm":
                    padding = cut[5] - cut[2]
                    cut[2] -= padding
                    cut[5] += padding
            lines.append("    " + operator + " { " + _box(cut) + " }")
        lines.append("  }")
        records.append({"name": name, "component_electrode_id": key[1],
                        ("native_electrode_id" if collision_only else "voltage_v"): voltage, "box_mm": body})

    emit("oa_enclosure", oa["grounded_enclosure"], "outer_box_mm", ("cavity_box_mm", "exit_opening_box_mm"))
    emit("oa_repeller", oa["repeller"], "solid_box_mm")
    for i, item in enumerate(oa["grid_supports"], 1):
        if item["transmission"] != "ideal_transparent":
            raise ValueError("C0 requires frozen ideal-transparent sheet semantics.")
        emit("oa_grid_frame_" + str(i), item, "frame_outer_box_mm", ("aperture_box_mm",))
        if collision_only:
            continue
        sheet = item["ideal_sheet_mm"]
        z = float(sheet["z_mm"]) + offset[2]
        body = [
            float(sheet["x_min_mm"]) + offset[0],
            float(sheet["y_min_mm"]) + offset[1],
            z,
            float(sheet["x_max_mm"]) + offset[0],
            float(sheet["y_max_mm"]) + offset[1],
            z,
        ]
        voltage = components[("accelerator", item["component_electrode_id"])]
        lines.extend(
            [
                "  ; Frozen ideal transparent grid_sheet: electrostatic sheet, collision is separate.",
                "  e(" + format(voltage, ".17g") + ") { " + _box(body) + " }",
            ]
        )
        records.append(
            {
                "name": "oa_grid_sheet_" + str(i),
                "component_electrode_id": item["component_electrode_id"],
                "voltage_v": voltage,
                "box_mm": body,
                "transmission": item["transmission"],
            }
        )
    for i, item in enumerate(oa["rings"], 1):
        emit("oa_ring_" + str(i), item, "outer_box_mm", ("aperture_box_mm",))
    detector = assembly["detector"]
    if detector != geometry["detector"]:
        raise ValueError("Frozen detector assembly and geometry differ.")
    detector_key = ("detector", detector["id"])
    voltage = collision_ids[detector_key] if collision_only else components[detector_key]
    lines.extend(
        [
            "  ; namespace=detector id=" + str(detector["id"]),
            "  e(" + format(voltage, ".17g") + ") { " + _box(detector["box"]) + " }",
        ]
    )
    # Five zero-thickness faces on PA exterior. There is deliberately no x=0 Dirichlet face.
    faces = []
    face_sides = ((0, 1), (1, 0), (1, 1), (2, 0), (2, 1))
    for axis, side in face_sides if boundary_mode == "grounded_enclosure" and not collision_only else ():
        face = list(bounds)
        value = bounds[axis + 3 * side]
        face[axis] = face[axis + 3] = value
        faces.append({"axis": "xyz"[axis], "side": "max" if side else "min", "box_mm": face, "voltage_v": 0})
        lines.append("  e(0) { " + _box(face) + " }")
    lines.extend(["}", ""])
    nodes = math.prod(dimensions)
    report = {
        "status": "PASS",
        "boundary_mode": "no_electrical_boundary" if collision_only else boundary_mode,
        "dimensions": dimensions,
        "nodes": nodes,
        "pa_double_payload_bytes": nodes * 8,
        "fractional_surface_bytes": "unknown until native build",
        "analyzer_emission_counts": {str(v): ids.count(v) for v in sorted(set(ids))},
        "analyzer_electrode_voltages_v": voltages,
        "component_voltages_v": authority["component_voltages_v"],
        "oa_project_offset_mm": offset,
        "oa_bodies": records,
        "detector": detector,
        "outer_ground_faces": faces,
        "x0_dirichlet_wall": False,
        "surface": "fractional",
        "mirror": "x",
        "ordinary_static_pa": not collision_only,
        "geom_compare_scope": "frozen physical expression only; no mesh/field/trajectory qualification",
    }
    if collision_only:
        report["box_mm"] = bounds
        report["pitch_mm"] = pitch
        report["physical_samples"] = physical_samples
        report["collision_native_ids"] = [
            dict(native_electrode_id=i, component_namespace="analyzer", electrode_group_id=group)
            for group, i in analyzer_collision_ids.items() if i in ids
        ] + [
            dict(native_electrode_id=native_id, component_namespace=namespace, component_electrode_id=electrode)
            for (namespace, electrode), native_id in collision_ids.items()
        ]
    return "\n".join(lines), report


def _require_release(contract: dict[str, object]) -> None:
    if contract.get("simion_geometry_release_status") != "cad_topology_and_top_level_pose_qualified":
        raise ModelContractError("native system geometry requires the qualified CAD topology/pose release")


def _span(contract: dict[str, object], key: str) -> tuple[float, float, float]:
    simion = contract["simion"]
    values = simion[key]
    if not isinstance(values, list) or len(values) != 3:
        raise ModelContractError(f"simion.{key} must contain three spans")
    span = tuple(float(value) for value in values)
    if min(span) <= 0:
        raise ModelContractError(f"simion.{key} must be positive")
    return span


def _analyzer_origin(contract: dict[str, object], span: tuple[float, float, float]) -> tuple[float, float, float]:
    """Return the CAD-envelope-derived analyzer PA origin in project mm."""
    values = contract["simion"].get("analyzer_pa_origin_mm")
    if not isinstance(values, list) or len(values) != 3:
        raise ModelContractError("simion.analyzer_pa_origin_mm must contain three coordinates")
    origin = tuple(float(value) for value in values)
    expected = (-span[0] / 2.0, -162.0, -span[2] / 2.0)
    if origin != expected:
        raise ModelContractError("analyzer PA origin must retain the v2 CAD-envelope y=[-162,478] mm review extent")
    return origin


def build_analyzer_gem(contract: dict, *, accelerator_geometry_authority) -> str:
    """Build the non-accelerator PA with contract-owned component mesh defaults."""
    _require_release(contract)
    mesh = contract["simion"]["component_mesh_mm_per_gu"]["analyzer"]
    resolved = resolve_geometry(contract, accelerator_geometry_authority=accelerator_geometry_authority)
    span_x, span_y, span_z = _span(contract, "analyzer_pa_span_mm")
    origin_x, origin_y, origin_z = _analyzer_origin(contract, (span_x, span_y, span_z))
    lines = [
        "; MR-TOF analyser PA only: mirrors, physical Stripes, central ground, prisms and shields.",
        "; Project frame: x transverse, y drift, z fast reflection; origin is the central injection reference.",
        "; Accelerator intentionally absent: its grounded enclosure permits a separate local PA refine.",
        f"# local contract_mmgu_x, contract_mmgu_y, contract_mmgu_z = {_number(mesh[0])}, {_number(mesh[1])}, {_number(mesh[2])}",
        "# local mmgu_x = _G.var and _G.var.mmgu_x or contract_mmgu_x",
        "# local mmgu_y = _G.var and _G.var.mmgu_y or contract_mmgu_y",
        "# local mmgu_z = _G.var and _G.var.mmgu_z or contract_mmgu_z",
        "# assert(mmgu_x == contract_mmgu_x and mmgu_y == contract_mmgu_y and mmgu_z == contract_mmgu_z, 'runtime mesh must equal frozen Candidate contract')",
        f"# local x_span, y_span, z_span = {_number(span_x)}, {_number(span_y)}, {_number(span_z)}",
        "# local nx = math.floor(x_span/mmgu_x + 0.5) + 1",
        "# local ny = math.floor(y_span/mmgu_y + 0.5) + 1",
        "# local nz = math.floor(z_span/mmgu_z + 0.5) + 1",
        "pa_define($(nx),$(ny),$(nz),planar,none,electrostatic,, $(mmgu_x),$(mmgu_y),$(mmgu_z),surface=none)",
        f"locate({_number(-origin_x)},{_number(-origin_y)},{_number(-origin_z)}) {{",
    ]
    lines.extend(_analyzer_geometry_lines(resolved))
    lines.extend(("}", ""))
    return "\n".join(lines)




def _detector_origin(
    resolved_geometry: dict[str, object], span: tuple[float, float, float],
) -> tuple[float, float, float]:
    """Return the independent detector PA origin from its already resolved box."""
    box = resolved_geometry["detector"]["box"]
    center = tuple((float(box[index]) + float(box[index + 3])) / 2.0 for index in range(3))
    return tuple(center[index] - span[index] / 2.0 for index in range(3))


def build_detector_gem(contract: dict, *, accelerator_geometry_authority) -> str:
    """Build a detector-only PA so it cannot be confused with a prism shield."""
    _require_release(contract)
    resolved = resolve_geometry(contract, accelerator_geometry_authority=accelerator_geometry_authority)
    detector = resolved["detector"]
    if detector.get("separate_pa") is not True:
        raise ModelContractError("detector must be emitted as a separate PA")
    span_x, span_y, span_z = _span(contract, "detector_pa_span_mm")
    origin_x, origin_y, origin_z = _detector_origin(resolved, (span_x, span_y, span_z))
    box = detector["box"]
    local_box = [
        float(box[0]) - origin_x, float(box[1]) - origin_y, float(box[2]) - origin_z,
        float(box[3]) - origin_x, float(box[4]) - origin_y, float(box[5]) - origin_z,
    ]
    lines = [
        "; MR-TOF detector PA only; independent from analyser/prism PA geometry.",
        "; Project frame: x transverse, y drift, z fast reflection.",
        "# local mmgu_x = _G.var and _G.var.mmgu_x or 1.0",
        "# local mmgu_y = _G.var and _G.var.mmgu_y or 1.0",
        "# local mmgu_z = _G.var and _G.var.mmgu_z or 1.0",
        f"# local x_span, y_span, z_span = {_number(span_x)}, {_number(span_y)}, {_number(span_z)}",
        "# local nx = math.floor(x_span/mmgu_x + 0.5) + 1",
        "# local ny = math.floor(y_span/mmgu_y + 0.5) + 1",
        "# local nz = math.floor(z_span/mmgu_z + 0.5) + 1",
        "pa_define($(nx),$(ny),$(nz),planar,none,electrostatic,, $(mmgu_x),$(mmgu_y),$(mmgu_z),surface=none)",
        "locate(0,0,0) {",
        "  ; Detector is grounded only for this geometry-review PA; no analyser/prism solid is present.",
        f"  e({detector['id']}) {{ {_box(local_box)} }}",
        "}",
        "",
    ]
    return "\n".join(lines)



def resolve_static_iob_origins(
    contract: dict[str, object], *, resolved_geometry: dict[str, object],
) -> dict[str, tuple[float, float, float]]:
    """Resolve MR PA origins from the parsed reviewed contract and physical geometry."""
    _require_release(contract)
    analyzer_span = _span(contract, "analyzer_pa_span_mm")
    return {
        "analyzer": _analyzer_origin(contract, analyzer_span),
        "detector": _detector_origin(resolved_geometry, _span(contract, "detector_pa_span_mm")),
    }
