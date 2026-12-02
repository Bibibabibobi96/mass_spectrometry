"""SIMION collision-only occupancy headers and overlay carrier coverage."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from msplatform.adapters.simion import collision_pa


def verify_collision_overlay_support(source: dict[str, Any], plan: dict[str, Any]) -> None:
    """Check real carrier coverage only inside the caller's payload read guards."""
    box = plan["box_mm"]
    carrier_bounds = {}
    def bounds(instance):
        key = (instance["pa_path"], tuple(instance["origin_mm"]))
        if key in carrier_bounds:
            return carrier_bounds[key]
        header = collision_pa.collision_pa_header(Path(instance["pa_path"]))
        if header.symmetry != 1 or header.raw_mirror & 7 not in (0, 1):
            raise ValueError("collision overlay requires planar independent collision instances")
        origin = instance["origin_mm"]
        extent = [(n-1)*d for n, d in zip((header.nx, header.ny, header.nz),
                  (header.dx_mm, header.dy_mm, header.dz_mm), strict=True)]
        carrier_bounds[key] = [origin[0]-extent[0] if header.raw_mirror & 1 else origin[0], *origin[1:],
                               *[origin[a]+extent[a] for a in range(3)]]
        return carrier_bounds[key]
    effective = [-box[3], box[1], box[2], *box[3:]]
    corridor = bounds(source["instances"][1])
    if any(effective[a] < corridor[a] or effective[a+3] > corridor[a+3] for a in range(3)):
        raise ValueError("collision overlay must remain inside the original corridor")
    for instance in source["instances"][2:]:
        other = bounds(instance)
        if all(effective[a] <= other[a+3] and other[a] <= effective[a+3] for a in range(3)):
            raise ValueError("collision overlay cannot mask the IP or detector PA volume")
    for probe in plan["priority_probes"]:
        point = probe["point_mm"]
        if not all(corridor[a] <= point[a] <= corridor[a+3] for a in range(3)):
            raise ValueError("collision overlay probe lies outside the original corridor")
        for instance in source["instances"][2:]:
            other = bounds(instance)
            if all(other[a] <= point[a] <= other[a+3] for a in range(3)):
                raise ValueError("collision overlay exterior probe is masked by another instance")
