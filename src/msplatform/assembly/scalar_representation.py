"""Canonical component sheets and explicit scalar-grid representation geometry.

These calculations project admitted geometry and ordered support windows only;
they do not read products or qualify masks, sampled fields or trajectories.
"""
from __future__ import annotations
import copy
import math
from collections.abc import Mapping
from typing import Any
from msplatform.assembly.geometry_primitives import world_bounds
from msplatform.components.shape_query import shape_relation

def ideal_sheet_grid_projection(projection: Mapping[str, Any], grid: Mapping[str, Any], *, allow_partial: bool = False) -> list[dict[str, Any]]:
    """Project canonical world-XY sheets to exact grid-node runs; never snap a plane."""
    origin, pitch, dims = grid['origin_mm'], grid['pitch_mm'], grid['dimensions']
    rows = []
    for member in projection['members']:
        if member['representation_role'] != 'ideal_surface':
            continue
        lo, hi = world_bounds(member)
        if any(hi[a] < origin[a] or lo[a] > origin[a] + (dims[a]-1)*pitch[a] for a in range(3)):
            continue
        shape, pose = member['shape'], member['transform']
        if shape['kind'] not in ('box', 'annulus'):
            raise ValueError('unsupported intersecting ideal sheet')
        rotation = pose['rotation']
        axes = ([a for a, size in enumerate(shape['size_mm']) if size == 0]
                if shape['kind'] == 'box' else [2])
        if (len(axes) != 1 or abs(rotation[2][axes[0]]) != 1
                or (shape['kind'] == 'annulus' and (shape['z_min_mm'] != shape['z_max_mm']
                                                     or shape['inner_radius_mm'] != 0))):
            raise ValueError('unsupported intersecting ideal sheet orientation or shape')
        normal_axis = axes[0]
        q = (lo[2]-origin[2])/pitch[2]
        k = round(q)
        if lo[2] != hi[2] or not 0 <= k < dims[2] or origin[2]+k*pitch[2] != lo[2]:
            if not allow_partial:
                raise ValueError('intersecting ideal sheet is not aligned with scalar grid')
            # Conservative bounds retain the true canonical plane; never snap it.
            rows.append(dict(instance_id=member['instance_id'], electrode_group_id=member['electrode_group_id'],
                             member_id=member['member_id'], unsupported_bounds_mm=[
                                 [math.nextafter(lo[a], -math.inf), math.nextafter(hi[a], math.inf)] for a in range(3)]))
            continue
        # Quotient rounding can place a node exactly on an edge just outside
        # ceil/floor bounds. Include its neighbours and let shape_relation
        # decide from the actual reconstructed world-node coordinates.
        imin = max(0, math.ceil((lo[0]-origin[0])/pitch[0])-1)
        imax = min(dims[0]-1, math.floor((hi[0]-origin[0])/pitch[0])+1)
        jmin = max(0, math.ceil((lo[1]-origin[1])/pitch[1])-1)
        jmax = min(dims[1]-1, math.floor((hi[1]-origin[1])/pitch[1])+1)
        translation = pose['translation_mm']
        for j in range(jmin, jmax+1):
            start = end = None
            for i in range(imin, imax+1):
                world = [origin[0]+i*pitch[0], origin[1]+j*pitch[1], lo[2]]
                delta = [world[a]-translation[a] for a in range(3)]
                local = [sum(rotation[a][b]*delta[a] for a in range(3)) for b in range(3)]
                # The verified world plane is the image of this exact local plane.
                local[normal_axis] = shape['center_mm'][normal_axis] if shape['kind'] == 'box' else shape['z_min_mm']
                if shape_relation(shape, local) == 'boundary':
                    if start is None: start = i
                    if end is not None and i != end+1: raise ValueError('ideal sheet row is not contiguous')
                    end = i
            if start is not None:
                rows.append(dict(instance_id=member['instance_id'], electrode_group_id=member['electrode_group_id'],
                                 member_id=member['member_id'], i_min=start, i_max=end,
                                 j_min=j, j_max=j, k=k))
    return rows

