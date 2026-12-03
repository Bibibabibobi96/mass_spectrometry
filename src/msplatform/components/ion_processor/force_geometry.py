"""Frozen IP extraction geometry projected into ordered world planes."""
import itertools
from msplatform.components.ion_processor.coordinates import to_project_position, to_project_vector
from msplatform.components.shape_query import shape_bounds

REGIONS = ("upstream_E5", "E5_slab", "E5_to_E14_gap", "E14_slab", "downstream_E14")


def extraction_surfaces(config: dict) -> dict:
    """Derive four axial envelope planes from frozen E5/E14 CSG, not contacts."""
    direction = to_project_vector(config, (0, 1, 0))
    if tuple(direction) != (0.0, 0.0, -1.0):
        raise ValueError("force audit requires declared world -z extraction frame")
    electrodes = {item["electrode_id"]: item for item in config["native_projection"]["electrodes"]}
    slabs = []
    for electrode_id in (5, 14):
        bounds = [shape_bounds(shape) for shape in electrodes[electrode_id]["solids"]]
        positive = [(low,high) for low,high in bounds if low[1] > 0]
        if len(positive) != 1:
            raise ValueError("ambiguous extraction-side E5/E14 slab geometry")
        low,high = positive[0]
        z = [to_project_position(config, corner)[2] for corner in
             itertools.product(*zip(low, high, strict=True))]
        slabs.append(dict(electrode_id=electrode_id, upstream_z_mm=max(z), downstream_z_mm=min(z)))
    planes = [value for slab in slabs for value in (slab["upstream_z_mm"], slab["downstream_z_mm"])]
    if any(left <= right for left, right in zip(planes, planes[1:])):
        raise ValueError("E5/E14 surfaces are not ordered along -z extraction")
    return dict(slabs=slabs, planes_z_mm=planes, region_labels=list(REGIONS),
                interpretation="Axial CSG envelope slabs, not local metal faces or electrode contact tests; formed slopes and frozen cutouts remain geometric boundaries.")
