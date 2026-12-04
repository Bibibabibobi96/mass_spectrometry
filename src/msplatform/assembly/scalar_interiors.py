"""Classify invalid scalar-grid nodes against explicit Assembly geometry."""
from __future__ import annotations

import math
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping
from typing import Any

from msplatform.components.shape_query import prepare_member_query


def _sheet_is_zero_thickness(shape: Mapping[str, Any]) -> bool:
    kind = shape.get('kind')
    if kind == 'box': return any(value == 0 for value in shape['size_mm'])
    if kind == 'cylinder': return shape['height_mm'] == 0
    if kind in {'rod', 'annulus'}: return shape['z_min_mm'] == shape['z_max_mm']
    return False


class InvalidNodeClassifier:
    """Stream invalid nodes and fill strict interiors with one common voltage.

    Overlapping strict interiors retain every participating group; all of their
    voltages must be exactly equal at the workpoint being consumed.

    ``projection`` and ``request`` must be independently verified frozen input
    documents. This helper does not own records, launch processes or mutate them.
    Node indices are one-based MATLAB order (x fastest), strictly increasing.
    """

    def __init__(self, projection: Mapping[str, Any], request: Mapping[str, Any], grid: Mapping[str, Any]) -> None:
        frame = projection['assembly_frame_id']
        if not isinstance(frame, str) or not frame or grid.get('frame_id') != frame:
            raise ValueError('grid and Assembly frame must match exactly')
        dimensions = grid['dimensions']; origin = grid['origin_mm']; pitch = grid['pitch_mm']
        if any(not isinstance(value, (list, tuple)) or len(value) != 3 for value in (dimensions, origin, pitch)):
            raise ValueError('grid needs explicit three-dimensional coordinates')
        if any(type(v) is not int or v < 2 for v in dimensions):
            raise ValueError('grid dimensions must be integers at least two')
        if any(type(v) not in (int, float) or not math.isfinite(v) for v in origin):
            raise ValueError('grid origin must be finite')
        if any(type(v) not in (int, float) or not math.isfinite(v) or v <= 0 for v in pitch):
            raise ValueError('grid pitch must be finite and positive')
        if type(grid.get('point_count')) is not int or grid['point_count'] != math.prod(dimensions):
            raise ValueError('grid point count differs from dimensions')
        groups = projection['electrode_groups']; members = projection['members']
        identities = [(row['instance_id'], row['electrode_group_id']) for row in groups]
        if not identities or len(set(identities)) != len(identities):
            raise ValueError('scientific group identity must be unique')
        if any(not isinstance(a, str) or not a or not isinstance(b, str) or not b for a, b in identities):
            raise ValueError('scientific group names must be nonempty strings')
        expected = set(identities); values: dict[tuple[str, str], float] = {}
        declared_members = {}
        for row, key in zip(groups, identities, strict=True):
            names = row['member_ids']
            if (not isinstance(names, (list, tuple)) or not names
                    or any(not isinstance(name, str) or not name for name in names)
                    or len(set(names)) != len(names)):
                raise ValueError('scientific group member list differs')
            declared_members[key] = set(names)
        actual_members = {key: set() for key in expected}
        for row in request['group_voltages']:
            if not isinstance(row, Mapping) or set(row) != {'instance_id', 'electrode_group_id', 'voltage_v'}:
                raise ValueError('invalid scientific voltage row')
            key = (row['instance_id'], row['electrode_group_id']); voltage = row['voltage_v']
            if key in values or type(voltage) not in (int, float) or not math.isfinite(voltage):
                raise ValueError('scientific group voltage is duplicated or nonfinite')
            values[key] = float(voltage)
        if set(values) != expected:
            raise ValueError('scientific group voltage coverage differs')
        for member in members:
            if (member['instance_id'], member['electrode_group_id']) not in expected:
                raise ValueError('member has no declared scientific group')
            key = (member['instance_id'], member['electrode_group_id'])
            name = member['member_id']
            if not isinstance(name, str) or not name or name in actual_members[key]:
                raise ValueError('member identity is missing or duplicated')
            actual_members[key].add(name)
            role = member['representation_role']
            if role not in {'physical_solid', 'ideal_surface'}:
                raise ValueError('unsupported member representation role')
            if role == 'ideal_surface' and not _sheet_is_zero_thickness(member['shape']):
                raise ValueError('ideal surface is not represented as zero thickness')
        if actual_members != declared_members:
            raise ValueError('scientific group member coverage differs')
        self._query = prepare_member_query(members, frame_id=frame, report_overlaps=True); self._voltages = values; self._frame = frame
        self._dimensions = tuple(dimensions); self._origin = tuple(origin); self._pitch = tuple(pitch)
        self._count = grid['point_count']; self.counts: Counter[str] = Counter()

    @property
    def group_keys(self) -> tuple[tuple[str, str], ...]:
        """Return the stable scientific group order for prepared-support labels."""
        return tuple(sorted(self._voltages))

    def classify(self, invalid_nodes: Iterable[Mapping[str, Any]]) -> Iterator[dict[str, Any]]:
        """Yield one ordered decision per input; uncertainty never emits a voltage."""
        previous = 0
        nx, ny, _ = self._dimensions
        for row in invalid_nodes:
            if not isinstance(row, Mapping) or set(row) != {'index', 'world_mm'}:
                raise ValueError('invalid node needs only index and world_mm')
            index = row['index']; world = row['world_mm']
            if type(index) is not int or not previous < index <= self._count:
                raise ValueError('invalid node indices must be unique, increasing and in bounds')
            if not isinstance(world, (list, tuple)) or len(world) != 3 or any(
                    type(v) not in (int, float) or not math.isfinite(v) for v in world):
                raise ValueError('invalid node coordinates must be finite')
            n = index - 1
            xyz_index = (n % nx, (n // nx) % ny, n // (nx * ny))
            expected = tuple(self._origin[i] + self._pitch[i] * xyz_index[i] for i in range(3))
            if tuple(world) != expected:
                raise ValueError('invalid node coordinate differs from its grid index')
            previous = index
            decision = self._query(world)
            status = decision['status']
            if status in ('interior', 'overlap'):
                groups = [decision['group']] if status == 'interior' else decision['groups']
                voltages = [self._voltages[group] for group in groups]
                if any(value != voltages[0] for value in voltages[1:]):
                    raise ValueError('overlapping electrode groups have different voltages')
                self.counts['interior'] += 1
                yield {'index': index, 'classification': 'interior', 'groups': groups,
                       'voltage_v': voltages[0]}
            else:
                self.counts[status] += 1
                yield {'index': index, 'classification': status}
