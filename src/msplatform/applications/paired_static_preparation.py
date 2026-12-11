"""Prepare the solver-neutral contract for an OA-only static field comparison.

The existing SIMION geometry compiler renders the OA-only GEM from the same
frozen parent and provider. This stage solves no fields and creates no PA. Both
solvers consume the frozen common box, ON voltages and vacuum sample points.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pandas as pd

from msplatform.assembly.resolve_assembly import derive_assembly_scope
from msplatform.assembly.models.oa_tof import paired_static_field as _science
from msplatform.adapters.simion.accelerator_projection import project_side_opening
from msplatform.adapters.simion.paired_accelerator_geometry import compile_paired_accelerator
from msplatform.io.manifest_records import file_record
from msplatform.io.paired_field_samples import POINTS, write_paired_field_points

_ROLE = "oatof_paired_accelerator_static_field_request"


def _admit_current_prepared_model(path: Path) -> dict[str, Any]:
    """Re-admit the complete frozen split model before projecting an OA BVP.

    The caller must hold the published prepared-model artifact while reading.
    Its digest alone is not authority for the embedded geometry or drive.
    """
    from msplatform.adapters.simion.model_types import CompiledPreparedModel, CompiledSimionGeometry
    from msplatform.adapters.simion.prepared_model import require_prepared_model
    from msplatform.applications.prepared_model_admission import compile_admitted_prepared_model
    from msplatform.adapters.simion.frontend import frontend_electrode_maps
    from msplatform.assembly.models.oa_tof.split_geometry import admit_split_geometry_facts

    document = require_prepared_model(CompiledPreparedModel(Path(path).read_text(encoding='utf-8-sig')))
    geometry = document['geometry']
    frontend = geometry['frontend_geometry']
    if frontend.get('role') != 'simion_split_oa_tof_geometry':
        raise ValueError('paired BVP requires a current independent OA and TOF prepared model')
    components = document['components_resolved']
    facts = admit_split_geometry_facts(dict(composition_plan=frontend['composition_plan'],
                                           components_resolved=components))
    compiled = CompiledSimionGeometry(**{**geometry, 'downstream_specs': tuple(geometry['downstream_specs'])})
    rebuilt = compile_admitted_prepared_model(compiled, components,
        drive=document['drive'], physics=document['physics'], split_facts=facts)
    if rebuilt.document != document:
        raise ValueError('prepared model differs from its admitted geometry and drive')
    _, electrodes = frontend_electrode_maps(frontend)
    admitted = facts.document
    oa = admitted['oa']
    bindings = frontend['electrode_bindings'][oa]
    if frontend['native_frame_id'] != admitted['plan']['components'][oa]['local_frame_id']:
        raise ValueError('prepared OA native frame differs from its admitted component frame')
    if frontend['accelerator_projection'] != admitted['components'][oa]['geometry']:
        raise ValueError('prepared OA projection differs from its resolved component')
    table = {str(key): value for key, value in document['electrical_projection']['accelerator_on'].items()}
    if set(table) != {str(value) for value in bindings.values()}:
        raise ValueError('prepared OA ON voltage coverage differs from actual native slots')
    return dict(document=document, facts=admitted, oa=oa, bindings=bindings,
                electrodes=electrodes, on_voltages=table)


def _read(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"JSON object required: {path}")
    return value


def prepare(request_path: Path, output_dir: Path, *, prepared_model_path: Path, prepared_model_reference: dict,
            source_base_dir: Path | None = None) -> dict[str, Any]:
    """Write GEM, geometry, point and plan files from the verified current request."""
    request = _read(request_path)
    required = {"schema_version", "role", "prepared_model", "accelerator_variant", "numerical_domain", "clearance_policy", "sample_points"}
    if set(request) != required or request["schema_version"] != 3 or request["role"] != _ROLE:
        raise ValueError("paired accelerator static field request schema differs")
    if request["prepared_model"] != prepared_model_reference:
        raise ValueError("prepared model reference differs from the guarded Store source")
    admitted = _admit_current_prepared_model(prepared_model_path)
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
    facts = admitted["facts"]
    oatof_id, bindings = admitted["oa"], admitted["bindings"]
    scope = derive_assembly_scope(facts["plan"], local_scope=dict(instance_ids=[oatof_id],
        research_scope="OA-only static field comparison", boundary_assumptions="Omit other instances; isolated OA with the declared common zero-normal outer box"))
    interface = scope["components"][oatof_id]["ports"]["side_entry"]
    if interface["cross_section"]["shape"] != "rectangle":
        raise ValueError("paired OA static fields require the provider rectangular side opening")
    opening = dict(center_mm=interface["center_mm"], width_mm=interface["cross_section"]["width_mm"],
                   height_mm=interface["cross_section"]["height_mm"])
    projection = copy.deepcopy(facts["components"][oatof_id]["geometry"])
    project_side_opening(projection, side_opening=opening, cell_mm_xyz=pitch,
        pa_origin_mm={axis: box[f"{axis}_min"] for axis in "xyz"})
    _science._validate_box_covers_provider(box, projection, policy["metal_clearance_mm"])
    points = _science._validate_points(request["sample_points"], box=box, geometry=projection, policy=policy)
    on_voltages = admitted["on_voltages"]
    electrical = dict(operating_voltages_v=dict(
        shield=on_voltages[str(bindings["grounded_shield"])],
        repeller=on_voltages[str(bindings["repeller"])],
        grid1=on_voltages[str(bindings["intermediate_grid_1"])],
        intermediate2=on_voltages[str(bindings["intermediate_grid_2"])],
        grid2=on_voltages[str(bindings["exit_grid"])],
        rings=[on_voltages[str(bindings[group])] for group in sorted(bindings) if group.startswith("ring_")]))
    gem, compiled = compile_paired_accelerator(projection, composition_plan=scope,
        instance_id=oatof_id, electrodes=admitted["electrodes"], bindings=bindings,
        bounds_mm=box, cell_mm_xyz=pitch)
    grid = compiled["numerical_domains"]["parent"]
    if (compiled["accelerator_projection"] != projection or compiled["composition_plan"] != scope
            or grid["bounds_mm"] != box or grid["cell_mm_xyz"] != pitch):
        raise ValueError("compiled OA geometry differs from the frozen physical projection or common domain")
    output_dir.mkdir(parents=True, exist_ok=True)
    gem_path = output_dir / "paired_accelerator.gem"
    gem_path.write_text(gem, encoding="utf-8", newline="\n")
    geometry_path = output_dir / "paired_accelerator_geometry.json"
    geometry_path.write_text(json.dumps(compiled, indent=2, allow_nan=False)+"\n", encoding="utf-8", newline="\n")
    point_path = output_dir / "paired_accelerator_field_points.parquet"
    coordinate_frame = admitted["facts"]["plan"]["components"][oatof_id]["local_frame_id"]
    if any(row["point_id"] > 2**53 for row in points):
        raise ValueError("paired sample point IDs must fit the native binary64 wire exactly")
    write_paired_field_points(point_path, pd.DataFrame(points, columns=POINTS), coordinate_frame=coordinate_frame)
    plan = {
        "schema_version": 3,
        "role": "oatof_paired_accelerator_static_field_plan",
        "claim_limit": "OA-only provider GEM and common BVP preparation only; no native field, numerical-equivalence, particle, RF, pulse, or full-instrument conclusion.",
        "prepared_model": prepared_model_reference,
        "prepared_model_identity_sha256": admitted["document"]["model_identity_sha256"],
        "accelerator_variant": request["accelerator_variant"],
        "oatof_instance_id": oatof_id,
        "composition_plan": scope,
        "coordinate_frame": coordinate_frame,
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
            "format": "parquet",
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
