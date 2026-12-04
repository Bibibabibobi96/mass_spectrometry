"""Bounded neutral Assembly to legacy GEM; geometry only, never solve or Fly."""
from __future__ import annotations

import copy
import hashlib
import math
import re
from collections.abc import Mapping
from fractions import Fraction
from typing import Any

from msplatform.components.geometry_members import assembly_geometry_members
from msplatform.contracts.rigid_transform import RigidTransform
from msplatform.adapters.simion.gem_primitives import centered_box3d, cylinder_z, format_number, grounded_pa_face_lines


def _vector(value: Any, name: str) -> list[float]:
    if not isinstance(value, (list, tuple)) or len(value) != 3 or any(type(x) not in (int, float) or not math.isfinite(x) for x in value):
        raise ValueError(name + ' requires three finite numbers')
    return [float(x) for x in value]


def _record_rounding(values: list[float], rounding: list[dict[str, Any]]) -> None:
    for value in values:
        text = format_number(value)
        if float(text) != value:
            rounding.append({'input': value, 'serialized': text})


def _world_primitive(shape: Mapping[str, Any], transform: RigidTransform, rounding: list[dict[str, Any]]) -> tuple[str, list[float], list[float]]:
    kind = shape.get('kind'); rotation = transform.rotation
    if kind == 'rod':
        if set(shape) != {'kind', 'center_xy_mm', 'z_min_mm', 'z_max_mm', 'radius_mm'}:
            raise ValueError('GEM supports only canonical round rods')
        center_xy = shape['center_xy_mm']; low = shape['z_min_mm']; high = shape['z_max_mm']
        if (not isinstance(center_xy, (list, tuple)) or len(center_xy) != 2
                or any(type(value) not in (int, float) or not math.isfinite(value)
                       for value in (*center_xy, low, high)) or high <= low):
            raise ValueError('GEM round rod requires finite center and positive axial extent')
        shape = dict(kind='cylinder', center_mm=[*center_xy, (low + high) / 2],
                     radius_mm=shape['radius_mm'], height_mm=high - low)
        kind = 'cylinder'
    if any(sum(abs(x) for x in row) != 1 or any(x not in (-1, 0, 1) for x in row) for row in rotation):
        raise ValueError('GEM pose requires a signed axis-permutation rotation')
    if kind == 'extruded_yz_polygon':
        from msplatform.components.shape_query import _canonical_polygon
        from msplatform.adapters.simion.mr_geometry import _extrude_polygon_bands, _polygon_bands
        if set(shape) != {'kind', 'x', 'polygon_yz_mm'}:
            raise ValueError('GEM extruded polygon requires the canonical fields')
        bounds, vertices = _canonical_polygon(shape)
        if abs(rotation[0][0]) != 1:
            raise ValueError('GEM extruded yz polygon requires its x axis to remain world x')
        local_lo = [bounds[0], min(point[0] for point in vertices), min(point[1] for point in vertices)]
        local_hi = [bounds[1], max(point[0] for point in vertices), max(point[1] for point in vertices)]
        x = sorted(rotation[0][0] * value + transform.translation_mm[0] for value in shape['x'])
        polygon = [[sum(rotation[i][j] * point[j-1] for j in (1, 2))
                    + transform.translation_mm[i] for i in (1, 2)]
                   for point in shape['polygon_yz_mm']]
        lower = [min(rotation[i][j] * local_lo[j] + transform.translation_mm[i],
                     rotation[i][j] * local_hi[j] + transform.translation_mm[i])
                 for i in range(3) for j in range(3) if rotation[i][j]]
        upper = [max(rotation[i][j] * local_lo[j] + transform.translation_mm[i],
                     rotation[i][j] * local_hi[j] + transform.translation_mm[i])
                 for i in range(3) for j in range(3) if rotation[i][j]]
        _record_rounding(x + [value for point in polygon for value in point], rounding)
        bands = _polygon_bands(shape['polygon_yz_mm'])
        transformed_bands = [[[sum(rotation[i][j] * point[j-1] for j in (1, 2))
                               + transform.translation_mm[i] for i in (1, 2)]
                              for point in band] for band in bands]
        return ' '.join(term for band in transformed_bands
                        for term in _extrude_polygon_bands(x, band)), lower, upper
    if kind in {'ip_box', 'ip_cylinder_x'}:
        from msplatform.components.shape_query import shape_bounds
        from msplatform.adapters.simion.ip_geometry import _primitive
        local = {'shape': kind[3:], **{key: value for key, value in shape.items() if key != 'kind'}}
        local_lo, local_hi = shape_bounds(local)
        center = [(a+b)/2 for a,b in zip(local_lo,local_hi,strict=True)]
        size = [b-a for a,b in zip(local_lo,local_hi,strict=True)]
        if kind == 'ip_cylinder_x':
            center = [(local['x_min_mm']+local['x_max_mm'])/2,local['center_y_mm'],local['center_z_mm']]
            size = [local['x_max_mm']-local['x_min_mm'],2*local['radius_mm'],2*local['radius_mm']]
        if any(value <= 0 for value in size): raise ValueError('GEM physical primitive requires positive extents')
        world = [sum(rotation[i][j]*center[j] for j in range(3))+transform.translation_mm[i] for i in range(3)]
        span = [sum(abs(rotation[i][j])*size[j] for j in range(3)) for i in range(3)]
        lower=[];upper=[]
        for i in range(3):
            j=next(j for j in range(3) if rotation[i][j])
            endpoints=[rotation[i][j]*value+transform.translation_mm[i] for value in (local_lo[j],local_hi[j])]
            lower.append(min(endpoints));upper.append(max(endpoints))
        if kind == 'ip_box':
            _record_rounding(world+span, rounding)
            return _primitive(dict(shape='box',min_mm=lower,max_mm=upper)),lower,upper
        radius = local['radius_mm']; axis = next(i for i in range(3) if abs(rotation[i][0]) == 1)
        height = local_hi[0]-local_lo[0]
        if axis == 0:
            _record_rounding([lower[0],upper[0],world[1],world[2],radius], rounding)
            return _primitive(dict(shape='cylinder_x',x_min_mm=lower[0],x_max_mm=upper[0],
                center_y_mm=world[1],center_z_mm=world[2],radius_mm=radius)),lower,upper
        top = list(world); top[axis] += height/2
        _record_rounding(top+[radius,height], rounding)
        if axis == 2:
            return cylinder_z(top[0],top[1],top[2],radius,height),lower,upper
        primitive = ('locate(' + ','.join(format_number(v) for v in top) + ') { rotate_x(-90) { '
                     + cylinder_z(0.,0.,0.,radius,height) + ' } }')
        return primitive,lower,upper
    center = _vector(shape.get('center_mm'), 'primitive center')
    world = [sum(rotation[i][j]*center[j] for j in range(3))+transform.translation_mm[i] for i in range(3)]
    if kind == 'box':
        size = _vector(shape.get('size_mm'), 'box size')
        if any(x <= 0 for x in size): raise ValueError('GEM physical box requires positive extents')
        span = [sum(abs(rotation[i][j])*size[j] for j in range(3)) for i in range(3)]
        _record_rounding(world+span, rounding)
        return centered_box3d(*world, *span), [world[i]-span[i]/2 for i in range(3)], [world[i]+span[i]/2 for i in range(3)]
    if kind == 'cylinder':
        radius, height = shape.get('radius_mm'), shape.get('height_mm')
        if any(type(x) not in (int,float) or not math.isfinite(x) or x <= 0 for x in (radius,height)):
            raise ValueError('GEM physical cylinder requires positive finite radius and height')
        radius, height = float(radius), float(height)
        axis = next(i for i in range(3) if abs(rotation[i][2]) == 1)
        span = [2 * radius] * 3; span[axis] = height
        low = [world[i] - span[i] / 2 for i in range(3)]
        high = [world[i] + span[i] / 2 for i in range(3)]
        top = list(world); top[axis] += height / 2
        if axis == 2:
            _record_rounding([world[0], world[1], radius, height, top[2]], rounding)
            primitive = cylinder_z(top[0], top[1], top[2], radius, height)
        else:
            _record_rounding(top + [radius, height], rounding)
            rotate = 'rotate_y(90)' if axis == 0 else 'rotate_x(-90)'
            primitive = ('locate(' + ','.join(format_number(v) for v in top) + ') { '
                         + rotate + ' { ' + cylinder_z(0., 0., 0., radius, height) + ' } }')
        return primitive, low, high
    raise ValueError('unsupported GEM physical primitive: '+str(kind))


