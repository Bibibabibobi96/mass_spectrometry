"""Versioned identity metadata for stationary field solution products."""

from collections.abc import Mapping
from typing import Any


def validate_field_solution_metadata(version: int, metadata: Mapping, *, require_solver: bool = True) -> Any:
    """Use only the identity name declared by the actual product version.

    Generic readers preserve opaque schema-1 metadata when require_solver=False;
    it grants no COMSOL applicability. Current schema-2 products always require
    the explicit COMSOL field solver. Neither path infers a missing version.
    """
    if type(version) is not int or not isinstance(metadata, Mapping):
        raise ValueError('field solution requires a declared solver schema')
    if version == 1:
        key, forbidden = 'backend', 'field_solver'
    elif version == 2:
        key, forbidden = 'field_solver', 'backend'
    else:
        raise ValueError('unsupported field solution product version')
    if forbidden in metadata or ((require_solver or version == 2) and metadata.get(key) != 'comsol'):
        raise ValueError('field solution metadata differs from its declared product version')
    return metadata.get(key)
