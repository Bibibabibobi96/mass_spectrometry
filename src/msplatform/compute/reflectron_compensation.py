"""Ordinary reflectron compensation and published detector comparison."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping


@dataclass(frozen=True)
class ReflectronCompensationRequest:
    author_path: Path
    axis_samples: Mapping[str, Any]
    instance_id: str
    output_name: str


def prepare_reflectron_compensation(request: ReflectronCompensationRequest, *, context, artifact_store):
    from msplatform.applications.reflectron_compensation import prepare_compensated_author
    from msplatform.results.artifacts import open_artifact

    samples = open_artifact(request.axis_samples, expected_kind="axis_response_samples")
    return prepare_compensated_author(
        request.author_path, samples, instance_id=request.instance_id, request_name=request.output_name,
        context=context, artifact_store=artifact_store,
    )


@dataclass(frozen=True)
class ReflectronComparisonRequest:
    baseline_run_id: str
    compensated_run_id: str
    species_id: str
    detector_surface_id: str
    nominal_mass_da: float


def compare_reflectron_compensation(request: ReflectronComparisonRequest, *, artifact_root):
    from msplatform.applications.reflectron_compensation import compare_compensated_runs

    return compare_compensated_runs(
        artifact_root=artifact_root, baseline_run_id=request.baseline_run_id,
        compensated_run_id=request.compensated_run_id, species_id=request.species_id,
        detector_surface_id=request.detector_surface_id, nominal_mass_da=request.nominal_mass_da,
    )
