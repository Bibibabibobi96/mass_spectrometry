"""Prepare the solver-neutral contract for an OA-only static field comparison.

The existing SIMION geometry compiler renders the OA-only GEM from the same
frozen parent and provider. This stage solves no fields and creates no PA. Both
solvers consume the frozen common box, ON voltages and vacuum sample points.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from msplatform.assembly.resolve_assembly import compile_assembly_layout, derive_assembly_scope
from msplatform.assembly.models.oa_tof import paired_static_field as _science
from msplatform.backends.simion.accelerator_projection import project_side_opening
from msplatform.backends.simion.paired_accelerator_geometry import compile_paired_accelerator
from msplatform.components.single_reflection_oa_tof.electrode_topology import resolve_frontend_field_domain
from msplatform.backends.simion.tof_assembly_interface import resolve_provider_assembly_interface
from msplatform.components.single_reflection_oa_tof.accelerator_electrical import (
    resolve_accelerator_electrical_design,
)
from msplatform.components.single_reflection_oa_tof.accelerator_geometry import resolve_accelerator_geometry
from msplatform.io.manifest_records import file_record, record_path, verify_record

_ROLE = "oatof_paired_accelerator_static_field_request"
_REQUIRED_RECORDS = {"parent_manifest", "frontend_geometry", "oatof_resolved"}


def _read(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"JSON object required: {path}")
    return value


def _record(value: object, label: str, base_dir: Path, *, snapshot: Path | None = None) -> tuple[Path, dict[str, Any]]:
    if not isinstance(value, dict) or set(value) != {"path", "bytes", "sha256"}:
        raise ValueError(f"{label} requires path, bytes, and sha256")
    path = record_path(value, base_dir=base_dir).resolve()
    consumed = path if snapshot is None else snapshot.resolve()
    try:
        verify_record(label, {**value, "path": str(consumed)}, base_dir=base_dir)
    except AssertionError as error:
        raise ValueError(str(error)) from error
    return consumed, {"path": str(path), "bytes": value["bytes"], "sha256": value["sha256"].upper()}


def _bound_sources(manifest: dict, records: dict[str, dict]) -> None:
    if manifest.get("role") != "simulation_run_manifest" or not isinstance(manifest.get("inputs"), dict) or not isinstance(manifest.get("outputs"), list):
        raise ValueError("parent manifest must publish input/output records")
    published = [*manifest["inputs"].values(), *manifest["outputs"]]
    base = Path(records["parent_manifest"]["path"]).parent
    for name in ("frontend_geometry", "oatof_resolved"):
        expected = records[name]
        if not any(record_path(row, base_dir=base).resolve() == Path(expected["path"])
                   and row.get("bytes") == expected["bytes"]
                   and str(row.get("sha256", "")).upper() == expected["sha256"] for row in published):
            raise ValueError(f"parent manifest does not bind {name}")


def _provider_projection(frontend: dict, oatof: dict, variant: str) -> tuple[Any, dict, str, dict]:
    original = frontend["composition_plan"]
    parent = compile_assembly_layout(original["recipe"], original["components"])
    expected = (compile_assembly_layout(original["recipe"], original["components"], local_scope=original["local_scope"])
                if "local_scope" in original else parent)
    if {key: value for key, value in original.items() if key != "input_files"} != expected:
        raise ValueError("frontend composition plan differs from frozen embedded inputs")
    oatof_id, bindings = _science._local_electrodes(frontend)
    selected = derive_assembly_scope(parent, local_scope=dict(instance_ids=[oatof_id],
        research_scope="OA-only static field comparison", boundary_assumptions="Omit other instances; isolated OA with the declared common zero-normal outer box"))
    interface = parent["components"][oatof_id]
    if interface["local_frame_id"] != "oatof_global":
        raise ValueError("paired OA static fields require the oaTOF provider local frame")
    port = interface["ports"]["side_entry"]
    section = port["cross_section"]
    if section["shape"] != "rectangle":
        raise ValueError("paired OA static fields require the provider rectangular side opening")
    opening = dict(center_mm=port["center_mm"], width_mm=section["width_mm"], height_mm=section["height_mm"])
    domain = frontend["numerical_domains"]["parent"]
    projection = resolve_accelerator_geometry(oatof, variant_id=variant)
    project_side_opening(projection.local_region, side_opening=opening,
        cell_mm_xyz=domain["cell_mm_xyz"], pa_origin_mm=domain["instance_origin_mm"])
    if projection.local_region != frontend["accelerator_projection"]:
        raise ValueError("frontend physical accelerator projection differs from its resolved provider and mechanical side opening")
    if resolve_provider_assembly_interface(oatof, projection=projection, geometry_profile_id=interface["geometry_profile_id"],
                                           schema_version=interface["schema_version"]) != interface:
        raise ValueError("parent oaTOF mechanical interface differs from the actual provider projection")
    return projection, selected, oatof_id, bindings










def prepare(request_path: Path, output_dir: Path, *, source_snapshot_root: Path | None = None,
            source_base_dir: Path | None = None) -> dict[str, Any]:
    """Write GEM, geometry, point and plan files from a verified schema-2 request."""
    request = _read(request_path)
    required = {
        "schema_version",
        "role",
        "source_records",
        "accelerator_variant",
        "numerical_domain",
        "clearance_policy",
        "sample_points",
    }
    if set(request) != required or request["schema_version"] != 2 or request["role"] != _ROLE:
        raise ValueError("paired accelerator static field request schema differs")
    sources = request["source_records"]
    if not isinstance(sources, dict) or set(sources) != _REQUIRED_RECORDS:
        raise ValueError("source_records requires parent_manifest, frontend_geometry, oatof_resolved")
    frozen: dict[str, dict[str, Any]] = {}
    source_paths: dict[str, Path] = {}
    for name in sorted(_REQUIRED_RECORDS):
        snapshot = None if source_snapshot_root is None else source_snapshot_root / f"{name}.json"
        source_paths[name], frozen[name] = _record(sources[name], name,
            request_path.parent if source_base_dir is None else source_base_dir, snapshot=snapshot)
    _bound_sources(_read(source_paths["parent_manifest"]), frozen)
    frontend, oatof = _read(source_paths["frontend_geometry"]), _read(source_paths["oatof_resolved"])
    if request["accelerator_variant"] != "three_zone_square":
        raise ValueError("paired OA-only static field validation supports only three_zone_square")
    domain = request["numerical_domain"]
    if not isinstance(domain, dict) or set(domain) != {
        "pa_bounds_mm",
        "cell_mm_xyz",
        "boundary_policy",
        "comsol_outer_boundary",
        "comsol_mesh",
    }:
        raise ValueError("numerical_domain contract differs")
    if domain["boundary_policy"] != "native_zero_neumann" or domain["comsol_outer_boundary"] != "zero_charge":
        raise ValueError("paired field requires native_zero_neumann and COMSOL zero_charge outer boundaries")
    box, pitch = _science._box(domain["pa_bounds_mm"]), _science._pitch(domain["cell_mm_xyz"])
    _science._validate_grid_dimensions(box, pitch)
    mesh = domain["comsol_mesh"]
    if not isinstance(mesh, dict) or set(mesh) != {
        "global_automatic_level", "electrode_boundary_maximum_element_size_mm", "electrode_boundary_growth_rate"
    }:
        raise ValueError("comsol_mesh requires global_automatic_level, electrode_boundary_maximum_element_size_mm and electrode_boundary_growth_rate")
    level = mesh["global_automatic_level"]
    if type(level) is not int or not 1 <= level <= 9:
        raise ValueError("COMSOL global_automatic_level must be an integer from 1 to 9")
    mesh = {
        "global_automatic_level": level,
        **{name: _science._finite(mesh[name], f"COMSOL {name}", positive=True) for name in (
            "electrode_boundary_maximum_element_size_mm", "electrode_boundary_growth_rate")},
    }
    if mesh["electrode_boundary_growth_rate"] < 1:
        raise ValueError("COMSOL electrode_boundary_growth_rate must be at least 1")
    policy = request["clearance_policy"]
    if not isinstance(policy, dict) or set(policy) != {"metal_clearance_mm", "sheet_clearance_mm"}:
        raise ValueError("clearance_policy requires metal_clearance_mm and sheet_clearance_mm")
    policy = {name: _science._finite(policy[name], name, positive=True) for name in policy}
    provider, scope, oatof_id, bindings = _provider_projection(frontend, oatof, request["accelerator_variant"])
    # Validate the frozen physical projection on its original grid, then derive
    # only the new numerical aperture rasterization for the common BVP grid.
    projection = provider.local_region
    interface = scope["components"][oatof_id]["ports"]["side_entry"]
    opening = dict(center_mm=interface["center_mm"], width_mm=interface["cross_section"]["width_mm"],
                   height_mm=interface["cross_section"]["height_mm"])
    project_side_opening(projection, side_opening=opening, cell_mm_xyz=pitch,
        pa_origin_mm={axis: box[f"{axis}_min"] for axis in "xyz"})
    _science._validate_box_covers_provider(box, projection, policy["metal_clearance_mm"])
    electrical = resolve_accelerator_electrical_design(oatof, variant_id=request["accelerator_variant"], schema_version=1)
    points = _science._validate_points(request["sample_points"], box=box, geometry=projection, policy=policy)
    frontend_domain = resolve_frontend_field_domain(oatof, projection=provider,
        geometry_profile_id=scope["components"][oatof_id]["geometry_profile_id"])
    gem, compiled = compile_paired_accelerator(projection, composition_plan=scope,
        instance_id=oatof_id, frontend_domain=frontend_domain, bindings=bindings,
        provider_record=request["source_records"]["oatof_resolved"],
        bounds_mm=box, cell_mm_xyz=pitch)
    grid = compiled["numerical_domains"]["parent"]
    if (compiled["accelerator_projection"] != projection or compiled["composition_plan"] != scope
            or grid["bounds_mm"] != box or grid["cell_mm_xyz"] != pitch):
        raise ValueError("compiled OA geometry differs from the frozen physical projection or common domain")
    on_voltages = _science._on_voltages(electrical, compiled["electrode_bindings"][oatof_id])
    output_dir.mkdir(parents=True, exist_ok=True)
    gem_path = output_dir / "paired_accelerator.gem"
    gem_path.write_text(gem, encoding="utf-8", newline="\n")
    geometry_path = output_dir / "paired_accelerator_geometry.json"
    geometry_path.write_text(json.dumps(compiled, indent=2, allow_nan=False)+"\n", encoding="utf-8", newline="\n")
    point_path = output_dir / "paired_accelerator_field_points.csv"
    with point_path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=["point_id", "x_mm", "y_mm", "z_mm"], lineterminator="\n")
        writer.writeheader()
        writer.writerows(points)
    plan = {
        "schema_version": 2,
        "role": "oatof_paired_accelerator_static_field_plan",
        "claim_limit": "OA-only provider GEM and common BVP preparation only; no native field, numerical-equivalence, particle, RF, pulse, or full-instrument conclusion.",
        "source_records": frozen,
        "accelerator_variant": request["accelerator_variant"],
        "oatof_instance_id": oatof_id,
        "composition_plan": scope,
        "coordinate_frame": "oatof_global",
        "numerical_domain": {
            "pa_bounds_mm": box,
            "cell_mm_xyz": pitch,
            "boundary_policy": domain["boundary_policy"],
            "comsol_outer_boundary": domain["comsol_outer_boundary"],
            "comsol_mesh": mesh,
        },
        "clearance_policy": policy,
        "accelerator_geometry": projection,
        "accelerator_electrical": electrical,
        "static_on_electrode_voltages_v": on_voltages,
        "sample_points": {
            "path": str(point_path.resolve()),
            "count": len(points),
            "schema": ["point_id", "x_mm", "y_mm", "z_mm"],
        },
        "native_geometry_compilation": {
            "status": "compiled_gem",
            "local_scope_instance_id": oatof_id,
            "gem_record": file_record(gem_path),
            "geometry_record": file_record(geometry_path),
            "grid": grid,
            "electrode_bindings": compiled["electrode_bindings"],
        },
    }
    plan_path = output_dir / "paired_accelerator_static_field_plan.json"
    plan_path.write_text(json.dumps(plan, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return plan
