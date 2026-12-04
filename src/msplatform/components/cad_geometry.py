"""Neutral validation of canonical physical-solid shape specifications."""
from __future__ import annotations
import math


def _finite(values):
    if any(type(v) not in (int,float) or not math.isfinite(v) for v in values): raise ValueError('CAD dimensions must be finite')


def _validate_shape(spec, *, surface=False):
    kind=spec.get('kind')
    if kind in {'union','intersection'}:
        if not spec.get('parts'): raise ValueError('empty physical union')
        for part in spec['parts']: _validate_shape(part,surface=surface)
    elif kind=='difference':
        _validate_shape(spec['base'],surface=surface)
        if not spec['tools']: raise ValueError('empty Boolean tool list')
        for tool in spec['tools']: _validate_shape(tool,surface=surface)
    elif kind=='helical_circular_section':
        required={'kind','start_axis_center_mm','axis','start_radial_direction','handedness',
                  'major_radius_mm','wire_radius_mm','axial_pitch_mm','turns','section_plane','end_faces'}
        if (set(spec)!=required or spec['section_plane']!='axial_radial' or spec['end_faces']!='planar_section'
                or spec['handedness'] not in {'left_handed','right_handed'} or surface):
            raise ValueError('invalid helical solid authority')
        center,axis,radial=(spec[key] for key in ('start_axis_center_mm','axis','start_radial_direction'))
        if any(not isinstance(vec,(list,tuple)) or len(vec)!=3 for vec in (center,axis,radial)):
            raise ValueError('helical solid requires explicit three-dimensional frame')
        major,minor,pitch,turns=(spec[key] for key in ('major_radius_mm','wire_radius_mm','axial_pitch_mm','turns'))
        _finite([*center,*axis,*radial,major,minor,pitch,turns])
        if (any(not math.isclose(math.hypot(*vec),1., rel_tol=0.,abs_tol=1e-12) for vec in (axis,radial))
                or abs(sum(a*b for a,b in zip(axis,radial,strict=True)))>1e-12):
            raise ValueError('helical axis and start radial direction must be orthonormal')
        if not (0<minor<major and pitch>2*minor and 0<turns<=32):
            raise ValueError('helical solid requires positive radii, separated turns and bounded sweep')
    elif kind=='revolved_profile':
        points=spec.get('points_zr_mm',())
        if len(points)<3 or any(len(point)!=2 for point in points): raise ValueError('revolved profile requires z/r pairs')
        _finite([value for point in points for value in point])
        if any(point[1]<0 for point in points): raise ValueError('revolved profile radius cannot be negative')
        area=sum(a[0]*b[1]-b[0]*a[1] for a,b in zip(points,(*points[1:],points[0]),strict=True))
        if area==0: raise ValueError('revolved profile must enclose a nonzero section')
    elif kind in {'ip_box','ip_cylinder_x','ip_convex_polyhedron'}:
        from msplatform.components.shape_query import shape_bounds
        lo, hi = shape_bounds(dict(shape=kind[3:], **{k:v for k,v in spec.items() if k != 'kind'}))
        if any(a >= b for a,b in zip(lo,hi,strict=True)):
            raise ValueError('IP CAD physical solid must have strictly positive extents')
    elif kind=='extruded_yz_polygon':
        x, points=spec['x'],spec['polygon_yz_mm']
        if len(x)!=2 or len(points)<3 or any(len(p)!=2 for p in points):raise ValueError('MR polygon extrusion requires x bounds and yz vertices')
        _finite([*x,*[v for p in points for v in p]])
        if x[0]>=x[1] or sum(a[0]*b[1]-b[0]*a[1] for a,b in zip(points,(*points[1:],points[0]),strict=True))==0:
            raise ValueError('MR polygon extrusion requires nonzero physical span and area')
    elif kind=='box':
        _finite([*spec['center_mm'],*spec['size_mm']])
        if len(spec['center_mm'])!=3 or len(spec['size_mm'])!=3 or any(v<0 or (v==0 and not surface) for v in spec['size_mm']): raise ValueError('invalid box dimensions')
    elif kind=='cylinder':
        _finite([*spec['center_mm'],spec['radius_mm'],spec['height_mm']])
        if len(spec['center_mm'])!=3 or spec['radius_mm']<=0 or spec['height_mm']<0 or (spec['height_mm']==0 and not surface): raise ValueError('invalid cylinder dimensions')
    elif kind in {'rod','annulus'}:
        _finite([*spec['center_xy_mm'],spec['z_min_mm'],spec['z_max_mm']])
        if len(spec['center_xy_mm'])!=2 or spec['z_max_mm']<spec['z_min_mm'] or (spec['z_max_mm']==spec['z_min_mm'] and not surface): raise ValueError('invalid physical axial interval')
        if kind=='annulus':
            _finite([spec['inner_radius_mm'],spec['outer_radius_mm']])
            if not 0<=spec['inner_radius_mm']<spec['outer_radius_mm']: raise ValueError('invalid annulus radii')
        elif 'radius_mm' in spec:
            _finite([spec['radius_mm']])
            if spec['radius_mm']<=0: raise ValueError('invalid rod radius')
        else:
            _finite([spec[k] for k in ('semi_major_axis_mm','semi_minor_axis_mm','major_axis_angle_rad')])
            if not 0<spec['semi_minor_axis_mm']<=spec['semi_major_axis_mm']: raise ValueError('invalid ellipse axes')
    else: raise ValueError('unknown physical primitive')
