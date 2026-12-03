"""IP geometry projection for recorded diagnostics."""
from msplatform.components.shape_query import shape_bounds
from msplatform.components.ion_processor.coordinates import to_project_position
from msplatform.analysis.ip_diagnostics import coordinate_axes

def project_geometry(config: dict) -> dict:
    """Rotate frozen local-solid bounds for the declared diagnostic frame."""
    projection = config["native_projection"]
    if "coordinate_transform" not in config:
        return projection
    electrodes = []
    for electrode in projection["electrodes"]:
        solids = []
        for shape in electrode["solids"]:
            low, high = shape_bounds(shape)
            corners = [to_project_position(config, (x,y,z)) for x in (low[0],high[0]) for y in (low[1],high[1]) for z in (low[2],high[2])]
            solids.append(dict(shape="box", min_mm=[min(p[i] for p in corners) for i in range(3)], max_mm=[max(p[i] for p in corners) for i in range(3)]))
        electrodes.append({**electrode, "solids": solids})
    return {**projection, "electrodes": electrodes, "frame_id": config["coordinate_transform"]["to_frame_id"]}



def display_bounds(data: dict) -> dict:
    """Use declared apparatus/domain extents with explicit display-only margins."""
    b = data["config"]["baseline"]
    projection = data["config"]["native_projection"]
    g = b.get("geometry", {})
    if {"guide_length_mm", "hp_length_mm", "lp_length_mm"} <= set(g):
        x_range = (-5.0, sum(g[key] for key in ("guide_length_mm", "hp_length_mm", "lp_length_mm")) + 5.0)
    else:
        x_range = (projection.get("origin_mm", [-1,-4,-4])[0]-4, projection.get("maximum_mm", [4,10,4])[0]+3)
    n = b.get("native_geometry", {})
    y_min = n.get("domain_min_y_mm", projection.get("origin_mm", [-1,-4,-4])[1])
    y_max = n.get("domain_max_y_mm", projection.get("maximum_mm", [4,10,4])[1])
    margin = .03*(y_max-y_min)
    center = g.get("lp_center_mm", (x_range[0]+x_range[1])/2)
    half = g.get("extraction_slit_length_mm", 8)/2
    full_vertical=(y_min-margin,y_max+margin)
    local_vertical=(-1,y_max+margin)
    if "coordinate_transform" in data["config"]:
        full_vertical=tuple(sorted(to_project_position(data["config"],(0,value,0))[2] for value in full_vertical))
        local_vertical=tuple(sorted(to_project_position(data["config"],(0,value,0))[2] for value in local_vertical))
    return dict(full_x_mm=x_range, full_y_mm=full_vertical,
                local_x_mm=(center-half,center+half), local_y_mm=local_vertical,
                display_axes=coordinate_axes(data),
                aspect="auto; axial and transverse display scales differ", local_policy="LP extraction zoom only; particles outside shown in full-range timed_clouds and counted explicitly")




def bounding_projection(config: dict) -> dict:
    """Return the same displayed shape bounds with component geometry resolved."""
    projection = project_geometry(config)
    electrodes = []
    for electrode in projection["electrodes"]:
        solids = []
        for shape in electrode["solids"]:
            low, high = shape_bounds(shape)
            solids.append({"low": low, "high": high})
        electrodes.append({**electrode, "solids": solids})
    return {**projection, "electrodes": electrodes}
