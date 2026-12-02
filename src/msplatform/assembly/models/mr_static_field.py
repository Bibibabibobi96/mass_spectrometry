"""MR joint stationary-voltage admission and transparent-sheet grid projection.

These calculations consume admitted physical authorities; they do not decode
records, open PA payloads, launch solvers or authorize field qualification.
"""
from __future__ import annotations

import copy
import math
from typing import Any, Callable, Mapping

from msplatform.contracts.machine_contracts import CandidateContractError


def validate_scalar_grid_pitch_mm(grid: dict[str, Any]) -> list[float]:
    """Require current scalar-grid spacing [dx, dy, dz] in mm; no scalar fallback."""
    pitch = grid.get("pitch_mm")
    if not isinstance(pitch, list) or len(pitch) != 3 or any(
            isinstance(v, bool) or not isinstance(v, (int, float))
            or not math.isfinite(v) or v <= 0 for v in pitch):
        raise ValueError("pitch_mm must be [dx, dy, dz] with finite positive numeric spacing")
    return [float(v) for v in pitch]


def ideal_sheet_projection(assembly: dict[str, Any], grid: dict[str, Any]) -> list[dict[str, Any]]:
    """Project frozen transparent OA sheets to scalar nodes, without snapping z.

    These are interpolation markers only, not collision solids or PA voltages.
    Lua applies each range only at valid-mask nodes and keeps the raw potential.
    """
    oa = assembly["accelerator_resolved_electrodes"]
    translation = [float(a) + float(b) for a, b in zip(
        oa["local_to_pa_translation_mm"], assembly["accelerator_iob_origin_mm"])]
    origin = [float(v) for v in grid["origin_mm"]]
    pitch = validate_scalar_grid_pitch_mm(grid)
    dimensions = grid["dimensions"]
    projected = []
    for support in oa["grid_supports"]:
        sheet = support["ideal_sheet_mm"]
        z = float(sheet["z_mm"]) + translation[2]
        box = [float(sheet[f"{axis}_{edge}_mm"]) + translation[a]
               for a, axis in enumerate(("x", "y")) for edge in ("min", "max")]
        if not all(math.isfinite(v) for v in box) or box[0] > box[1] or box[2] > box[3]:
            raise ValueError("invalid frozen OA ideal sheet aperture")
        if not math.isfinite(z):
            raise ValueError("invalid frozen OA ideal sheet z")
        if z < origin[2] or z > origin[2] + (int(dimensions[2])-1)*pitch[2] or any(
                box[2*a+1] < origin[a] or box[2*a] > origin[a] + (int(dimensions[a])-1)*pitch[a]
                for a in range(2)):
            continue
        qz = (z - origin[2]) / pitch[2]
        if not qz.is_integer():
            raise ValueError("OA ideal sheet z must align with the scalar grid; snapping is forbidden")
        low = [max(0, math.ceil((box[2*a] - origin[a]) / pitch[a])) for a in range(2)]
        high = [min(int(dimensions[a])-1, math.floor((box[2*a+1] - origin[a]) / pitch[a]))
                for a in range(2)]
        k = int(qz)
        if k < 0 or k >= int(dimensions[2]) or any(lo > hi for lo, hi in zip(low, high)):
            continue
        projected.append({"component_electrode_id": int(support["component_electrode_id"]),
                          "global_box_mm": [*box, z], "i_min": low[0], "i_max": high[0],
                          "j_min": low[1], "j_max": high[1], "k": k})
    return projected


def validate_voltages(binding: dict[str, Any], analyzer: list[float], accelerator: list[float],
                      *, pulse_requested: bool) -> None:
    if pulse_requested:
        raise ValueError("static COMSOL binding cannot consume an OA pulse")
    expected = binding["authority"]["analyzer_electrode_voltages_v"]
    if len(analyzer) != 20 or len(expected) != 20 or any(
            not math.isclose(float(a), float(b), rel_tol=0, abs_tol=1e-9) for a, b in zip(analyzer, expected)):
        raise ValueError("analyzer voltages differ from frozen COMSOL authority")
    if binding.get("accelerator_provider") == "ion_processor":
        rows = binding["authority"]["component_voltages_v"]
        expected_ip = [row["voltage_v"] for row in rows if row["component_namespace"] == "ion_processor"]
        if (len(accelerator) != 15 or len(expected_ip) != 15
                or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v)
                       for v in accelerator)
                or any(not math.isclose(a, b, rel_tol=0, abs_tol=1e-9) for a, b in zip(accelerator, expected_ip))):
            raise ValueError("IP voltages differ from frozen provider authority")
        return
    oa = binding["authority"]["assembly"]["accelerator_resolved_electrodes"]
    electrodes = [oa["grounded_enclosure"], oa["repeller"], *oa["grid_supports"], *oa["rings"]]
    ids = {int(e["component_electrode_id"]): int(e["local_pa_electrode_id"]) for e in electrodes}
    expected_oa = [None] * len(accelerator)
    for e in binding["authority"]["component_voltages_v"]:
        if e["component_namespace"] == "accelerator":
            expected_oa[ids[int(e["component_electrode_id"])] - 1] = float(e["voltage_v"])
        elif e["component_namespace"] == "detector" and float(e["voltage_v"]) != 0:
            raise ValueError("static consumer requires the grounded detector")
    if any(v is None for v in expected_oa) or any(
            not math.isclose(float(a), float(b), rel_tol=0, abs_tol=1e-9) for a, b in zip(accelerator, expected_oa)):
        raise ValueError("OA voltages differ from frozen COMSOL authority")



