"""Decode sealed COMSOL stationary source/solver evidence without native execution.

The caller supplies its actual record-admission boundary so recursive cache and
operator-ancestry semantics remain owned by the source reader. Large MPH files
inherit their seals through that boundary, without copying or rehashing.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Callable, Mapping

from msplatform.contracts.native_grid import validate_scalar_grid_pitch_mm
from msplatform.contracts.machine_contracts import ModelContractError


def static_solver_numerics(solver: Mapping[str, Any]) -> dict[str, Any]:
    """Project sealed Study/solver trees onto the provider's named readback in volts."""
    keys = (
        "active_mesh_tag", "fc_solver", "fc_active", "iterative_active", "iterative_solver", "multigrid_active",
        "mg_prefun", "mg_cycle", "mg_amgauto", "mg_loweramg", "mg_prefermatfree",
        "stationary_control", "stationary_stol", "study_usestol", "study_stol",
        "scale_method", "scale_v", "field_scale_method", "rhob", "errorchk", "prefuntype", "nlinnormuse",
    )
    if "solver" not in solver:
        extra = ("fine_order", "fine_discretization", "manual_levels", "coarse_mesh", "coarse_discretization",
                 "coarse_order", "mg_casegen", "mg_caseuse", "mg_caseassem", "mg_levels", "mg_assemble",
                 "mg_keep", "matrix_format", "iterative_active_children", "pr", "po", "coarse_active_children", "coarse_solver")
        return {key: solver[key] for key in (*keys, *extra) if key in solver}
    nodes = {solver["study_step"]["path"]: solver["study_step"]}
    pending = list(solver["solver"])
    while pending:
        node = pending.pop()
        if node["path"] in nodes:
            raise ModelContractError("duplicate sealed solver node")
        nodes[node["path"]] = node
        pending.extend(node["children"])

    def value(path: str, name: str) -> Any:
        rows = [p for p in nodes[path]["properties"] if p["name"] == name]
        if len(rows) != 1 or rows[0]["read_error"]:
            raise ModelContractError(f"sealed solver property unavailable: {path}/{name}")
        return rows[0]["value"]

    stat, fc, it, mg, var = "sol1/s1", "sol1/s1/fc1", "sol1/s1/i1", "sol1/s1/i1/mg1", "sol1/v1"
    if value(it, "linsolver") != "cg":
        raise ModelContractError("ordinary scalar solver tree is not the reviewed CG/mg1 path")
    mesh = value("std1/stat", "mesh")
    if len(mesh) != 2 or mesh[0] != "geom1":
        raise ModelContractError("sealed Study does not bind one geom1 mesh")
    properties = {
        "fc_solver": (fc,"linsolver"), "iterative_solver": (it,"linsolver"),
        "mg_prefun": (mg,"prefun"), "mg_cycle": (mg,"mgcycle"), "mg_amgauto": (mg,"amgauto"),
        "mg_loweramg": (mg,"loweramg"), "mg_prefermatfree": (mg,"prefermatfree"),
        "stationary_control": (stat,"control"), "stationary_stol": (stat,"stol"),
        "study_stol": ("std1/stat","stol"), "scale_method": (var,"scalemethod"), "scale_v": (var,"scaleval"),
        "field_scale_method": (var+"/comp1_V","scalemethod"), "rhob": (it,"rhob"),
        "errorchk": (it,"errorchk"), "prefuntype": (it,"prefuntype"), "nlinnormuse": (it,"nlinnormuse"),
    }
    result = {key: value(*pair) for key, pair in properties.items()}
    use_stol = value("std1/stat", "usestol")
    if use_stol not in ("on", "off"):
        raise ModelContractError("sealed Study tolerance switch is invalid")
    result.update(active_mesh_tag=mesh[1], fc_active=nodes[fc]["is_active"],
                  iterative_active=nodes[it]["is_active"], multigrid_active=nodes[mg]["is_active"],
                  study_usestol=use_stol == "on")
    return result