def _gem_shape(shape: Mapping[str, Any]) -> Mapping[str, Any]:
    """Express a positive-thickness annulus by the existing exact cylinder CSG."""
    if shape.get('kind') != 'annulus':
        return shape
    if set(shape) != {'kind', 'center_xy_mm', 'z_min_mm', 'z_max_mm', 'inner_radius_mm', 'outer_radius_mm'}:
        raise ValueError('GEM annulus requires canonical fields')
    xy = shape['center_xy_mm']
    if not isinstance(xy, (list, tuple)) or len(xy) != 2:
        raise ValueError('GEM annulus requires a finite center')
    values = [*xy, shape['z_min_mm'], shape['z_max_mm'], shape['inner_radius_mm'], shape['outer_radius_mm']]
    if (any(type(v) not in (int, float) or not math.isfinite(v) for v in values)
            or values[3] <= values[2] or not 0 <= values[4] < values[5]):
        raise ValueError('GEM annulus requires positive thickness and ordered radii')
    outer = dict(kind='cylinder', center_mm=[*xy, (values[2] + values[3]) / 2],
                 radius_mm=values[5], height_mm=values[3] - values[2])
    if values[4] == 0:
        return outer
    return dict(kind='difference', base=outer, tools=[dict(outer, radius_mm=values[4])])


def _open_flush_box_tools(shape, transform, pitch, extensions):
    """Continue a box cutter outside a flush base face, never into new base volume.

    GEM notin boundary rasterization can leave a cap at a coincident end face.
    One local PA pitch of outward continuation removes that ambiguity. This is
    only a numerical representation of the same box difference inside its base.
    No tolerance is used to infer flush faces; near-flush walls stay physical.
    Official syntax: https://simion.com/info/gem_geometry_file.html#within-and-notin
    """
    if shape.get('kind') == 'union':
        result = copy.deepcopy(shape)
        for index, part in enumerate(shape['parts']):
            rows = []
            result['parts'][index] = _open_flush_box_tools(part, transform, pitch, rows)
            extensions.extend(dict(row, union_part_index=index) for row in rows)
        return result
    if shape.get('kind') != 'difference' or shape.get('base', {}).get('kind') != 'box':
        return shape
    base = shape['base']
    result = copy.deepcopy(shape)
    for index, tool in enumerate(shape['tools']):
        if tool.get('kind') != 'box':
            continue
        center = _vector(tool['center_mm'], 'cutter center')
        size = _vector(tool['size_mm'], 'cutter size')
        base_center = _vector(base['center_mm'], 'base center')
        base_size = _vector(base['size_mm'], 'base size')
        for axis in range(3):
            # Both original end planes are evaluated before modifying the tool.
            low = Fraction(center[axis]) - Fraction(size[axis])/2
            high = Fraction(center[axis]) + Fraction(size[axis])/2
            base_low = Fraction(base_center[axis]) - Fraction(base_size[axis])/2
            base_high = Fraction(base_center[axis]) + Fraction(base_size[axis])/2
            if not all(abs(center[j]-base_center[j]) < (size[j]+base_size[j])/2
                       for j in range(3) if j != axis):
                continue
            world_axis = next(i for i in range(3) if transform.rotation[i][axis])
            step = pitch[world_axis]
            new_low = low - Fraction(step) if low == base_low else low
            new_high = high + Fraction(step) if high == base_high else high
            if (new_low, new_high) == (low, high):
                continue
            if not new_low <= low < high <= new_high:
                raise ValueError('local flush cutter continuation is not outward')
            result['tools'][index]['center_mm'][axis] = float((new_low + new_high)/2)
            result['tools'][index]['size_mm'][axis] = float(new_high - new_low)
            extensions.append(dict(tool_index=index, local_axis=axis, world_axis=world_axis,
                original_interval_mm=[float(low), float(high)],
                projected_interval_mm=[float(new_low), float(new_high)],
                local_pitch_mm=step))
    return result


