"""Optional CadQuery projection of canonical physical shape specifications."""
from __future__ import annotations
import math
from msplatform.contracts.rigid_transform import RigidTransform
from msplatform.components.cad_geometry import _finite, _validate_shape


def _shape(cq, spec):
    kind=spec['kind']
    if kind in {'union','intersection'}:
        parts=[_shape(cq,p) for p in spec['parts']]
        if not parts: raise ValueError('empty physical union')
        result=parts[0]
        for part in parts[1:]: result=result.fuse(part) if kind=='union' else result.intersect(part)
        return result
    if kind=='difference':
        result=_shape(cq,spec['base'])
        for tool in spec['tools']: result=result.cut(_shape(cq,tool))
        return result
    if kind=='helical_circular_section':
        _validate_shape(spec)
        start,axis,radial0=(cq.Vector(*spec[key]) for key in
                           ('start_axis_center_mm','axis','start_radial_direction'))
        tangent0=axis.cross(radial0)
        handedness=1 if spec['handedness']=='right_handed' else -1
        sections=math.ceil(96*spec['turns'])
        wires=[]
        for i in range(sections+1):
            turns=spec['turns']*i/sections
            theta=handedness*math.tau*turns
            radial=radial0*math.cos(theta)+tangent0*math.sin(theta)
            normal=tangent0*math.cos(theta)-radial0*math.sin(theta)
            center=start+axis*(spec['axial_pitch_mm']*turns)+radial*spec['major_radius_mm']
            wires.append(cq.Workplane(cq.Plane(origin=center,xDir=axis,normal=normal))
                         .circle(spec['wire_radius_mm']).val())
        solid=cq.Solid.makeLoft(wires)
        if not solid.isValid() or len(solid.Solids())!=1 or solid.Volume()<=0:
            raise ValueError('helical geometry did not produce one valid closed solid')
        return solid
    if kind=='revolved_profile':
        _validate_shape(spec)
        # CadQuery workplane-local x/y are radial r / axial z on the XZ plane.
        return cq.Workplane('XZ').polyline([(r,z) for z,r in spec['points_zr_mm']]).close().revolve(360,(0,0),(0,1)).val()
    if kind.startswith('ip_'):
        _validate_shape(spec)
        if kind == 'ip_box':
            lo, hi = spec['min_mm'], spec['max_mm']
            center = [(a+b)/2 for a,b in zip(lo,hi,strict=True)]
            size = [b-a for a,b in zip(lo,hi,strict=True)]
            return cq.Workplane('XY').box(*size).val().translate(tuple(center))
        if kind == 'ip_cylinder_x':
            return cq.Solid.makeCylinder(spec['radius_mm'], spec['x_max_mm']-spec['x_min_mm'],
                (spec['x_min_mm'],spec['center_y_mm'],spec['center_z_mm']), (1,0,0))
        if kind == 'ip_convex_polyhedron':
            from msplatform.components.shape_query import _convex_hull
            import numpy as np
            hull = _convex_hull(dict(shape='convex_polyhedron',vertices_mm=spec['vertices_mm']))
            faces = []
            for indices, plane in zip(hull.simplices, hull.equations, strict=True):
                points = hull.points[indices]
                if np.dot(np.cross(points[1]-points[0],points[2]-points[0]),plane[:3]) < 0:
                    points = points[[0,2,1]]
                wire = cq.Wire.makePolygon([tuple(float(v) for v in point) for point in points],close=True)
                faces.append(cq.Face.makeFromWires(wire))
            shell = cq.Shell.makeShell(faces)
            if not shell.isValid() or not shell.wrapped.Closed():
                raise ValueError('IP convex hull did not form a valid closed CAD shell')
            solid = cq.Solid.makeSolid(shell)
            if not solid.isValid() or not solid.Solids() or solid.Volume() <= 0:
                raise ValueError('IP convex hull did not form a valid CAD solid')
            return solid
        raise ValueError('unsupported IP physical CAD shape: '+kind)
    if kind=='extruded_yz_polygon':
        _validate_shape(spec)
        return cq.Workplane('YZ').polyline([tuple(p) for p in spec['polygon_yz_mm']]).close().extrude(spec['x'][1]-spec['x'][0]).val().translate((spec['x'][0],0,0))
    if kind=='box':
        center,size=spec['center_mm'],spec['size_mm'];_finite([*center,*size])
        if min(size)<=0: raise ValueError('physical CAD box must have positive spans')
        return cq.Workplane('XY').box(*size).val().translate(tuple(center))
    if kind=='cylinder':
        x,y,z=spec['center_mm'];r,h=spec['radius_mm'],spec['height_mm'];_finite([x,y,z,r,h])
        if min(r,h)<=0: raise ValueError('physical CAD cylinder must have positive dimensions')
        return cq.Workplane('XY').circle(r).extrude(h).val().translate((x,y,z-h/2))
    if kind in {'rod','annulus'}:
        x,y=spec['center_xy_mm'];lo,hi=spec['z_min_mm'],spec['z_max_mm'];_finite([x,y,lo,hi])
        if hi<=lo: raise ValueError('physical CAD axial interval must be positive')
        work=cq.Workplane('XY')
        angle=0.
        if kind=='annulus':
            inner,outer=spec['inner_radius_mm'],spec['outer_radius_mm'];_finite([inner,outer])
            if not 0<=inner<outer: raise ValueError('invalid annulus radii')
            work=work.circle(outer)
            if inner>0: work=work.circle(inner)
        elif 'radius_mm' in spec:
            r=spec['radius_mm'];_finite([r])
            if r<=0: raise ValueError('rod radius must be positive')
            work=work.circle(r)
        else:
            a,b,angle=(spec[k] for k in ('semi_major_axis_mm','semi_minor_axis_mm','major_axis_angle_rad'));_finite([a,b,angle])
            if not 0<b<=a: raise ValueError('invalid ellipse axes')
            work=work.ellipse(a,b)
        result=work.extrude(hi-lo).val()
        if angle: result=result.rotate((0,0,0),(0,0,1),math.degrees(angle))
        return result.translate((x,y,lo))
    raise ValueError('unsupported physical CAD shape: '+str(kind))


