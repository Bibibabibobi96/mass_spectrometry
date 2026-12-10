"""Read SIMION collision-only PA occupancy headers without field admission."""
from __future__ import annotations

import math
from pathlib import Path
import struct

from msplatform.adapters.simion.standalone_pa_composition import PaHeader

# Installed official examples/matlab/simion_pa_save.m: NOTREFINABLE = 2^28.
COLLISION_NOTREFINABLE_FLAG = 1 << 28


def collision_pa_header(path: Path, *, definition: bool = False) -> PaHeader:
    """Read occupancy bounds only, including SIMION's ordinary unit-grid format.

    Installed SIMION 2020 lib/python/SIMION/PA.py load/save defines mode -1
    with 32 header bytes and implicit unit pitch. The affine composer remains
    mode -2 only; this reader cannot authorize field composition or PA families.
    """
    with path.open("rb") as stream:
        raw = stream.read(32)
        pitch_raw = stream.read(24)
    if len(raw) != 32:
        raise ValueError("collision occupancy header is truncated")
    values = struct.unpack("<iidiiii", raw)
    if values[0] == -2 and len(pitch_raw) != 24:
        raise ValueError("collision occupancy pitch header is truncated")
    header = PaHeader(*values, *(struct.unpack("<ddd", pitch_raw) if values[0] == -2 else (1, 1, 1)))
    # The collision-only reader accepts the documented persistent not-refinable
    # flag; affine composition and all source field readers remain unchanged.
    known_flags = ((1 << 21)-1) | COLLISION_NOTREFINABLE_FLAG
    suffixes = {".pa", ".pa#"} if definition else {".pa"}
    if (path.suffix.lower() not in suffixes or header.mode not in (-1, -2) or header.symmetry != 1
            or header.raw_mirror < 0 or header.raw_mirror & 8 or header.raw_mirror & ~known_flags
            or min(header.nx, header.ny, header.nz) < 1
            or not math.isfinite(header.max_voltage) or header.max_voltage <= 0
            or any(not math.isfinite(v) or v <= 0 for v in (header.dx_mm, header.dy_mm, header.dz_mm))
            or path.stat().st_size != (56 if header.mode == -2 else 32)+header.node_count*8):
        raise ValueError("invalid ordinary collision occupancy header or payload")
    return header


def contact_electrode_number(carrier: Path, definition: Path, grid_point: tuple[float, float, float],
                             *, x_mirror: bool = False) -> int | None:
    """Return the common electrical label of the witnessed collision nodes."""
    contact = _contact_nodes(carrier, definition, grid_point, x_mirror=x_mirror)
    return None if contact is None else contact[0]


def _contact_nodes(carrier: Path, definition: Path, grid_point: tuple[float, float, float],
                   *, x_mirror: bool):
    """Read the uniquely labeled metal in a witnessed contact's native voxel.

    The caller must bind both files to the actual PA slot and establish native
    contact first. x_mirror explicitly describes that mounted slot; signed x
    is in PA grid units relative to its native x=0 symmetry plane. SIMION 2020
    lib/python/SIMION/PA.py decodes planar symmetry and mirror bits 0/1/2.
    The SIMION manual's Potential Array Mirroring maps a mirrored negative
    coordinate to its positive stored image. The discrete occupancy identifies
    compatible electrode labels, not a sub-grid CAD face.
    """
    occupancy = collision_pa_header(carrier)
    labels = collision_pa_header(definition, definition=True)
    dimensions = (occupancy.nx, occupancy.ny, occupancy.nz)
    if ((labels.nx, labels.ny, labels.nz) != dimensions or
            (labels.dx_mm, labels.dy_mm, labels.dz_mm) != (occupancy.dx_mm, occupancy.dy_mm, occupancy.dz_mm)):
        raise ValueError("collision occupancy and electrode definition grids differ")
    if type(x_mirror) is not bool:
        raise TypeError("collision x mirroring must be explicitly boolean")
    expected = int(x_mirror)
    if min(dimensions) < 2 or (occupancy.raw_mirror & 7, labels.raw_mirror & 7) != (expected, expected):
        return None
    if x_mirror:
        grid_point = (abs(grid_point[0]), grid_point[1], grid_point[2])
    if any(not math.isfinite(v) or not 0 <= v <= n - 1
           for v, n in zip(grid_point, dimensions, strict=True)):
        return None
    ranges = [range(math.floor(value), math.ceil(value) + 1) for value in grid_point]
    label = None
    nodes = []
    with carrier.open("rb") as actual, definition.open("rb") as source:
        for z in ranges[2]:
            for y in ranges[1]:
                for x in ranges[0]:
                    offset = 8 * (x + occupancy.nx * (y + occupancy.ny * z))
                    actual.seek((56 if occupancy.mode == -2 else 32) + offset)
                    native, = struct.unpack("<d", actual.read(8))
                    if not math.isfinite(native):
                        return None
                    if native <= occupancy.max_voltage:
                        continue
                    source.seek((56 if labels.mode == -2 else 32) + offset)
                    encoded, = struct.unpack("<d", source.read(8))
                    number = encoded - 2 * labels.max_voltage
                    if (not math.isfinite(number) or encoded <= labels.max_voltage or number <= 0
                            or not number.is_integer() or (label is not None and number != label)):
                        return None
                    label = int(number)
                    nodes.append((x, y, z))
    return None if label is None else (label, nodes)