def _pieces(shape: Mapping[str, Any], transform: RigidTransform, rounding: list[dict[str, Any]]) -> list[tuple[str,list[str],list[float],list[float]]]:
    if not isinstance(shape,Mapping): raise ValueError('GEM member shape must be a mapping')
    shape = _gem_shape(shape)
    kind=shape.get('kind')
    if kind=='union':
        parts=shape.get('parts')
        if not isinstance(parts,(list,tuple)) or not parts: raise ValueError('GEM union requires nonempty parts')
        return [piece for part in parts for piece in _pieces(part,transform,rounding)]
    if kind=='difference':
        base=shape.get('base');tools=shape.get('tools')
        if not isinstance(base,Mapping) or not isinstance(tools,(list,tuple)) or not tools:
            raise ValueError('GEM difference requires a base and tools')
        def flatten_tool(tool):
            if not isinstance(tool,Mapping): raise ValueError('GEM difference tool must be a shape')
            tool = _gem_shape(tool)
            if tool.get('kind')=='union':
                parts=tool.get('parts')
                if not isinstance(parts,(list,tuple)) or not parts: raise ValueError('GEM union requires nonempty parts')
                return [term for part in parts for term in flatten_tool(part)]
            if tool.get('kind')=='difference': raise ValueError('nested difference tool is not supported by GEM')
            return [_world_primitive(tool,transform,rounding)[0]]
        cuts=[term for tool in tools for term in flatten_tool(tool)]
        pieces=_pieces(base,transform,rounding)
        return [(primitive,prior+cuts,lo,hi) for primitive,prior,lo,hi in pieces]
    primitive,lo,hi=_world_primitive(shape,transform,rounding)
    return [(primitive,[],lo,hi)]


def _serialized_primitive_bounds(primitive, *, exact=False):
    """Conservative bounds decoded from the renderer's exact emitted primitives."""
    num=r'[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?'
    def bounds(values):
        if exact:
            return ([v[0] for v in values], [v[1] for v in values])
        return ([math.nextafter(float(v[0]),-math.inf) for v in values],
                [math.nextafter(float(v[1]),math.inf) for v in values])
    box=re.fullmatch(r'centered_box3D\(([^()]*)\)',primitive)
    if box:
        values=[Fraction(x) for x in box.group(1).split(',')]
        if len(values)!=6:raise ValueError('unrecognized serialized box')
        return bounds([(values[i]-values[i+3]/2,values[i]+values[i+3]/2) for i in range(3)])
    polygon=re.compile(r'extrude_yz\(('+num+r'),('+num+r')\) \{ polyline\(([^()]*)\) \}')
    matches=list(polygon.finditer(primitive))
    if matches and not polygon.sub('',primitive).strip():
        spans=[]
        for match in matches:
            x=[Fraction(match.group(1)),Fraction(match.group(2))]
            coords=[Fraction(v) for v in match.group(3).split(',')]
            if len(coords)<6 or len(coords)%2:raise ValueError('unrecognized serialized polygon')
            spans.append(((min(x),max(x)),(min(coords[::2]),max(coords[::2])),(min(coords[1::2]),max(coords[1::2]))))
        return bounds([(min(x[i][0] for x in spans),max(x[i][1] for x in spans)) for i in range(3)])
    locate=re.match(r'locate\(('+num+r'),('+num+r'),('+num+r')(,1,90)?\) \{ ',primitive)
    cylinder=re.search(r'cylinder\(0,0,0,('+num+r'),,('+num+r')\)',primitive)
    if locate and cylinder:
        rest=primitive[locate.end():]
        if locate.group(4): axis=0
        elif rest.startswith('rotate_y(90) { '):axis=0
        elif rest.startswith('rotate_x(-90) { '):axis=1
        else:axis=2
        # The accepted forms are exactly those emitted by _world_primitive.
        prefix=('rotate_y(90) { ' if axis==0 and not locate.group(4) else
                'rotate_x(-90) { ' if axis==1 else '')
        body='cylinder(0,0,0,'+cylinder.group(1)+',,'+cylinder.group(2)+')'
        expected=prefix+'locate(0,0,0) { '+body+' } } }' if prefix else body+' }'
        if rest!=expected:raise ValueError('unrecognized serialized cylinder')
        center=[Fraction(locate.group(i)) for i in (1,2,3)];radius=Fraction(cylinder.group(1));height=Fraction(cylinder.group(2))
        spans=[(center[i]-radius,center[i]+radius) for i in range(3)]
        spans[axis]=(center[axis]-height,center[axis])
        return bounds(spans)
    raise ValueError('unsupported serialized GEM primitive bounds')


def _serialized_polygon_member(member):
    """Reconstruct only the existing serialized polygon-band CSG in world coordinates."""
    from msplatform.adapters.simion.mr_geometry import _polygon_bands
    transform=RigidTransform.from_contract(member['transform']);rotation=transform.rotation
    def number(value): return float(format_number(value))
    def convert(shape):
        shape = _gem_shape(shape)
        kind=shape.get('kind')
        if kind=='union': return dict(kind='union',parts=[convert(x) for x in shape['parts']])
        if kind=='difference':return dict(kind='difference',base=convert(shape['base']),tools=[convert(x) for x in shape['tools']])
        if kind=='ip_box':
            primitive,_,_=_world_primitive(shape,transform,[])
            matched=re.fullmatch(r'centered_box3D\(([^()]*)\)',primitive)
            if not matched:raise ValueError('unrecognized serialized IP box')
            values=[float(v) for v in matched.group(1).split(',')]
            return dict(kind='box',center_mm=values[:3],size_mm=values[3:])
        if kind=='box':
            center=_vector(shape.get('center_mm'),'box center'); size=_vector(shape.get('size_mm'),'box size')
            if any(value<=0 for value in size):raise ValueError('serialized physical box requires positive extents')
            world=[sum(rotation[i][j]*center[j] for j in range(3))+transform.translation_mm[i] for i in range(3)]
            span=[sum(abs(rotation[i][j])*size[j] for j in range(3)) for i in range(3)]
            return dict(kind='box',center_mm=[number(v) for v in world],size_mm=[number(v) for v in span])
        if kind!='extruded_yz_polygon':raise ValueError('rounded CAD proof lacks supported serialized primitive')
        if abs(rotation[0][0]) != 1:raise ValueError('serialized polygon requires world-x extrusion')
        x=sorted(number(rotation[0][0]*v+transform.translation_mm[0]) for v in shape['x'])
        def world(q):return [sum(rotation[i][j]*q[j-1] for j in (1,2))+transform.translation_mm[i] for i in (1,2)]
        bands=[dict(kind='extruded_yz_polygon',x=x,polygon_yz_mm=[[number(v) for v in q] for q in second])
               for band in _polygon_bands(shape['polygon_yz_mm'])
               for second in _polygon_bands([world(q) for q in band])]
        return bands[0] if len(bands)==1 else dict(kind='union',parts=bands)
    identity=dict(schema_version=1,role='rigid_transform',from_frame_id='world',to_frame_id='world',
                  rotation=[[1,0,0],[0,1,0],[0,0,1]],translation_mm=[0,0,0])
    return dict(shape=convert(member['shape']),transform=identity)