def _read_typed_scalar_export(manifest: Path, *, record: Callable, read: Callable) -> dict[str, Any]:
    """Admit the exact current same-mesh HDF witness, without inventing a PA path."""
    from msplatform.io.cartesian_scalar_grid import (
        CARTESIAN_SCALAR_GRID_FORMAT, MAX_BLOCK_POINTS, iter_cartesian_scalar_grid,
    )
    from msplatform.io.manifest_records import (
        guarded_input_records, record_path, require_completed_terminal_publication, validate_file_record,
    )

    manifest = Path(manifest).absolute()
    if manifest.name != "run_manifest.json" or manifest.resolve(strict=True) != manifest:
        raise ValueError("typed corridor grid requires its canonical owner manifest")
    require_completed_terminal_publication(manifest)
    owner = manifest.parent
    document = read(manifest)
    products = document.get("products")
    samples = products.get("samples") if isinstance(products, dict) else None
    if not isinstance(samples, dict):
        raise ValueError("typed corridor grid requires its declared samples product")
    metadata, data = samples.get("metadata"), samples.get("data")
    if not isinstance(metadata, dict) or not isinstance(data, dict):
        raise ValueError("typed corridor grid requires metadata and data records")
    digest = metadata.get("mask_sha256")
    if (document.get("status") != "success"
            or type(samples.get("schema_version")) is not int or samples["schema_version"] != 2
            or samples.get("kind") != "scalar_field_samples" or samples.get("status") != "complete"
            or metadata.get("scalar_grid_format") != CARTESIAN_SCALAR_GRID_FORMAT
            or metadata.get("scalar_grid_role") != "filled"
            or not isinstance(digest, str) or re.fullmatch(r"[0-9A-F]{64}", digest) is None
            or {"scalar_pa", "valid_pa", "field_v", "field_valid"} & data.keys()):
        raise ValueError("typed corridor grid product format, role, or completeness differs")
    sources = {key: owner / "inputs" / name for key, name in (
        ("voltage_authority", "frozen_input.json"), ("geometry_authority", "resolved_geometry.json"),
        ("scalar_grid", "field_samples.h5"), ("export_result", "result.json"),
    )}
    if any(path.resolve(strict=True) != path for path in sources.values()):
        raise ValueError("typed corridor asset path differs from its canonical owner")
    selected = validate_file_record(data.get("scalar_grid"), "typed corridor product")
    records = {name: record(manifest, path) for name, path in sources.items()}
    sealed = validate_file_record(records["scalar_grid"], "sealed typed corridor grid")
    if (record_path(selected, base_dir=owner) != sources["scalar_grid"]
            or record_path(sealed, base_dir=owner) != sources["scalar_grid"]
            or selected["bytes"] != sealed["bytes"] or selected["sha256"].upper() != sealed["sha256"].upper()):
        raise ValueError("typed corridor grid differs from its sealed product record")
    with guarded_input_records(dict(value, path=str(sources[name])) for name, value in records.items()):
        authority, geometry, grid = (read(sources[name]) for name in (
            "voltage_authority", "geometry_authority", "export_result"))
        if (grid.get("status") != "success" or grid.get("field_units") != "V"
                or grid.get("frame_id") != geometry.get("frame_id")):
            raise ValueError("typed corridor grid voltage, status or frame differs")
        validate_scalar_grid_pitch_mm(grid)
        points, fem, filled, invalid = (grid.get(key) for key in (
            "points", "fem_valid", "strict_conductor_filled", "remaining_invalid"))
        if (any(type(value) is not int or value < 0 for value in (points, fem, filled, invalid))
                or points != fem + filled + invalid):
            raise ValueError("typed corridor grid result census differs")
        checked_grid = dict(grid, point_count=points)
        valid_count = sum(int(valid.sum()) for _, valid in iter_cartesian_scalar_grid(
            sources["scalar_grid"], grid=checked_grid, sample_role="filled",
            block_points=MAX_BLOCK_POINTS, expected_mask_sha256=digest))
        if valid_count != fem + filled:
            raise ValueError("typed corridor grid validity differs from its result census")
    return dict(sources={name: str(path) for name, path in sources.items()}, records=records,
                authority=authority, geometry=geometry, grid=grid, scalar_grid_format=CARTESIAN_SCALAR_GRID_FORMAT,
                scalar_grid_role="filled", mask_sha256=digest)


def read_scalar_export(manifest: Path, export_sources: dict[str, str | dict[str, str]] | None = None, *,
                       record: Callable, read: Callable, scalar_grid_format: str | None = None) -> dict[str, Any]:
    """Read an explicitly typed current corpus or an explicitly referenced historical PA export."""
    if scalar_grid_format is not None:
        from msplatform.io.cartesian_scalar_grid import CARTESIAN_SCALAR_GRID_FORMAT

        if scalar_grid_format != CARTESIAN_SCALAR_GRID_FORMAT or export_sources is not None:
            raise ValueError("typed corridor source requires its own declared grid and exact format")
        return _read_typed_scalar_export(manifest, record=record, read=read)
    filenames = dict((
        ("voltage_authority", "frozen_input.json"), ("geometry_authority", "resolved_geometry.json"),
        ("scalar_pa", "field_v.pa"), ("valid_pa", "field_valid.pa"), ("export_result", "result.json")))
    if export_sources is None:
        sources = {name: manifest.parent / "inputs" / filename for name, filename in filenames.items()}
        asset_manifests = {name: manifest for name in sources}
    else:
        if not isinstance(export_sources, dict) or set(export_sources) != set(filenames):
            raise ValueError("export_sources requires all five named export paths with their role filenames")
        sources, asset_manifests = {}, {}
        for name, spec in export_sources.items():
            if isinstance(spec, dict):
                if set(spec) != {"path", "manifest"} or any(not isinstance(v, str) or not v for v in spec.values()):
                    raise ValueError("export source descriptor requires path/manifest only")
                p, owner = spec["path"], Path(spec["manifest"])
                owner = owner if owner.is_absolute() else manifest.parent / owner
                record(manifest, owner)
            else:
                p, owner = spec, manifest
            if not isinstance(p, str) or not p or Path(p).name != filenames[name]:
                raise ValueError("export_sources requires all five named export paths with their role filenames")
            sources[name] = Path(p) if Path(p).is_absolute() else manifest.parent / p
            asset_manifests[name] = owner
    records = {name: record(asset_manifests[name], p) for name, p in sources.items()}
    authority, geometry, grid = (read(sources[n]) for n in ("voltage_authority", "geometry_authority", "export_result"))
    if grid.get("status") != "success" or grid.get("field_units") != "V":
        raise ValueError("static binding requires a successful scalar-V export")
    validate_scalar_grid_pitch_mm(grid)
    return dict(sources={n: str(p.resolve()) for n, p in sources.items()}, records=records,
                authority=authority, geometry=geometry, grid=grid)
