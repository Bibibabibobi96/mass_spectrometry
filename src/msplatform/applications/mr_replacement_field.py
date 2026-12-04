"""Admit sealed complete IP鈥揗R assembly inputs and compile its field request."""
from __future__ import annotations

import copy
import json
import math
from pathlib import Path
from typing import Any

from msplatform.applications.static_field_binding import load_binding, native_response_operator
from msplatform.adapters.simion.static_field_codec import collision_workbench_layout
from msplatform.components.multi_reflection_tof.voltage_authority import resolve_voltage_authority, PS_GROUPS

from msplatform.execution.retention import verify_record
from msplatform.assembly.geometry_primitives import _finite
from msplatform.components.ion_processor.assembly_geometry import transformed_shape_bounds
from msplatform.adapters.simion.ip_geometry import render_assembled_ip_gem
from msplatform.adapters.simion.mr_geometry import ordinary_pa_file_bytes, assembly_grid_plan, _analyzer_geometry_lines


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def compile_materializable_fields(request: dict) -> dict:
    """Project a sealed IP assembly into the existing native-provider build plan."""
    from msplatform.adapters.simion.refine_numerics import resolve_native_refine_numerics, native_refine_options
    from msplatform.io.manifest_records import record_path
    from msplatform.execution.retention import file_record
    from msplatform.assembly.models.mr_static_field import _native_active_box

    allowed = {
        "schema_version", "role", "run_id", "replacement_assembly_path",
        "replacement_assembly_manifest", "numerical_contract_path",
        "ion_processor_local_grid", "surface_allowance_bytes_per_level",
    }
    if (set(request) != allowed or request["schema_version"] != 1
            or request["role"] != "mrtof_native_static_field_provider_request"):
        raise ValueError("replacement field request requires its explicit closed contract")
    run_id = request["run_id"]
    if not isinstance(run_id, str) or not run_id or run_id in (".", "..") or any(c in run_id for c in "/\\"):
        raise ValueError("new replacement field run_id required")
    manifest_path = Path(request["replacement_assembly_manifest"]).resolve()
    owner = manifest_path.parent
    manifest = _read(manifest_path)
    identity = (manifest.get("project"), manifest.get("mode"))
    if manifest.get("status") != "success" or not (
        identity[0] == "multi_reflection_tof"
        or identity == ("instrument_assembly", "accelerator_interface_preparation")
    ):
        raise ValueError("replacement assembly must belong to a successful sealed MR or instrument assembly preparation")
    inputs = {
        "replacement_manifest": str(manifest_path),
        "replacement_emitter": str(Path(__file__).resolve()),
        "replacement_bounds_implementation": str(Path(transformed_shape_bounds.__code__.co_filename).resolve()),
        "replacement_grid_implementation": str(Path(assembly_grid_plan.__code__.co_filename).resolve()),
        "numerical_contract": str(Path(request["numerical_contract_path"]).resolve()),
    }
    sealed_records = [*manifest.get("inputs", {}).values(), *manifest["outputs"]]
    preparation_path = owner / "results/accelerator_interface_preparation.json"
    preparation_records = [r for r in sealed_records if record_path(r, base_dir=owner) == preparation_path]
    if len(preparation_records) != 1:
        raise ValueError("sealed accelerator preparation receipt required")
    verify_record("sealed accelerator preparation", preparation_records[0], base_dir=owner)
    sealed_records.extend(_read(preparation_path)["inputs"].values())

    def bound(path: Path, key: str) -> dict:
        path = path.resolve()
        candidates = [r for r in sealed_records if record_path(r, base_dir=owner) == path]
        if len(candidates) == 0:
            raise ValueError("replacement manifest does not bind " + str(path))
        for record in candidates:
            verify_record("sealed replacement " + key, record, base_dir=owner)
        inputs[key] = str(path)
        return _read(path)

    receipt_path = Path(request["replacement_assembly_path"]).resolve()
    receipt = bound(receipt_path, "replacement_assembly")
    geometry = bound(Path(receipt["assembly_geometry_path"]), "replacement_geometry")
    authored_plan = bound(Path(receipt["field_plan_path"]), "replacement_field_plan")
    if not receipt.get("old_oa_removed") or receipt.get("old_oa_field_reuse_allowed") is not False:
        raise ValueError("replacement must exclude the old OA and its fields")
    matching_path = Path(receipt["input_identities"][-1]["path"])
    matching = bound(matching_path, "replacement_matching_request")
    references = matching["field_assembly_reference"]
    values = references["analyzer_electrode_voltages_v"]
    voltage = references["provider_voltage_projection"]
    if len(values) != 20 or len(voltage["values_v15"]) != 15:
        raise ValueError("complete MR20 and IP15 frozen voltage projections required")
    values = [_finite(v) for v in values]
    provider_values = [_finite(v) for v in voltage["values_v15"]]
    for index, identity in enumerate(receipt["input_identities"]):
        verify_record("assembly input identity", identity)
        inputs["replacement_source_" + str(index)] = identity["path"]
    authority = copy.deepcopy(bound(Path(references["voltage_authority"]["path"]), "replacement_original_authority"))
    authority.pop("frozen_gem_equal", None)
    authority["analyzer_electrode_voltages_v"] = values
    detector_voltage = next(
        v["voltage_v"] for v in authority["component_voltages_v"] if v["component_namespace"] == "detector"
    )
    authority["component_voltages_v"] = [
        {"component_namespace": "ion_processor", "component_electrode_id": i + 1, "voltage_v": v}
        for i, v in enumerate(provider_values)
    ] + [{"component_namespace": "detector", "component_electrode_id": 25, "voltage_v": detector_voltage}]
    authority["assembly"] = {
        "accelerator_provider": "ion_processor",
        "assembly_scope": "full_c0_ion_processor_replacement",
        "detector": geometry["detector"],
        "ion_processor_registration": receipt["assembly_coordinate_transform"],
        "ion_processor_electrodes": geometry["ion_processor_electrodes"],
        "post_extraction_state": "pulse_held_rf_zero",
        "replacement_assembly": file_record(receipt_path),
        "replacement_assembly_manifest": file_record(manifest_path),
        "native_operating_point": voltage["evaluated_native_operating_point"],
    }
    numerical = _read(Path(request["numerical_contract_path"]))
    numerics = resolve_native_refine_numerics(numerical)
    allowance = request["surface_allowance_bytes_per_level"]
    if type(allowance) is not int or allowance <= 0:
        raise ValueError("explicit positive fractional surface forecast required")
    local_grid = request["ion_processor_local_grid"]
    if set(local_grid) != {"box_mm", "pitch_mm", "active_box_mm"}:
        raise ValueError("explicit IP local grid and active box required")
    fine = assembly_grid_plan(local_grid["box_mm"], local_grid["pitch_mm"], "x_mirror_five_faces", numerics["convergence_v"])
    if fine["box_mm"][0] != 0:
        raise ValueError("IP fine domain requires the exact x symmetry plane")
    _native_active_box(local_grid["active_box_mm"], {
        "origin_mm": fine["box_mm"][:3], "pitch_mm": fine["pitch_mm"],
        "dimensions": fine["dimensions"], "symmetry": "x",
    })
    for electrode in geometry["ion_processor_electrodes"]:
        for solid in electrode["solids"]:
            box = transformed_shape_bounds(solid)
            for axis in range(3):
                low, high = (0, max(abs(box[0]), abs(box[3]))) if axis == 0 else (box[axis], box[axis + 3])
                if low < fine["box_mm"][axis] or high > fine["box_mm"][axis + 3]:
                    raise ValueError("IP fine domain misses a native conductor")
                thickness = box[axis + 3] - box[axis]
                if thickness > 1e-10 and thickness < 2 * fine["pitch_mm"][axis] - 1e-10:
                    raise ValueError("IP fine grid under-resolves a native conductor thickness")
    parent_original = bound(Path(references["numerical_plan"]["path"]), "replacement_parent_reference_plan")
    originals = {"parent": parent_original}
    for index, window in enumerate(references["refinement_windows"]):
        identity = window.get("full_solve_numerical_plan", window["numerical_plan"])
        originals[window["name"]] = bound(Path(identity["path"]), "replacement_window_reference_" + str(index))
    levels = {}
    authored = authored_plan["fields"]
    fields = [
        (f["name"], bound(Path(f["numerical_plan_path"]), "replacement_grid_" + str(i)), f.get("active_box_mm"))
        for i, f in enumerate(authored)
    ]
    fields.append(("ion_processor_local", fine, local_grid["active_box_mm"]))
    for name, grid, active in fields:
        original = originals.get(name, parent_original)
        if original["resource_limits"]["automatic_retry_count"] != 0:
            raise ValueError("replacement field builds require no automatic retry")
        grid = copy.deepcopy(grid)
        if name == "ion_processor_local":
            grid["parent_label"] = "parent"
        size = ordinary_pa_file_bytes(grid["dimensions"], grid["pitch_mm"])
        commitment = math.ceil(size * 1.05) + allowance + 16 * 1024**2
        level = dict(
            grid, **numerics, numerical_contract_path=inputs["numerical_contract"],
            resource_budget=copy.deepcopy(original["resource_budget"]),
            resource_limits=copy.deepcopy(original["resource_limits"]),
            committed_new_bytes=commitment, final_retained_estimate_bytes=commitment,
            capacity_basis={
                "pa_node_bytes": size, "fractional_surface_allowance_bytes": allowance,
                "allowance": "5% PA + explicit surface forecast + 16MiB evidence; no old PA copies",
            },
            gem=render_assembled_ip_gem(
                geometry, geometry["ion_processor_electrodes"], provider_values, values, detector_voltage, grid,
                analyzer_geometry_lines=_analyzer_geometry_lines(geometry)),
            geometry_report={
                "status": "prepared", "accelerator_provider": "ion_processor",
                "full_c0_new_assembly": True,
            },
        )
        if name != "parent":
            level.update(name=name, active_box_mm=active)
        levels[name] = level
    for name, level in levels.items():
        if name == "parent":
            continue
        parent = levels[level["parent_label"]]
        if any(level["box_mm"][a] < parent["box_mm"][a]
               or level["box_mm"][a + 3] > parent["box_mm"][a + 3] for a in range(3)):
            raise ValueError("new local solve outside its new parent")

    def occupancy(grid: dict) -> dict:
        size = ordinary_pa_file_bytes(grid["dimensions"], grid["pitch_mm"])
        return dict(
            origin_mm=grid["box_mm"][:3], pitch_mm=grid["pitch_mm"], dimensions=grid["dimensions"],
            symmetry="x", pa_bytes=size, committed_new_bytes=size + allowance + 16 * 1024**2,
            surface_allowance_bytes=allowance,
            gem=render_assembled_ip_gem(
                geometry, geometry["ion_processor_electrodes"], provider_values, values, detector_voltage,
                grid, analyzer_geometry_lines=_analyzer_geometry_lines(geometry), occupancy=True),
            refine_performed=False, fast_adjust_performed=False,
            occupancy_geometry="same frozen resolved_geometry.json; all native provider solids and holes retained",
        )

    collision = occupancy(levels["parent"])
    ip_collision = occupancy(fine)
    detector = copy.deepcopy(receipt["runtime_geometry"]["detector"])
    if Path(detector["gem_path"]).suffix == ".json":
        bound(Path(detector["gem_path"]), "replacement_detector_gem")
    detector_source = Path(detector["gem_path"])
    records = [r for r in manifest["outputs"] if record_path(r, base_dir=owner) == detector_source.resolve()]
    if not records:
        raise ValueError("sealed detector GEM missing")
    verify_record("sealed detector GEM", records[0], base_dir=owner)
    inputs["replacement_detector_gem"] = str(detector_source)
    detector.update(gem=detector_source.read_text(encoding="utf-8"),
                    pa_bytes=ordinary_pa_file_bytes(detector["dimensions"], detector["pitch_mm"]))
    detector["committed_new_bytes"] = detector["pa_bytes"] + allowance + 16 * 1024**2
    order = [*authored_plan["execution_order"], "ion_processor_local"]
    window_labels = ["ion_processor_local"] + [f["name"] for f in authored if f["name"] != "parent"]
    retained = sum(level["final_retained_estimate_bytes"] for level in levels.values()) + sum(
        item["committed_new_bytes"] for item in (collision, ip_collision, detector))
    return {
        "schema_version": 1, "role": "mrtof_native_static_field_provider_plan", "operation": "refine",
        "run_id": run_id, "project": "multi_reflection_tof",
        "accelerator_provider": "ion_processor",
        "assembly_scope": "full_c0_ion_processor_replacement",
        "replacement_assembly": file_record(receipt_path), "inputs": inputs, "protected_paths": [str(owner)],
        "candidate_authority": authority, "resolved_geometry": geometry, "levels": levels,
        "window_labels": window_labels, "execution_order": order, "collision_instances": [],
        "collision_build": collision, "ip_collision_build": ip_collision, "detector_build": detector,
        "committed_new_bytes": retained, "final_retained_estimate_bytes": retained, **numerics,
        "refine_options": native_refine_options(numerics), "automatic_retry_count": 0,
        "fly_authorized": False, "qualification_passed": False,
        "grid_generation": {"spacing_quantum_mm": 0.01},
        "official_sources": [*authored_plan["official_reference"], {
            "url": "https://simion.com/info/lua_simion.pas.html", "title": "SIMION pa:refine API (full installed Supplemental Documentation)",
            "local_document": "docs/simion.chm::/lua_simion.pas.html (pa:refine)", "consulted": "2026-10-19",
            "installed_version": "SIMION 2020 / 8.2.0.11",
            "method": "contract-owned convergence and optional Boolean skipped_point; omission retains installed defaults",
        }],
        "field_priority": window_labels,
    }