def _serialized_member_solid(member):
    """Build the exact emitted CSG forms using the shared optional CAD adapter."""
    from msplatform.adapters.cadquery.geometry import placed_physical_solid, serialized_axis_cylinder
    transform=RigidTransform.from_contract(member['transform'])
    def convert(shape):
        shape = _gem_shape(shape)
        kind=shape.get('kind')
        if kind=='union':
            parts=[convert(part) for part in shape['parts']]
            result=parts[0]
            for part in parts[1:]:result=result.fuse(part)
            return result
        if kind=='difference':
            result=convert(shape['base'])
            for tool in shape['tools']:result=result.cut(convert(tool))
            return result
        if kind in {'cylinder','ip_cylinder_x','rod'}:
            primitive,_,_=_world_primitive(shape,transform,[])
            lo,hi=_serialized_primitive_bounds(primitive,exact=True)
            axis=0 if ',1,90)' in primitive or 'rotate_y(90)' in primitive else 1 if 'rotate_x(-90)' in primitive else 2
            radius_match=re.search(r'cylinder\(0,0,0,([^,]+),,([^()]+)\)',primitive)
            if not radius_match:raise ValueError('unrecognized serialized cylinder')
            top=[float((lo[i]+hi[i])/2) for i in range(3)];top[axis]=float(hi[axis])
            return serialized_axis_cylinder(top,float(Fraction(radius_match.group(1))),
                                            float(Fraction(radius_match.group(2))),axis)
        return placed_physical_solid(_serialized_polygon_member(dict(shape=shape,transform=member['transform'])))
    solid=convert(member['shape'])
    if not solid.isValid() or not solid.Solids() or solid.Volume()<=0:
        raise ValueError('invalid serialized CAD physical member')
    return solid


def _polygon_contact_proof(first, second):
    """Prove a shared uncut polygon edge remains separating after GEM serialization."""
    from msplatform.adapters.simion.mr_geometry import _polygon_bands
    from msplatform.components.shape_query import shape_relation
    if first['transform'] != second['transform']:
        return False
    transform = RigidTransform.from_contract(first['transform'])
    rotation = transform.rotation
    if abs(rotation[0][0]) != 1:
        return False
    bases = []
    for member in (first, second):
        shape = member['shape']
        base = shape.get('base') if shape.get('kind') == 'difference' else shape
        if base.get('kind') != 'extruded_yz_polygon':
            return False
        tools = shape.get('tools', []) if shape.get('kind') == 'difference' else []
        if any(tool.get('kind') != 'extruded_yz_polygon' for tool in tools):
            return False
        bases.append((base, tools, shape))
    if bases[0][0]['x'] != bases[1][0]['x']:
        return False
    x = bases[0][0]['x'][0]
    world_x = rotation[0][0]*x + transform.translation_mm[0]
    serialized_x = Fraction(format_number(world_x))
    for _, tools, _ in bases:
        for tool in tools:
            bounds = [Fraction(format_number(rotation[0][0]*v+transform.translation_mm[0])) for v in tool['x']]
            if min(bounds) <= serialized_x <= max(bounds):
                return False
    p1, p2 = (base['polygon_yz_mm'] for base, _, _ in bases)
    def rational(point, serialize):
        return tuple(Fraction(format_number(v)) if serialize else Fraction.from_float(float(v)) for v in point)
    def world(point):
        return [sum(rotation[i][j]*point[j-1] for j in (1,2))+transform.translation_mm[i] for i in (1,2)]
    def sides(edge, points):
        (a,b)=edge
        return [(b[0]-a[0])*(q[1]-a[1])-(b[1]-a[1])*(q[0]-a[0]) for q in points]
    for i, a in enumerate(p1):
        b = p1[(i+1)%len(p1)]
        if not any((a == p2[j] and b == p2[(j+1)%len(p2)]) or
                   (b == p2[j] and a == p2[(j+1)%len(p2)]) for j in range(len(p2))):
            continue
        point=[x,*a]
        if any(shape_relation(shape,point) != 'boundary' or
               any(shape_relation(tool,point) != 'outside' for tool in tools)
               for _,tools,shape in bases):
            continue
        edge=(rational(a,False),rational(b,False))
        first_side=sides(edge,[rational(q,False) for q in p1]);second_side=sides(edge,[rational(q,False) for q in p2])
        def opposite(left,right):
            return ((all(v>=0 for v in left) and any(v>0 for v in left) and all(v<=0 for v in right) and any(v<0 for v in right)) or
                    (all(v<=0 for v in left) and any(v<0 for v in left) and all(v>=0 for v in right) and any(v>0 for v in right)))
        if not opposite(first_side,second_side):
            continue
        edge=(rational(world(a),True),rational(world(b),True))
        band_points=[[rational(world(q),True) for band in _polygon_bands(poly) for q in band] for poly in (p1,p2)]
        if opposite(sides(edge,band_points[0]),sides(edge,band_points[1])):
            return True
    return False


