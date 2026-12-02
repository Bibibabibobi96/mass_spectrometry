"""Read versioned trajectory tracer identity without changing sealed metadata."""
from __future__ import annotations

from collections.abc import Mapping

from .artifacts import OpenedArtifact, open_artifact


def validate_trajectory_metadata(version: int, metadata: Mapping) -> str:
    """Select only the name declared by the authenticated product version."""
    if type(version) is not int or not isinstance(metadata, Mapping):
        raise ValueError("trajectory product requires a declared tracer schema")
    if version == 1:
        key, forbidden = "backend", "particle_tracer"
    elif version == 2:
        key, forbidden = "particle_tracer", "backend"
    else:
        raise ValueError("unsupported trajectory product version")
    if forbidden in metadata or metadata.get(key) not in ("comsol", "simion"):
        raise ValueError("trajectory metadata name differs from its declared product version")
    return metadata[key]


def trajectory_particle_tracer(source: OpenedArtifact) -> str:
    """Interpret a verified trajectory snapshot without adding a live alias."""
    if not isinstance(source, OpenedArtifact) or source.kind != "trajectory_result":
        raise ValueError("trajectory tracer requires an opened trajectory_result")
    return validate_trajectory_metadata(source.product_schema_version, source.metadata)


def read_trajectory_product(reference, *, resolver=None) -> OpenedArtifact:
    """Authenticate the actual product and preserve its original metadata names."""
    if isinstance(reference, OpenedArtifact) and reference.verify_product_record() is not None:
        if resolver is not None:
            raise ValueError("opened artifact already has explicit locations; resolver is ambiguous")
        source = reference
    else:
        source = open_artifact(reference, expected_kind="trajectory_result", resolver=resolver)
    trajectory_particle_tracer(source)
    return source
