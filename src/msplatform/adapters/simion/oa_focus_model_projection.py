"""Project the existing OA focus grid into native numerical coordinates."""
from __future__ import annotations

import hashlib

def project_focus_grid(plan):
    domain=plan['numerical_domain'];exit_local=domain['local_exit_z_mm']
    grid=dict(schema_version=1,role='oa_focus_native_grid_authority',surface='none',
        mirror_axes=list(domain['mirror_axes']),physical_span_mm=list(domain['span_mm']),
        stored_span_mm=list(domain['stored_span_mm']),mesh_mm_per_gu=list(domain['mesh_mm_per_gu']),
        dimensions=[round(length/step)+1 for length,step in zip(domain['stored_span_mm'],domain['mesh_mm_per_gu'],strict=True)],
        component_frame_origin_mm=[domain['iob_origin_mm'][0],domain['iob_origin_mm'][1],domain['iob_origin_mm'][2]-exit_local],
        gem_sha256=hashlib.sha256(plan['gem'].encode('utf8')).hexdigest().upper())
    origin=grid['component_frame_origin_mm'];span=grid['stored_span_mm']
    grid['component_domain']=dict(cell_mm_xyz=dict(zip('xyz',grid['mesh_mm_per_gu'],strict=True)),
        pa_bounds_mm={axis+suffix:origin[index]+(span[index] if suffix=='_max' else 0.)
            for index,axis in enumerate('xyz') for suffix in ('_min','_max')},symmetry='mirror_x',surface='none')
    numerics=dict(component_domains={'oa':grid['component_domain']})
    return grid,numerics