def validate_window_halo(grid: Mapping[str, Any], box: Any, label: str) -> None:
    """Apply the existing adapter halo rule to an already validated grid and box."""
    for i, (lo, hi) in enumerate(box):
        qlo=(lo-grid['origin_mm'][i])/grid['pitch_mm'][i]
        qhi=(hi-grid['origin_mm'][i])/grid['pitch_mm'][i]
        if math.floor(qlo)-1 < 0 or math.ceil(qhi)+1 >= grid['dimensions'][i]:
            raise ValueError('scalar refinement active box lacks support halo: ' + label)

def validate_representation_grid(projection: Mapping[str, Any], grid: Mapping[str, Any]) -> None:
    if not isinstance(grid, Mapping) or grid.get('frame_id') != projection.get('assembly_frame_id') or not isinstance(grid.get('frame_id'), str) or not grid['frame_id']:
        raise ValueError('scalar representation grid frame differs')
    for key in ('origin_mm', 'pitch_mm', 'dimensions'):
        if not isinstance(grid.get(key), (list, tuple)) or len(grid[key]) != 3:
            raise ValueError('scalar representation grid requires three axes')
    if any(type(x) not in (int,float) or not math.isfinite(x) for x in grid['origin_mm']):
        raise ValueError('scalar representation origin must be finite')
    if any(type(x) not in (int,float) or not math.isfinite(x) or x <= 0 for x in grid['pitch_mm']):
        raise ValueError('scalar representation pitch must be finite and positive')
    if any(type(x) is not int or x < 2 for x in grid['dimensions']):
        raise ValueError('scalar representation dimensions must be integer and at least two')

def preflight_scalar_representation(projection: Mapping[str, Any], base_grid: Mapping[str, Any],
                                    windows: list[Mapping[str, Any]], *, allow_partial_sheets: bool) -> dict[str, Any]:
    """Report planned sheet representation and ordered halo; no mask or flight claim."""
    if type(allow_partial_sheets) is not bool: raise ValueError('explicit partial sheet policy required')
    if not isinstance(projection, Mapping) or not isinstance(projection.get('members'), list):
        raise ValueError('canonical projection members required')
    if not isinstance(windows, list): raise ValueError('ordered scalar refinement windows must be a list')
    validate_representation_grid(projection,base_grid)
    def sheet_rows(grid):
        try:
            return ideal_sheet_grid_projection(projection,grid,allow_partial=allow_partial_sheets)
        except (KeyError, TypeError) as exc:
            raise ValueError('malformed or unsupported canonical sheet bounds') from exc
    def capabilities(grid):
        return dict(any_supported_stencil=all(n >= 3 for n in grid['dimensions']))
    levels=[dict(name='base',ideal_sheet_projection=sheet_rows(base_grid),**capabilities(base_grid))]
    names=set()
    for window in windows:
        if not isinstance(window,Mapping) or set(window)!={'name','active_box_mm','grid'}:raise ValueError('planned window requires name, active box and grid')
        name=window['name'];box=window['active_box_mm'];grid=window['grid']
        if not isinstance(name,str) or not name.strip() or name in names:raise ValueError('scalar refinement window names must be nonempty and unique')
        names.add(name)
        if (not isinstance(box,(list,tuple)) or len(box)!=3 or any(not isinstance(axis,(list,tuple)) or len(axis)!=2 or any(type(x) not in (int,float) or not math.isfinite(x) for x in axis) or axis[0]>=axis[1] for axis in box)):
            raise ValueError('scalar refinement active box must contain three finite ordered intervals')
        validate_representation_grid(projection,grid);validate_window_halo(grid,box,name)
        levels.append(dict(name=name,active_box_mm=copy.deepcopy(box),ideal_sheet_projection=sheet_rows(grid),**capabilities(grid)))
    return dict(scope='representation_only_no_mask_or_trajectory_claim',allow_partial_sheets=allow_partial_sheets,levels=levels)
