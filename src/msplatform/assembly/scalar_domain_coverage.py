"""Physical containment of an admitted scalar support around collision domains."""
from __future__ import annotations
import copy

def require_scalar_domain_coverage(frame_id, grid, domains):
    dims=grid['dimensions'];pitch=grid['pitch_mm'];origin=grid['origin_mm']
    if grid['frame_id'] != frame_id:
        raise ValueError('scalar background frame differs from collision domains')
    maximum=[origin[i]+(dims[i]-1)*pitch[i] for i in range(3)]
    for domain in domains:
        if any(domain['minimum_mm'][i]<origin[i] or domain['maximum_mm'][i]>maximum[i] for i in range(3)):
            raise ValueError('scalar background does not enclose each collision domain')
    return copy.deepcopy(grid)
