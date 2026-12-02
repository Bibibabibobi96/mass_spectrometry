"""Read versioned stationary field-solver identity without rewriting metadata."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .artifacts import OpenedArtifact, open_artifact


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


def field_solution_solver(source: OpenedArtifact) -> str:
    """Interpret a verified field-solution snapshot without a live name alias."""
    if not isinstance(source, OpenedArtifact) or source.kind != 'field_solution':
        raise ValueError('field solver requires an opened field_solution')
    return validate_field_solution_metadata(source.product_schema_version, source.metadata)


def read_field_solution_product(reference, *, resolver=None) -> OpenedArtifact:
    """Authenticate the actual product and preserve its original metadata names."""
    if isinstance(reference, OpenedArtifact) and reference.verify_product_record() is not None:
        if resolver is not None:
            raise ValueError('opened artifact already has explicit locations; resolver is ambiguous')
        source = reference
    else:
        source = open_artifact(reference, expected_kind='field_solution', resolver=resolver)
    field_solution_solver(source)
    return source