def validate_candidate_binding(binding: dict[str, Any], baseline: dict[str, Any]) -> dict[str, Any]:
    """Keep the actual IP operator fixed while allowing only four P/S coordinates."""
    collision_workbench_layout(binding)
    if baseline.get("collision_overlay") and not binding.get("collision_overlay"):
        raise ValueError("Candidate cannot silently remove the prepared collision overlay")
    if binding.get("collision_overlay"):
        # The public loader verifies the complete overlay and its original four
        # instances. Compare only its source field operator, not collision pitch.
        source = load_binding(Path(binding["source_descriptor_path"]))
        baseline_source = (load_binding(Path(baseline["source_descriptor_path"]))
                           if baseline.get("collision_overlay") else baseline)
        return validate_candidate_binding(source, baseline_source)
    roles = ["global_fallback", "native_corridor", "ion_processor_collision", "detector"]
    if (binding.get("accelerator_provider") != "ion_processor"
            or [r["role"] for r in binding["instances"]] != roles
            or binding["geometry"] != baseline["geometry"]
            or binding["authority"].get("assembly") != baseline["authority"].get("assembly")):
        raise ValueError("Candidate field must retain the prepared IP replacement geometry and four roles")
    values = binding["authority"]["analyzer_electrode_voltages_v"]
    candidate = {key: values[ids[0]-1] for key, ids in PS_GROUPS.items()}
    if binding["authority"] != resolve_voltage_authority(baseline["authority"], candidate):
        raise ValueError("Candidate field changed fixed non-P/S or IP15 voltage authority")
    if native_response_operator(binding, baseline["authority"]) != native_response_operator(baseline, baseline["authority"]):
        raise ValueError("Candidate field changed the prepared actual numerical IP operator")
    if (binding["instances"][0]["pa_path"] != binding["sources"]["scalar_pa"]
            or binding["instances"][0]["origin_mm"] != binding["grid"]["origin_mm"]):
        raise ValueError("Candidate global collision instance must reuse its new scalar parent")
    return candidate