def _box_face_contact_proof(first, second):
    """Prove a positive-area common boundary of two axis-aligned box differences."""
    if first['transform'] != second['transform']:
        return False
    transform = RigidTransform.from_contract(first['transform'])
    if any(sorted(abs(value) for value in row) != [0, 0, 1] for row in transform.rotation):
        return False

    def boxes(member, *, serialized):
        shape = _gem_shape(member['shape'])
        if shape['kind'] == 'difference':
            parts = [shape['base'], *shape['tools']]
        else:
            parts = [shape]
        if any(part.get('kind') != 'box' for part in parts):
            return None
        bounds = []
        for part in parts:
            if serialized:
                primitive, _, _ = _world_primitive(part, transform, [])
                low, high = _serialized_primitive_bounds(primitive, exact=True)
                bounds.append(tuple(zip(low, high, strict=True)))
            else:
                center = _vector(part['center_mm'], 'box center')
                size = _vector(part['size_mm'], 'box size')
                bounds.append(tuple((Fraction(c)-Fraction(w)/2, Fraction(c)+Fraction(w)/2)
                                    for c,w in zip(center, size, strict=True)))
        return bounds

    def exposed_plane(left, right):
        if left is None or right is None:
            return False
        if any(lo >= hi for box in (*left, *right) for lo, hi in box):
            return False
        overlap = [(max(a, c), min(b, d)) for (a,b),(c,d) in zip(left[0], right[0], strict=True)]
        fixed = [axis for axis,(lo,hi) in enumerate(overlap) if lo == hi]
        if len(fixed) != 1 or any(lo > hi for lo,hi in overlap):
            return False
        normal = fixed[0]
        plane = overlap[normal][0]
        u,v = [axis for axis in range(3) if axis != normal]
        tools = [box for box in (*left[1:], *right[1:]) if box[normal][0] <= plane <= box[normal][1]]
        def partition(axis):
            lo,hi = overlap[axis]
            cuts = sorted({lo, hi, *(edge for box in tools for edge in box[axis] if lo < edge < hi)})
            return [(a+b)/2 for a,b in zip(cuts, cuts[1:])]
        # The cuts partition the face into exact cells.  One open cell outside
        # every tool proves it survives the union of both cuts, without tolerance.
        return any(not any(box[u][0] <= a <= box[u][1] and box[v][0] <= b <= box[v][1]
                           for box in tools) for a in partition(u) for b in partition(v))

    return all(exposed_plane(boxes(first, serialized=serialized), boxes(second, serialized=serialized))
               for serialized in (False, True))


def _canonical_contact_proof(first, second):
    return _polygon_contact_proof(first, second) or _box_face_contact_proof(first, second)


def render_assembly_gem(assembly: Mapping[str, Any], *, domain: Mapping[str, Any], pitch_mm: float,
                        boundary: str) -> dict[str, Any]:
    """Render the actual source-validated provider members."""
    members = assembly_geometry_members(assembly)
    return _render_assembly_members_gem(assembly, members, domain=domain, pitch_mm=pitch_mm, boundary=boundary)


def _sheet_bounds(member: Mapping[str, Any]) -> tuple[int, list[float], list[float], dict[str, Any]]:
    """Resolve only axis-aligned rectangular sheets and filled circular sheets."""
    shape = member['shape']
    pose = RigidTransform.from_contract(member['transform'])
    if any(any(value not in (-1, 0, 1) for value in row) or sum(abs(v) for v in row) != 1
           for row in pose.rotation):
        raise ValueError('background sheet requires a signed axis-permutation pose')
    if shape.get('kind') == 'box' and set(shape) == {'kind', 'center_mm', 'size_mm'}:
        center = _vector(shape['center_mm'], 'sheet center')
        size = _vector(shape['size_mm'], 'sheet size')
        if size.count(0) != 1 or any(v < 0 for v in size):
            raise ValueError('background rectangle requires exactly one zero extent')
        local_axis = size.index(0)
        extent = [v / 2 for v in size]
        predicate = dict(kind='rectangle')
    elif shape.get('kind') == 'annulus' and set(shape) == {
            'kind', 'center_xy_mm', 'z_min_mm', 'z_max_mm', 'inner_radius_mm', 'outer_radius_mm'}:
        xy = shape['center_xy_mm']
        if not isinstance(xy, (list, tuple)) or len(xy) != 2:
            raise ValueError('background disk requires a finite center')
        center = _vector([*xy, shape['z_min_mm']], 'disk center')
        values = [shape['z_max_mm'], shape['inner_radius_mm'], shape['outer_radius_mm']]
        if (any(type(v) not in (int, float) or not math.isfinite(v) for v in values)
                or values[0] != center[2] or values[1] != 0 or values[2] <= 0):
            raise ValueError('background disk requires zero thickness and zero inner radius')
        local_axis = 2
        extent = [values[2], values[2], 0]
        predicate = dict(kind='disk', radius_mm=values[2])
    else:
        raise ValueError('unsupported background ideal sheet shape')
    axis = next(i for i in range(3) if pose.rotation[i][local_axis])
    world = [sum(pose.rotation[i][j] * center[j] for j in range(3)) + pose.translation_mm[i]
             for i in range(3)]
    span = [sum(abs(pose.rotation[i][j]) * extent[j] for j in range(3)) for i in range(3)]
    if predicate['kind'] == 'disk':
        predicate['center_mm'] = world
    return axis, [world[i] - span[i] for i in range(3)], [world[i] + span[i] for i in range(3)], predicate


