"""Physical multipole members projected from the unique resolved rod/body tables."""
from __future__ import annotations
import copy
import math
from msplatform.components.rf_multipole.electrode_topology import build_electrode_topology


def iter_geometry_members(resolved):
    """Return every actual rod piece and declared shell/cap, never native IDs."""
    groups=build_electrode_topology(resolved)
    result=[]
    for group in groups:
        for pointer in group['member_refs']:
            value=resolved
            for key in pointer.split('/')[1:]: value=value[int(key)] if isinstance(value,list) else value[key]
            row=copy.deepcopy(value)
            if group['electrode_group_id']=='grounded_shell':
                shape=dict(kind='annulus',center_xy_mm=[0,0],z_min_mm=row['z_min_mm'],z_max_mm=row['z_max_mm'],inner_radius_mm=row['inner_radius_mm'],outer_radius_mm=row['outer_radius_mm'])
            else:
                shape=dict(kind='rod',center_xy_mm=[row['center_x_mm'],row['center_y_mm']],z_min_mm=row['z_min_mm'],z_max_mm=row['z_max_mm'])
                if 'radius_mm' in row:
                    if any(k in row for k in ('semi_major_axis_mm','semi_minor_axis_mm','major_axis_angle_rad')):
                        raise ValueError('rod mixes round and ellipse fields')
                    shape['radius_mm']=row['radius_mm']
                else:
                    shape.update({k:row[k] for k in ('semi_major_axis_mm','semi_minor_axis_mm','major_axis_angle_rad')})
            result.append(dict(member_id=pointer,electrode_group_id=group['electrode_group_id'],source_refs=[pointer],
                shape=shape,representation_role='physical_solid',local_frame_id=resolved['coordinate']['coordinate_id'],length_unit='mm'))
    return tuple(result)


def contains_point(design, point, *, admitted_topology=None):
    from msplatform.components.rf_multipole.round_rod_geometry import points_inside_rods
    import numpy as np

    topology = build_electrode_topology(design) if admitted_topology is None else admitted_topology
    for group in topology:
        for pointer in group["member_refs"]:
            body = design
            for token in pointer.split("/")[1:]:
                body = body[int(token)] if isinstance(body, list) else body[token]
            if not body["z_min_mm"] <= point[2] <= body["z_max_mm"]:
                continue
            if group["electrode_group_id"] == "grounded_shell":
                r2 = point[0] ** 2 + point[1] ** 2
                if body["inner_radius_mm"] ** 2 <= r2 <= body["outer_radius_mm"] ** 2:
                    return True
            elif points_inside_rods(np.array([point[:2]]), {"rods": [body]}, include_boundary=True)[0]:
                return True
    return False


def conservative_local_bounds(resolved):
    """Bound the declared round rods and shells in the physical local frame.

    This is the established radial envelope, independent of PA cells and ports;
    it preserves the full rod span and every declared enclosure body.
    """
    geometry = resolved['geometry_mm']
    rods = geometry['rod_array']['rods']
    radius = max(math.hypot(rod['center_x_mm'], rod['center_y_mm']) + rod['radius_mm'] for rod in rods)
    axial_min, axial_max = geometry['rod_z_min'], geometry['rod_z_max']
    for body in geometry['enclosure_layout']['bodies']:
        radius = max(radius, body['outer_radius_mm'])
        axial_min = min(axial_min, body['z_min_mm'])
        axial_max = max(axial_max, body['z_max_mm'])
    return (-radius, -radius, axial_min), (radius, radius, axial_max)
