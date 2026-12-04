"""Read versioned stationary field-solver identity without rewriting metadata."""
from __future__ import annotations

from .artifacts import OpenedArtifact, open_artifact


def field_solution_solver(source: OpenedArtifact) -> str:
    """Interpret a verified field-solution snapshot without a live name alias."""
    if not isinstance(source, OpenedArtifact) or source.kind != 'field_solution':
        raise ValueError('field solver requires an opened field_solution')
    from msplatform.contracts.field_solution import validate_field_solution_metadata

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