def render_assembly_background_gem(assembly: Mapping[str, Any], *, domain: Mapping[str, Any],
                                   pitch_mm: float | list[float], boundary: str,
                                   ideal_surface_rows: list[dict[str, Any]],
                                   group_static_voltages: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Prepare field-only GEM solids and explicitly selected single-row sheet nodes.

    Row selection is a numerical approximation, never physical collision geometry.
    An explicit [dx, dy, dz] pitch is supported here only; collision geometry
    retains its scalar-grid contract. SIMION pa_define supplies all three pitches.
    The native caller inserts the returned nodes with SIMION's point API and must
    independently reject conflicts with existing electrode nodes before insertion.
    Static voltages must be resolved from the bound physical drive, not selected
    by numerical options; their overlap permission applies only to those actual
    workpoint fields, never to independently driven unit response bases.
    """
    return _render_field_members_gem(assembly, assembly_geometry_members(assembly), domain=domain,
        pitch_mm=pitch_mm, boundary=boundary, ideal_surface_rows=ideal_surface_rows,
        group_static_voltages=group_static_voltages)


def _render_field_members_gem(assembly, members, *, domain, pitch_mm, boundary,
                              ideal_surface_rows, group_static_voltages, local_dimensions=None):
    sheets = {(m['instance_id'], m['member_id']): m for m in members
              if m['representation_role'] == 'ideal_surface'}
    if not isinstance(ideal_surface_rows, list) or not ideal_surface_rows:
        raise ValueError('explicit nonempty background sheet row selection required')
    selected = {}
    for row in ideal_surface_rows:
        if not isinstance(row, Mapping) or set(row) != {'instance_id', 'member_id', 'row_index'}:
            raise ValueError('background row requires only member identity and row_index')
        if any(not isinstance(row[k], str) or not row[k] for k in ('instance_id', 'member_id')):
            raise ValueError('background row requires explicit member identity')
        key = (row['instance_id'], row['member_id'])
        if key in selected or type(row['row_index']) is not int:
            raise ValueError('duplicate background sheet or noninteger row_index')
        selected[key] = row['row_index']
    if set(selected) != set(sheets):
        raise ValueError('background row selection must cover every physical ideal sheet exactly')
    keys = {(m['instance_id'], m['electrode_group_id']) for m in members}
    static = {}
    for row in (() if group_static_voltages is None else group_static_voltages):
        if not isinstance(row, Mapping) or set(row) != {'instance_id', 'electrode_group_id', 'voltage_v'}:
            raise ValueError('static group proof requires identity and voltage_v')
        key = (row['instance_id'], row['electrode_group_id'])
        voltage = row['voltage_v']
        if key not in keys or key in static or type(voltage) not in (int, float) or not math.isfinite(voltage):
            raise ValueError('static group proof must be unique, known and finite')
        static[key] = float(voltage)
    solids = tuple(m for m in members if m['representation_role'] == 'physical_solid')
    result = _render_assembly_members_gem(assembly, solids, domain=domain, pitch_mm=pitch_mm,
                                          boundary=boundary, electrode_keys=keys, static_voltages=static,
                                          allow_axis_pitch=True, local_dimensions=local_dimensions)
    native = {(r['instance_id'], r['electrode_group_id']): r['native_id'] for r in result['electrode_mapping']}
    pitch = result['pitch_mm'] if isinstance(result['pitch_mm'], list) else [result['pitch_mm']] * 3
    origin = _vector(domain['minimum_mm'], 'domain minimum')
    maximum = _vector(domain['maximum_mm'], 'domain maximum')
    projections = []
    for key, member in sheets.items():
        axis, lower, upper, predicate = _sheet_bounds(member)
        if any(lower[i] <= origin[i] or upper[i] >= maximum[i] for i in range(3)):
            raise ValueError('background physical sheet must be strictly inside domain')
        index = selected[key]
        if not 0 < index < result['dimensions'][axis] - 1:
            raise ValueError('background sheet row must be inside domain')
        projected = origin[axis] + index * pitch[axis]
        if local_dimensions is not None and projected != lower[axis]:
            raise ValueError('local physical sheet must align exactly with its original grid row')
        # A caller chooses the row; it may not move the field surrogate by more
        # than half a cell or silently substitute another physical sheet.
        if abs(projected - lower[axis]) > pitch[axis] / 2:
            raise ValueError('background sheet row is not a nearest numerical row')
        start = [math.ceil((lower[i] - origin[i]) / pitch[i]) for i in range(3)]
        end = [math.floor((upper[i] - origin[i]) / pitch[i]) for i in range(3)]
        start[axis] = end[axis] = index
        transverse = [i for i in range(3) if i != axis]
        if any(start[i] > end[i] for i in transverse):
            raise ValueError('background sheet has no transverse grid nodes')
        count = 0
        for first in range(start[transverse[0]], end[transverse[0]] + 1):
            for second in range(start[transverse[1]], end[transverse[1]] + 1):
                if predicate['kind'] == 'rectangle' or sum(
                        (origin[i] + node * pitch[i] - predicate['center_mm'][i]) ** 2
                        for i, node in zip(transverse, (first, second), strict=True)) <= predicate['radius_mm'] ** 2:
                    count += 1
        if not count:
            raise ValueError('background sheet has no included grid nodes')
        projections.append(dict(instance_id=key[0], member_id=key[1],
            electrode_group_id=member['electrode_group_id'], native_id=native[(key[0], member['electrode_group_id'])],
            axis=axis, row_index=index, world_coordinate_mm=lower[axis], projected_coordinate_mm=projected,
            minimum_mm=lower, maximum_mm=upper, gu_start=start, gu_end=end, node_count=count,
            inclusion=predicate, physical_member=copy.deepcopy(member)))
    result.update(role='neutral_assembly_background_field_geometry',
                  physical_members=copy.deepcopy(members), ideal_surface_projection=projections,
                  group_static_voltages=[dict(instance_id=k[0],electrode_group_id=k[1],voltage_v=v)
                                         for k,v in sorted(static.items())],
                  scope='field_geometry_only_not_collision_authority_or_native_qualification')
    return result


def render_assembly_local_gem(assembly: Mapping[str, Any], *, domain: Mapping[str, Any],
                            pitch_mm: list[float], dimensions: list[int],
                            active_window: Mapping[str, Any], ideal_surface_rows: list[dict[str, Any]],
                            group_static_voltages: list[dict[str, Any]]) -> dict[str, Any]:
    """Prepare one bounded, field-only Assembly patch with original physical sheets.

    All intersecting source solids (including other component instances) retain
    their original CSG. Only their numerical PA extent is clipped. The active
    window is distinct from the artificial solve faces and strictly interior.
    This pure projection does not qualify GEM clipping, fields or collisions.
    """
    if not isinstance(domain, Mapping) or set(domain) != {'frame_id', 'minimum_mm', 'maximum_mm'}:
        raise ValueError('local solve domain requires explicit frame and bounds')
    lo = _vector(domain['minimum_mm'], 'local domain minimum')
    hi = _vector(domain['maximum_mm'], 'local domain maximum')
    pitch = _vector(pitch_mm, 'local pitch')
    if (not isinstance(dimensions, list) or len(dimensions) != 3
            or any(type(n) is not int or n < 3 for n in dimensions)
            or any(p <= 0 for p in pitch)
            or any(lo[i] + (dimensions[i] - 1) * pitch[i] != hi[i] for i in range(3))):
        raise ValueError('local dimensions must reconstruct each bound exactly in binary64')
    if (not isinstance(active_window, Mapping)
            or set(active_window) != {'frame_id', 'minimum_mm', 'maximum_mm'}
            or active_window['frame_id'] != domain['frame_id']):
        raise ValueError('local active window requires the solve frame and explicit bounds')
    active_lo = _vector(active_window['minimum_mm'], 'active window minimum')
    active_hi = _vector(active_window['maximum_mm'], 'active window maximum')
    if any(not lo[i] < active_lo[i] < active_hi[i] < hi[i] for i in range(3)):
        raise ValueError('local active window must be strictly inside the solve domain')
    members = assembly_geometry_members(assembly)
    selected, inventory = [], []
    for member in members:
        if member['representation_role'] == 'ideal_surface':
            _, lower, upper, _ = _sheet_bounds(member)
        elif member['representation_role'] == 'physical_solid':
            pieces = _pieces(member['shape'], RigidTransform.from_contract(member['transform']), [])
            lower = [min(piece[2][i] for piece in pieces) for i in range(3)]
            upper = [max(piece[3][i] for piece in pieces) for i in range(3)]
        else:
            raise ValueError('unsupported local geometry representation')
        intersects = all(lower[i] <= hi[i] and upper[i] >= lo[i] for i in range(3))
        clipped = intersects and any(lower[i] <= lo[i] or upper[i] >= hi[i] for i in range(3))
        inventory.append(dict(instance_id=member['instance_id'], member_id=member['member_id'],
            conservative_bounds_mm=[lower, upper], selected=intersects, technical_clipping=clipped))
        if intersects:
            selected.append(member)
    keys = {(m['instance_id'], m['electrode_group_id']) for m in selected}
    all_keys = {(m['instance_id'], m['electrode_group_id']) for m in members}
    seen = set()
    for row in group_static_voltages:
        if not isinstance(row, Mapping) or set(row) != {'instance_id', 'electrode_group_id', 'voltage_v'}:
            raise ValueError('local static group proof requires identity and voltage_v')
        key = (row['instance_id'], row['electrode_group_id'])
        value = row['voltage_v']
        if (key not in all_keys or key in seen or type(value) not in (int, float)
                or not math.isfinite(value)):
            raise ValueError('local static voltage identity is unknown or duplicated')
        seen.add(key)
    rendered = _render_field_members_gem(assembly, tuple(selected), domain=domain, pitch_mm=pitch,
        boundary='native_zero_neumann', ideal_surface_rows=ideal_surface_rows,
        group_static_voltages=[r for r in group_static_voltages
                              if (r['instance_id'], r['electrode_group_id']) in keys],
        local_dimensions=dimensions)
    rendered.update(role='neutral_assembly_local_field_geometry',
        active_window=copy.deepcopy(dict(active_window)), source_member_inventory=inventory,
        physical_members=copy.deepcopy(members),
        technical_clipping='original_csg_intersected_by_numerical_pa_extent',
        scope='local_field_geometry_only_not_collision_authority_or_native_qualification')
    return rendered


def _render_assembly_members_gem(assembly: Mapping[str, Any], members, *, domain: Mapping[str, Any],
                                 pitch_mm: float | list[float], boundary: str, electrode_keys=None,
                                 static_voltages=None, allow_axis_pitch=False, local_dimensions=None) -> dict[str, Any]:
    """Render a source-validated neutral Assembly, without a native process.

    Only signed-permutation boxes and cylinders are admitted. Distinct
    conductor AABBs must be strictly separated; ambiguous overlap is refused.
    """
    if not isinstance(domain,Mapping) or set(domain)!={'frame_id','minimum_mm','maximum_mm'}:
        raise ValueError('explicit GEM world domain requires minimum_mm and maximum_mm')
    if not isinstance(assembly,Mapping) or domain['frame_id'] != assembly.get('composition_plan',{}).get('composition',{}).get('assembly_frame_id'):
        raise ValueError('GEM world domain frame differs from Assembly')
    lo=_vector(domain['minimum_mm'],'domain minimum'); hi=_vector(domain['maximum_mm'],'domain maximum')
    if allow_axis_pitch and isinstance(pitch_mm, list):
        pitch = _vector(pitch_mm, 'GEM axis pitch')
        if any(value <= 0 for value in pitch):
            raise ValueError('GEM axis pitch must be positive and finite')
    else:
        if type(pitch_mm) not in (int,float) or not math.isfinite(pitch_mm) or pitch_mm <= 0:
            raise ValueError('GEM pitch must be positive and finite')
        pitch = [float(pitch_mm)] * 3
    if boundary not in {'grounded_faces','native_zero_neumann'}: raise ValueError('explicit GEM boundary policy unsupported')
    counts=[]
    if local_dimensions is not None:
        counts = list(local_dimensions)
    else:
        for left,right,step in zip(lo,hi,pitch,strict=True):
            cells=(Fraction(str(right))-Fraction(str(left)))/Fraction(str(step))
            if cells.denominator!=1 or cells<2: raise ValueError('GEM domain must have at least three grid nodes and exact pitch alignment')
            counts.append(int(cells)+1)
    rounding: list[dict[str, Any]] = []
    _record_rounding(lo+hi+[-x for x in lo]+pitch, rounding)
    represented_origin=[-Fraction(format_number(-value)) for value in lo]
    represented_pitch=[Fraction(format_number(step)) for step in pitch]
    represented_max=[represented_origin[i]+(counts[i]-1)*represented_pitch[i] for i in range(3)]

    if not members: raise ValueError('GEM requires at least one physical member')
    cutter_extensions=[]
    groups={};witness=[];all_boxes=[];solids={};serialized_solids={};pair_results={};contacts=set();overlaps=[]
    for member_index,member in enumerate(members):
        if member['representation_role']!='physical_solid': raise ValueError('unsupported GEM representation: '+str(member['representation_role']))
        key=(member['instance_id'],member['electrode_group_id'])
        if any(not isinstance(x,str) or not x for x in key): raise ValueError('GEM physical member requires an explicit electrode group')
        transform=RigidTransform.from_contract(member['transform']);member_rounding=[]
        shape = member['shape']
        extensions = []
        if local_dimensions is not None:
            shape = _open_flush_box_tools(shape, transform, pitch, extensions)
            if extensions:
                cutter_extensions.append(dict(instance_id=key[0], member_id=member['member_id'],
                                              extensions=extensions, projected_shape=copy.deepcopy(shape)))
        pieces=_pieces(shape,transform,member_rounding);rounding.extend(member_rounding)
        for primitive,cuts,lower,upper in pieces:
            if local_dimensions is None and any(lower[i]<=lo[i] or upper[i]>=hi[i] for i in range(3)):
                raise ValueError('GEM physical member is not strictly inside the world domain')
            exact_lower,exact_upper=_serialized_primitive_bounds(primitive,exact=True)
            if local_dimensions is None and any(exact_lower[i]<=represented_origin[i] or exact_upper[i]>=represented_max[i] for i in range(3)):
                raise ValueError('serialized GEM physical member is not strictly inside the world domain')
            represented_lower=[math.nextafter(float(value),-math.inf) for value in exact_lower]
            represented_upper=[math.nextafter(float(value),math.inf) for value in exact_upper]
            for previous,previous_index,pl,pu,previous_rounding,rpl,rpu in all_boxes:
                source_overlap=all(lower[i]<=pu[i] and pl[i]<=upper[i] for i in range(3))
                represented_overlap=all(represented_lower[i]<=rpu[i] and rpl[i]<=represented_upper[i] for i in range(3))
                if previous!=key and (source_overlap or represented_overlap):
                    pair=(previous_index,member_index)
                    if pair not in pair_results:
                        proven_contact = _canonical_contact_proof(members[previous_index],member)
                        from msplatform.adapters.cadquery.geometry import placed_physical_solid, classify_solid_pair
                        for index in pair:
                            if index not in solids: solids[index]=placed_physical_solid(members[index])
                        try:
                            pair_results[pair]=classify_solid_pair(solids[previous_index],solids[member_index],
                                                                   proven_contact=proven_contact)
                        except ValueError as exc:
                            if (str(exc) != 'independent conductor solids overlap' or not static_voltages
                                    or previous not in static_voltages or key not in static_voltages
                                    or static_voltages[previous] != static_voltages[key]
                                    or (local_dimensions is not None and static_voltages[key] != 0)):
                                raise ValueError(f'{exc}: {members[previous_index]["instance_id"]}/{members[previous_index]["member_id"]}'
                                                 f' and {member["instance_id"]}/{member["member_id"]}') from exc
                            volume = solids[previous_index].intersect(solids[member_index]).Volume()
                            if not math.isfinite(volume) or volume <= 0:
                                raise ValueError('same-voltage overlap requires proven finite positive volume') from exc
                            pair_results[pair] = 'same_static_voltage_overlap'
                            overlaps.append(dict(first=dict(instance_id=previous[0],member_id=members[previous_index]['member_id'],electrode_group_id=previous[1]),
                                                 second=dict(instance_id=key[0],member_id=member['member_id'],electrode_group_id=key[1]),
                                                 voltage_v=static_voltages[key]))
                        if pair_results[pair]=='separated':
                            for index in pair:
                                if index not in serialized_solids:
                                    serialized_solids[index]=_serialized_member_solid(members[index])
                            if classify_solid_pair(serialized_solids[previous_index],serialized_solids[member_index]) != 'separated':
                                raise ValueError('serialized GEM conductor separation is not proven')
                    if pair_results[pair]=='contact': contacts.add(tuple(sorted((previous,key))))
            all_boxes.append((key,member_index,lower,upper,member_rounding,represented_lower,represented_upper));groups.setdefault(key,[]).append((primitive,cuts))
        witness.append(dict(instance_id=key[0],electrode_group_id=key[1],member_id=member['member_id'],source_refs=copy.deepcopy(member['source_refs']),transform=copy.deepcopy(member['transform'])))
    ordered=sorted(groups if electrode_keys is None else electrode_keys)
    mapping=[dict(instance_id=a,electrode_group_id=b,native_id=i) for i,(a,b) in enumerate(ordered,1)]
    f = format_number if local_dimensions is None else lambda value: format(float(value), '.17g')
    lines=['; Neutral Assembly: physical solids; no solve or Fly.',f"pa_define({','.join(map(str,counts))},planar,none,electrostatic,,{f(pitch[0])},{f(pitch[1])},{f(pitch[2])},surface=fractional)",f"locate({','.join(f(-x) for x in lo)}) {{"]
    for row,key in zip(mapping,ordered,strict=True):
        if key not in groups:
            continue
        lines.append('  e('+str(row['native_id'])+') {')
        for primitive,cuts in groups[key]:
            lines.append('    fill {');lines.append('      within { '+primitive+' }')
            lines.extend('      notin { '+cut+' }' for cut in cuts);lines.append('    }')
        lines.append('  }')
    if boundary=='grounded_faces':
        box={a+s:v for a,l,h in zip('xyz',lo,hi,strict=True) for s,v in (('_min',l),('_max',h))}
        for axis in range(3):
            for side in ('min', 'max'):
                lower, upper = list(lo), list(hi)
                lower[axis] = upper[axis] = box['xyz'[axis] + '_' + side]
                _record_rounding([(a+b)/2 for a,b in zip(lower,upper)] + [b-a for a,b in zip(lower,upper)], rounding)
        lines+=['  e(0) {',*grounded_pa_face_lines(box),'  }']
    lines+=['}',''];gem='\n'.join(lines)
    contact_rows=[dict(first=dict(instance_id=a[0],electrode_group_id=a[1]),second=dict(instance_id=b[0],electrode_group_id=b[1])) for a,b in sorted(contacts)]
    result=dict(role='neutral_assembly_gem',gem=gem,gem_sha256=hashlib.sha256(gem.encode('utf8')).hexdigest(),domain=copy.deepcopy(dict(domain)),pitch_mm=(pitch if isinstance(pitch_mm,list) else pitch[0]),boundary=boundary,dimensions=counts,electrode_mapping=mapping,members=witness,serialization=dict(convention='existing_gem_primitives_12_significant_digits',rounded_values=rounding),scope='geometry_only_not_native_or_field_qualification')
    if contact_rows:result['contact_obligations']=contact_rows
    if overlaps:result['same_static_voltage_overlaps']=overlaps
    if local_dimensions is not None:
        result['serialization']['grid_convention'] = 'binary64_round_trip_17_significant_digits'
    if cutter_extensions:
        result['serialization']['flush_cutter_extensions'] = cutter_extensions
    return result
