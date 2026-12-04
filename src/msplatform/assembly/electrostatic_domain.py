"""Finite electrostatic domain and exterior conditions in the Assembly frame."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import math


def _finite(value, label) -> float:
    if type(value) not in (int, float):
        raise ValueError(f'{label} must be finite')
    try:
        value = float(value)
    except OverflowError as error:
        raise ValueError(f'{label} must be finite') from error
    if not math.isfinite(value):
        raise ValueError(f'{label} must be finite')
    return value


def _position(value, label) -> tuple[float, float, float]:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError(f'{label} requires three coordinates in mm')
    return tuple(_finite(coordinate, label) for coordinate in value)


@dataclass(frozen=True)
class ElectrostaticDomain:
    """One physical box, material permittivity and condition on all six exterior faces."""

    frame_id: str
    minimum_mm: tuple[float, float, float]
    maximum_mm: tuple[float, float, float]
    relative_permittivity: float
    exterior_kind: str
    exterior_value: float

    @classmethod
    def from_document(cls, document: Mapping, *, frame_id: str) -> ElectrostaticDomain:
        if (not isinstance(document, Mapping) or set(document) != {
                'schema_version', 'role', 'frame_id', 'outer_box_mm', 'relative_permittivity', 'exterior'}
                or type(document['schema_version']) is not int or document['schema_version'] != 1
                or document['role'] != 'finite_electrostatic_domain'):
            raise ValueError('finite electrostatic domain requires its current explicit contract')
        if not isinstance(frame_id, str) or not frame_id or document['frame_id'] != frame_id:
            raise ValueError('finite electrostatic domain frame differs from the Assembly')
        box = document['outer_box_mm']
        if not isinstance(box, Mapping) or set(box) != {'min', 'max'}:
            raise ValueError('finite electrostatic domain requires explicit box limits')
        minimum = _position(box['min'], 'minimum')
        maximum = _position(box['max'], 'maximum')
        if any(start >= end for start, end in zip(minimum, maximum, strict=True)):
            raise ValueError('finite electrostatic domain box must have positive extents')
        permittivity = _finite(document['relative_permittivity'], 'relative permittivity')
        if permittivity <= 0:
            raise ValueError('relative permittivity must be positive')
        exterior = document['exterior']
        if not isinstance(exterior, Mapping) or exterior.get('surface') != 'all_outer_faces':
            raise ValueError('finite electrostatic domain requires an explicit exterior face selection')
        kind = exterior.get('kind')
        if kind != 'zero_normal_displacement' or set(exterior) != {'kind', 'surface', 'normal_displacement_c_m2'}:
            raise ValueError('unsupported explicit exterior condition')
        value = _finite(exterior['normal_displacement_c_m2'], 'exterior normal displacement in C/m²')
        if value != 0:
            raise ValueError('zero normal displacement requires an explicit zero value')
        return cls(frame_id, minimum, maximum, permittivity, kind, value)

    @property
    def outer_box_mm(self) -> dict:
        return {'min': list(self.minimum_mm), 'max': list(self.maximum_mm)}