def _solid_members_at_nodes(members, nodes, placement, grid, frame_id):
    """Find all solid owners of the native metal nodes, not the nearest CAD face."""
    from msplatform.components.shape_query import query_members

    owners = set()
    for node in nodes:
        point = tuple(placement[axis + '_mm'] + index * grid['d' + axis + '_mm']
                      for axis, index in zip('xyz', node, strict=True))
        matches = set()
        for member in members:
            status = query_members((member,), point, frame_id=frame_id)['status']
            if status == 'unsupported':
                return None
            if status != 'outside':
                matches.add((member['instance_id'], member['electrode_group_id'], member['member_id']))
        if not matches:
            return None
        owners.update(matches)
    return owners


def contact_member(sources, terminal):
    """Resolve one native contact against the bound, axis-aligned instance."""
    if terminal['instance'] not in sources:
        return None
    instance, definition, geometry = sources[terminal['instance']]
    placement = instance['placement']
    mirrored = instance.get('x_mirror', False)
    if (type(mirrored) is not bool or any(placement.get(axis, 0) != 0 for axis in ('az_deg', 'el_deg', 'rt_deg'))
            or placement.get('scale', 1) != 1 or (mirrored and placement['x_mm'] != 0)):
        return None
    point = tuple((terminal[f'{axis}_mm'] - placement[f'{axis}_mm']) /
                  instance['grid'][f'd{axis}_mm'] for axis in 'xyz')
    contact = _contact_nodes(Path(instance['source_record']['path']), Path(definition['path']), point,
                             x_mirror=mirrored)
    if contact is None:
        return None
    number, nodes = contact
    groups = [row for row in geometry['electrode_mapping'] if row['native_id'] == number]
    if len(groups) != 1:
        return None
    group = groups[0]
    key = (group['instance_id'], group['electrode_group_id'])
    contenders = {key}
    for obligation in ('same_static_voltage_overlaps', 'contact_obligations'):
        for row in geometry.get(obligation, ()):
            pair = {(side['instance_id'], side['electrode_group_id']) for side in (row['first'], row['second'])}
            if key in pair:
                contenders.update(pair)
    members = [row['member_id'] for row in geometry['members']
               if (row['instance_id'], row['electrode_group_id']) == key]
    if not members:
        return None
    projected = any(row['native_id'] == number for row in geometry.get('ideal_surface_projection', ()))
    electrode = members[0] if len(members) == 1 and not projected and contenders == {key} else None
    solids = [row for row in geometry.get('physical_members', ())
              if (row['instance_id'], row['electrode_group_id']) in contenders
              and row['representation_role'] == 'physical_solid']
    owners = None
    if electrode is None and not mirrored and solids:
        # Ideal field sheets are not physical solids in the mounted collision
        # carrier; their shared label does not disqualify a solid elsewhere.
        expected = {(row['instance_id'], row['electrode_group_id'], row['member_id']) for row in geometry['members']
                    if (row['instance_id'], row['electrode_group_id']) in contenders}
        if {(row['instance_id'], row['electrode_group_id'], row['member_id']) for row in solids} == expected:
            owners = _solid_members_at_nodes(solids, nodes, placement, instance['grid'], geometry['domain']['frame_id'])
    if owners and {owner[:2] for owner in owners} == {key} and len(owners) == 1:
        electrode = next(iter(owners))[2]
    if (contenders != {key} or projected) and (not owners or {owner[0] for owner in owners} != {key[0]}):
        return None
    # Field-only groups cannot prove physical contact. A shared physical group
    # can identify the component without claiming a particular solid.
    return dict(component_id=key[0], electrode_id=electrode, native_entity_id=str(number))


def collision_carrier_bounds(instance, *, carrier_bounds):
    key = (instance["pa_path"], tuple(instance["origin_mm"]))
    if key in carrier_bounds:
        return carrier_bounds[key]
    header = collision_pa_header(Path(instance["pa_path"]))
    if header.symmetry != 1 or header.raw_mirror & 7 not in (0, 1):
        raise ValueError("collision overlay requires planar independent collision instances")
    origin = instance["origin_mm"]
    extent = [(n-1)*d for n, d in zip((header.nx, header.ny, header.nz),
              (header.dx_mm, header.dy_mm, header.dz_mm), strict=True)]
    carrier_bounds[key] = [origin[0]-extent[0] if header.raw_mirror & 1 else origin[0], *origin[1:],
                           *[origin[a]+extent[a] for a in range(3)]]
    return carrier_bounds[key]
