"""OA-only native geometry for the explicitly shared paired-static BVP.

The caller authenticates its frozen physical projection and common box. This
adapter renders that exact projection, including its numerical aperture carve;
it never resolves a composite instrument or emits downstream PA descriptors.
"""
from __future__ import annotations

import copy

from msplatform.assembly.electrode_binding import validate_electrode_bindings
from msplatform.backends.simion.accelerator_renderer import render_accelerator_local_geometry
from msplatform.adapters.simion.gem_domain import _numerical_box, render_frontend_domain
from msplatform.adapters.simion.tof_electrode_mapping import native_frontend_electrodes


def compile_paired_accelerator(projection: dict, *, composition_plan: dict,
                                instance_id: str, frontend_domain: dict,
                                bindings: dict, provider_record: dict,
                                bounds_mm: dict, cell_mm_xyz: dict) -> tuple[str, dict]:
    """Render exact validated OA metal, ideal sheets and electrode namespace."""
    if composition_plan["scope"]["instance_ids"] != [instance_id]:
        raise ValueError("paired OA geometry requires exactly its selected accelerator")
    box, dimensions = _numerical_box(bounds_mm, cell_mm_xyz)
    electrodes = native_frontend_electrodes(bindings, frontend_domain=frontend_domain)
    groups = frontend_domain["electrode_group_ids"]
    binding_record = dict(schema_version=2, role="backend_electrode_bindings", backend="simion",
        field_domain_id=frontend_domain["domain_id"], provider_inputs={instance_id: provider_record},
        electrode_group_scope={instance_id: groups}, bindings=[dict(instance_id=instance_id,
            electrode_group_id=group, native_electrode_id=bindings[group]) for group in groups])
    validate_electrode_bindings({instance_id: composition_plan["components"][instance_id]},
        binding_record, field_domain_id=frontend_domain["domain_id"],
        provider_inputs={instance_id: provider_record}, electrode_group_scope={instance_id: groups})
    body = "\n".join(render_accelerator_local_geometry(projection,
        cell_x_mm=cell_mm_xyz["x"], cell_z_mm=cell_mm_xyz["z"],
        electrodes=electrodes, render_intermediate2_sheet=True))
    origin = {axis: box[axis + "_min"] for axis in "xyz"}
    gem = render_frontend_domain(body, dimensions=dimensions,
        cell_mm_xyz=cell_mm_xyz, pa_origin_mm=origin)
    grid = dict(dimensions=dimensions, cell_mm_xyz=copy.deepcopy(cell_mm_xyz),
                instance_origin_mm=origin, bounds_mm=box)
    return gem, dict(composition_plan=copy.deepcopy(composition_plan), native_frame_id="oatof_global",
        accelerator_projection=copy.deepcopy(projection), numerical_domains={"parent": grid},
        electrode_bindings={instance_id: copy.deepcopy(bindings)},
        frontend_field_domain=copy.deepcopy(frontend_domain), backend_electrode_bindings=binding_record)
