"""OA-only native geometry for the explicitly shared paired-static BVP.

The caller authenticates its frozen physical projection and common box. This
adapter renders that exact projection, including its numerical aperture carve;
it never resolves a composite instrument or emits downstream PA descriptors.
"""
from __future__ import annotations

import copy

from msplatform.adapters.simion.accelerator_renderer import render_accelerator_local_geometry
from msplatform.adapters.simion.gem_domain import _numerical_box, render_frontend_domain


def compile_paired_accelerator(projection: dict, *, composition_plan: dict,
                                instance_id: str, electrodes: dict,
                                bindings: dict,
                                bounds_mm: dict, cell_mm_xyz: dict) -> tuple[str, dict]:
    """Render exact validated OA metal, ideal sheets and electrode namespace."""
    if composition_plan["scope"]["instance_ids"] != [instance_id]:
        raise ValueError("paired OA geometry requires exactly its selected accelerator")
    box, dimensions = _numerical_box(bounds_mm, cell_mm_xyz)
    body = "\n".join(render_accelerator_local_geometry(projection,
        cell_x_mm=cell_mm_xyz["x"], cell_z_mm=cell_mm_xyz["z"],
        electrodes=electrodes, render_intermediate2_sheet=True))
    origin = {axis: box[axis + "_min"] for axis in "xyz"}
    gem = render_frontend_domain(body, dimensions=dimensions,
        cell_mm_xyz=cell_mm_xyz, pa_origin_mm=origin)
    grid = dict(dimensions=dimensions, cell_mm_xyz=copy.deepcopy(cell_mm_xyz),
                instance_origin_mm=origin, bounds_mm=box)
    return gem, dict(composition_plan=copy.deepcopy(composition_plan),
        native_frame_id=composition_plan["components"][instance_id]["local_frame_id"],
        accelerator_projection=copy.deepcopy(projection), numerical_domains={"parent": grid},
        electrode_bindings={instance_id: copy.deepcopy(bindings)})