def native_binding_problem(binding: Mapping[str, Any], materialization: Mapping[str, Any], *,
                           layout_resolver: Callable[[], list[Mapping[str, Any]]] | None = None) -> dict[str, Any]:
    """Keep native discretization fixed while allowing the existing four P/S axes."""
    from msplatform.components.multi_reflection_tof.candidate_voltage import PS_GROUPS

    if binding.get("mode") != "native_static_pa":
        raise CandidateContractError("native trial must consume its actual native static binding")
    expected = binding["authority"]["analyzer_electrode_voltages_v"]
    ps_ids = {electrode for ids in PS_GROUPS.values() for electrode in ids}
    recorded = materialization["analyzer_electrode_voltages_v"]
    # Same 1e-9 V compatibility as mr_static_field.validate_voltages,
    # confined to the four adjustable P/S axes; other electrodes stay exact.
    if len(recorded) != len(expected) or any(
            (not math.isclose(float(a), float(b), rel_tol=0, abs_tol=1e-9)
             if i in ps_ids else a != b)
            for i, (a, b) in enumerate(zip(recorded, expected), 1)):
        raise CandidateContractError("native static field full voltages differ from materialization")
    requested = [*materialization["stripe_biases_v"], *materialization["prism_voltages_v"]]
    for value, ids in zip(requested, PS_GROUPS.values(), strict=True):
        if any(not math.isclose(float(expected[i - 1]), float(value), rel_tol=0, abs_tol=1e-9) for i in ids):
            raise CandidateContractError("native static field P/S voltages differ from materialization")
    authority = copy.deepcopy(binding["authority"])
    for ids in PS_GROUPS.values():
        for electrode in ids:
            authority["analyzer_electrode_voltages_v"][electrode - 1] = None
    # A changed-voltage parent PA has different bytes but the same collision
    # geometry. Its grid/geometry are already bound above; the other independent
    # collision instances must remain exactly the same sealed assets.
    collisions = [dict(role=i["role"], origin_mm=i["origin_mm"],
                       record={key: i["record"][key] for key in ("bytes", "sha256")} if n else None)
                  for n, i in enumerate(binding["instances"])]
    layout = [binding, *binding.get("refinement_windows", [])]
    if layout_resolver is not None:
        # Preserve the consumer source check before reading grid/numerics fields.
        layout = layout_resolver()
    return dict(mode="native_static_pa", fixed_authority=authority,
                grid=layout[0]["grid"],
                refinement_windows=[dict(name=original["name"], grid=original["grid"], active_box_mm=original["active_box_mm"],
                                         solver_numerics=w["native_solver_numerics"])
                                    for w, original in zip(binding.get("refinement_windows", []), layout[1:], strict=True)],
                solver_numerics=binding["native_solver_numerics"], collision_instances=collisions)


def scalar_binding_problem_from_admitted_sources(
    binding: Mapping[str, Any], materialization: Mapping[str, Any],
    plan: Mapping[str, Any], solver: Mapping[str, Any],
) -> dict[str, Any]:
    """Project the exact stationary family after source/solver admission.

    This checks the existing complete voltage, mesh and grid identities; no
    records, native fields or source files are read here.
    """
    from msplatform.components.multi_reflection_tof.candidate_voltage import PS_GROUPS

    if plan["candidate_authority"] != binding["authority"]:
        raise CandidateContractError("compiled field voltages differ from bound actual authority")
    if solver["active_mesh_tag"] != plan["active_mesh_tag"]:
        raise CandidateContractError("actual solver mesh differs from the sealed source mesh")
    if any(binding["grid"][key] != plan["export_grid"][key] for key in ("origin_mm", "pitch_mm", "dimensions")):
        raise CandidateContractError("candidate field grid differs from its source family")
    expected = binding["authority"]["analyzer_electrode_voltages_v"]
    requested = [*materialization["stripe_biases_v"], *materialization["prism_voltages_v"]]
    for value, ids in zip(requested, PS_GROUPS.values()):
        if any(not math.isclose(float(expected[i - 1]), float(value), rel_tol=0, abs_tol=1e-9) for i in ids):
            raise CandidateContractError("static candidate field voltages differ from materialization")
    if [float(v) for v in materialization["analyzer_electrode_voltages_v"]] != [float(v) for v in expected]:
        raise CandidateContractError("static full field voltage authority differs from materialization")
    authority = copy.deepcopy(binding["authority"])
    for ids in PS_GROUPS.values():
        for electrode in ids:
            authority["analyzer_electrode_voltages_v"][electrode - 1] = None
    return dict(mode="comsol_static_scalar_v", fixed_authority=authority,
                geometry_sha256=binding["records"]["geometry_authority"]["sha256"],
                source_mesh_record=plan["source_mph_record"], source_dataset=plan["source_dataset"],
                export_grid={k: v for k, v in plan["export_grid"].items() if k != "block_points"},
                solver_numerics=solver, assembly_manifest=binding["assembly_manifest"],
                collision_manifest=binding["collision_manifest"])
