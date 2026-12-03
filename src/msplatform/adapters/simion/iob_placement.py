"""Project validated rigid transforms into SIMION native IOB instance controls."""
from __future__ import annotations
import math


def rigid_iob_placement(transform, *, origin_mm=(0., 0., 0.)):
    """Project the existing proper-rotation convention to official IOB controls.

    This is the single representation conversion used by RF and dual-cone;
    scientific position/vector transforms remain owned by RigidTransform.
    """
    from msplatform.contracts.rigid_transform import RigidTransform

    RigidTransform.from_contract(transform)
    rotation, translation = transform['rotation'], transform['translation_mm']
    cos_el = math.hypot(rotation[0][0], rotation[2][0])
    el = math.atan2(rotation[1][0], cos_el)
    if cos_el > 0.:
        az, rt = math.atan2(-rotation[2][0], rotation[0][0]), math.atan2(-rotation[1][2], rotation[1][1])
    else:
        az, rt = math.atan2(rotation[0][2], rotation[2][2]), 0.
    world_origin = [sum(rotation[a][k] * origin_mm[k] for k in range(3)) + translation[a] for a in range(3)]
    return dict(zip(('x_mm', 'y_mm', 'z_mm'), world_origin, strict=True),
                az_deg=math.degrees(az), el_deg=math.degrees(el), rt_deg=math.degrees(rt),
                scale=1., ox=0., oy=0., oz=0.)
