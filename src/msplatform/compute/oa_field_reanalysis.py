"""Explicit sealed OA field sweep and matrix reanalysis; no native execution."""
from __future__ import annotations

from dataclasses import dataclass
import math
from numbers import Real
from pathlib import Path
from typing import Any, Mapping

from msplatform.io.manifest_records import validate_file_record


def _validate(request):
    record = validate_file_record(request.source_manifest, 'OA field reanalysis manifest')
    path = Path(record['path'])
    if not path.is_absolute() or path.name != 'run_manifest.json':
        raise ValueError('OA field reanalysis requires an explicit absolute run manifest identity')
    value = request.detector_radius_mm
    if isinstance(value, bool) or not isinstance(value, Real) or not math.isfinite(value) or value <= 0:
        raise ValueError('detector_radius_mm must be positive and finite')
    object.__setattr__(request, 'source_manifest', dict(record))


@dataclass(frozen=True)
class OaFieldSweepReanalysisRequest:
    source_manifest: Mapping[str, Any]
    detector_radius_mm: float = 40.0

    def __post_init__(self):
        _validate(self)


@dataclass(frozen=True)
class OaIdealFieldMatrixReanalysisRequest:
    source_manifest: Mapping[str, Any]
    detector_radius_mm: float = 40.0

    def __post_init__(self):
        _validate(self)


def reanalyze_oa_field_sweep(request: OaFieldSweepReanalysisRequest, *, artifact_store, budget_bytes: int):
    """Publish the measured source cohort and exact declared sweep log layout."""
    if type(request) is not OaFieldSweepReanalysisRequest:
        raise TypeError('expected OaFieldSweepReanalysisRequest')
    from msplatform.applications.oa_field_reanalysis import reanalyze_sweep
    return reanalyze_sweep(request, artifact_store=artifact_store, budget_bytes=budget_bytes)


def reanalyze_oa_ideal_field_matrix(request: OaIdealFieldMatrixReanalysisRequest, *, artifact_store, budget_bytes: int):
    """Publish all original 24 cases from their four frozen mother cohorts."""
    if type(request) is not OaIdealFieldMatrixReanalysisRequest:
        raise TypeError('expected OaIdealFieldMatrixReanalysisRequest')
    from msplatform.applications.oa_field_reanalysis import reanalyze_matrix
    return reanalyze_matrix(request, artifact_store=artifact_store, budget_bytes=budget_bytes)