def _cad_precision_profile():
    from OCP.Precision import Precision
    approximation,confusion=Precision.Approximation_s(),Precision.Confusion_s()
    if approximation!=1e-6 or confusion!=1e-7:
        raise RuntimeError('OCCT precision differs from the predeclared millimetre CAD profile')
    return dict(profile_id='physical_solids_occt_approximation_v1', length_error_bound_mm=1e-6,
                occt_approximation=approximation, occt_confusion=confusion)


def _member_location(cq, transform):
    t = RigidTransform.from_contract(transform)
    r = t.rotation
    return cq.Location(cq.Plane(origin=t.translation_mm, xDir=(r[0][0],r[1][0],r[2][0]),
                               normal=(r[0][2],r[1][2],r[2][2])))




def placed_physical_solid(member):
    """Project one canonical member; optional CAD is loaded only on demand."""
    try:
        import cadquery as cq
    except ImportError as error:
        raise RuntimeError('ambiguous conductor separation requires optional cad-step') from error
    _cad_precision_profile()
    _validate_shape(member['shape'])
    solid = _shape(cq, member['shape']).moved(_member_location(cq, member['transform']))
    if not solid.isValid() or not solid.Solids() or solid.Volume() <= 0:
        raise ValueError('invalid canonical CAD physical member')
    return solid


def classify_solid_pair(first, second, *, proven_contact=False):
    """Prove separation or topological contact; unresolved cases fail closed."""
    profile = _cad_precision_profile()
    distance = first.distance(second)
    if not math.isfinite(distance) or distance < 0:
        raise ValueError('invalid CAD separation distance')
    if distance > 2 * profile['length_error_bound_mm']:
        return 'separated'
    if distance != 0:
        raise ValueError('ambiguous CAD separation within precision profile')
    common = first.intersect(second)
    if common.wrapped.IsNull() or not common.isValid():
        raise ValueError('CAD contact topology is unavailable or invalid')
    volume = common.Volume()
    if not math.isfinite(volume) or volume > 0:
        raise ValueError('independent conductor solids overlap')
    if volume != 0 or not proven_contact:
        raise ValueError('CAD zero-volume contact topology is unproved')
    return 'contact'


def serialized_axis_cylinder(top, radius, height, axis):
    """Project an emitted SIMION cylinder along its existing world axis."""
    try:
        import cadquery as cq
    except ImportError as error:
        raise RuntimeError('ambiguous conductor separation requires optional cad-step') from error
    _cad_precision_profile()
    if axis not in (0, 1, 2) or radius <= 0 or height <= 0:
        raise ValueError('invalid serialized cylinder')
    direction = tuple(-1 if index == axis else 0 for index in range(3))
    solid = cq.Solid.makeCylinder(radius, height, tuple(top), direction)
    if not solid.isValid() or not solid.Solids() or solid.Volume() <= 0:
        raise ValueError('invalid serialized CAD cylinder')
    return solid
