"""Project admitted split scalar grids and original collision records into SIMION PA/IOB slots."""
from __future__ import annotations
import copy
import math
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from msplatform.adapters.simion.model_types import CompiledPreparedModel
from msplatform.adapters.simion.prepared_model import model_geometry, require_prepared_model

WORLD_SLOTS = {"background": 1, "flight_tube": 2, "reflectron": 3, "accelerator": 4, "detector": 5}
WORLD_REPRESENTATION = "split_scalar_world_with_collision_geometry"

def project_split_scalar_world(model: CompiledPreparedModel, binding: Mapping[str, Any], *,
                               carriers: Mapping[str, Mapping[str, Any]], background_path: Path) -> dict:
    """Project authenticated scalar-grid and original carriers into native slots.

    The caller authenticates the binding and file records against their owners.
    No PA is opened or created here; an explicit native build/reopen is required.
    """
    document = require_prepared_model(model)
    compiled = model_geometry(model, downstream_drive=True)
    geometry = compiled.frontend_geometry
    if geometry.get("role") != "simion_split_oa_tof_geometry":
        raise ValueError("split scalar world requires split OA–TOF geometry")
    if (not isinstance(binding, Mapping) or binding.get("role") != "split_off_on_scalar_binding"
            or binding.get("model_identity_sha256") != document["model_identity_sha256"]
            or binding.get("clock") != document["drive"]["clock"]
            or binding.get("pulse") != document["drive"]["pulse"]):
        raise ValueError("split scalar world binding differs from the authenticated model")
    bases = binding.get("bases")
    if not isinstance(bases, Mapping) or set(bases) != {"off", "on"} or bases["off"].get("grid") != bases["on"].get("grid"):
        raise ValueError("split scalar OFF/ON world grids differ")
    grid = copy.deepcopy(bases["off"]["grid"])
    dims, pitch, origin = (grid.get(key) for key in ("dimensions", "pitch_mm", "origin_mm"))
    if (not all(isinstance(value, list) and len(value) == 3 for value in (dims, pitch, origin))
            or any(type(value) is not int or value < 3 for value in dims)
            or any(type(value) not in (int, float) or not math.isfinite(value) or value <= 0 for value in pitch)
            or any(type(value) not in (int, float) or not math.isfinite(value) for value in origin)):
        raise ValueError("split scalar world requires a finite complete grid")
    plan = geometry["composition_plan"]
    if grid.get("frame_id") != plan["assembly_frame_id"]:
        raise ValueError("scalar grid and assembly frame differ")
    oa = geometry["oa_instance_id"]
    pose = next(row["transform"] for row in plan["composition"]["instances"] if row["instance_id"] == oa)
    if pose["rotation"] != [[1,0,0],[0,1,0],[0,0,1]] or pose["translation_mm"] != [0,0,0]:
        raise ValueError("split scalar world currently requires identical assembly and OA native coordinates")
    if not isinstance(carriers, Mapping) or set(carriers) != set(WORLD_SLOTS) - {"background"}:
        raise ValueError("four original collision carrier roles are required")
    background = Path(background_path)
    if not background.is_absolute() or not str(background).isascii() or background.suffix.lower() != ".pa":
        raise ValueError("world background requires a fresh absolute ASCII PA path")
    slots = [dict(role="background", instance_index=1, priority_number=1, path=str(background),
        grid=dict(zip(("nx","ny","nz"),dims,strict=True), **dict(zip(("dx_mm","dy_mm","dz_mm"),pitch,strict=True))),
        placement=dict(x_mm=origin[0],y_mm=origin[1],z_mm=origin[2],az_deg=0.,el_deg=0.,rt_deg=0.,scale=1.))]
    specs = {row["role"]: row for row in compiled.downstream_specs}
    for role in ("flight_tube", "reflectron", "accelerator", "detector"):
        record = carriers[role]
        if not isinstance(record, Mapping) or not isinstance(record.get("path"), str):
            raise ValueError("original collision carrier requires an explicit record")
        path = Path(record["path"])
        if not path.is_absolute() or not str(path).isascii() or type(record.get("bytes")) is not int or record["bytes"] <= 0:
            raise ValueError("original collision carrier identity differs")
        digest = record.get("sha256")
        if not isinstance(digest,str) or len(digest)!=64 or any(c not in "0123456789abcdefABCDEF" for c in digest):
            raise ValueError("original collision carrier requires SHA-256")
        if role == "accelerator":
            dom = geometry["numerical_domains"]["parent"]
            native_grid = dict(dom["dimensions"], **{f"d{axis}_mm": dom["cell_mm_xyz"][axis] for axis in "xyz"})
            position = dom["instance_origin_mm"]
            place = dict(x_mm=position["x"],y_mm=position["y"],z_mm=position["z"],az_deg=0.,el_deg=0.,rt_deg=0.,scale=1.)
        else:
            spec = specs[role]; row = spec["native_instance"]; variables = spec["template_variables"]
            cells = ([variables["mmgu_xy"],variables["mmgu_xy"],variables["mmgu_z"]] if role=="detector" else
                     [variables["mmgu_axial"],variables["mmgu_radial"],variables["mmgu_radial"]])
            native_grid = dict(**{k:row[k] for k in ("nx","ny","nz")}, **dict(zip(("dx_mm","dy_mm","dz_mm"),cells,strict=True)))
            place = dict(x_mm=row["x_mm"],y_mm=row["y_mm"],z_mm=row["z_mm"],az_deg=row["az_deg"],el_deg=0.,rt_deg=0.,scale=1.)
        slot = WORLD_SLOTS[role]
        slots.append(dict(role=role,instance_index=slot,priority_number=slot,path=str(path),grid=native_grid,placement=place))
    probes = [[origin[k] + index[k]*pitch[k] for k in range(3)]
              for index in ((1,1,1),(dims[0]-2,1,1),(1,dims[1]-2,1),(1,1,dims[2]-2),
                            (dims[0]-2,dims[1]-2,dims[2]-2))]
    return dict(schema_version=1, role="split_scalar_world_projection", frame_id=grid["frame_id"],
        model_identity_sha256=document["model_identity_sha256"], clock=copy.deepcopy(document["drive"]["clock"]),
        grid=grid, slots=slots, role_slots=dict(WORLD_SLOTS), background_probes=probes,
        scalar_binding=copy.deepcopy(dict(binding)), representation=WORLD_REPRESENTATION,
        qualification="not_granted")
