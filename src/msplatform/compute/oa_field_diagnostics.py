"""Explicit current-runtime OA field sweep and fixed 24-case ideal-field matrix."""
from __future__ import annotations

from dataclasses import dataclass,field
import math
from numbers import Real
from typing import Any,Mapping

from msplatform.components.single_reflection_oa_tof.field_diagnostics import (
    OaDiagnosticSourceAnchor,OaSweepSource,validate_sweep_cases,
)


def _controls(request):
    if (type(request.particle_count) is not int or request.particle_count<1 or type(request.seed) is not int
            or type(request.trajectory_quality) is not int or request.trajectory_quality<1
            or isinstance(request.detector_radius_mm,bool) or not isinstance(request.detector_radius_mm,Real)
            or not math.isfinite(request.detector_radius_mm) or request.detector_radius_mm<=0):
        raise ValueError('OA field diagnostics require positive count/quality/radius and integer seed')
    if not isinstance(request.runtime_reference,Mapping) or set(request.runtime_reference)!={'manifest','product_id'}:
        raise ValueError('OA field diagnostics require one explicit current runtime product reference')


@dataclass(frozen=True)
class OaFieldSweepRequest:
    """Controlled regional effects with separately declared source sampling."""

    runtime_reference: Mapping[str,Any]
    cases: tuple[Mapping[str,Any],...]
    source: OaSweepSource = field(default_factory=OaSweepSource)
    particle_count: int = 100
    seed: int = 20260713
    trajectory_quality: int = 8
    detector_radius_mm: float = 40.0

    def __post_init__(self):
        _controls(self)
        if type(self.source) is not OaSweepSource:raise TypeError('expected OaSweepSource')
        if not isinstance(self.cases,tuple):raise TypeError('field sweep cases must be an explicit tuple')
        validate_sweep_cases(self.cases)


@dataclass(frozen=True)
class OaIdealFieldMatrixRequest:
    """The original four source distributions and six effects; no new matrix policy."""

    runtime_reference: Mapping[str,Any]
    source: OaDiagnosticSourceAnchor = field(default_factory=OaDiagnosticSourceAnchor)
    particle_count: int = 100
    seed: int = 20260713
    trajectory_quality: int = 8
    detector_radius_mm: float = 40.0

    def __post_init__(self):
        _controls(self)
        if type(self.source) is not OaDiagnosticSourceAnchor:raise TypeError('expected OaDiagnosticSourceAnchor')


def run_oa_field_sweep(request: OaFieldSweepRequest,*,context,artifact_store,run_id:str,committed_new_bytes:int):
    """Submit only the selected current-runtime sweep to its actual application."""
    if type(request) is not OaFieldSweepRequest:raise TypeError('expected OaFieldSweepRequest')
    from msplatform.applications.oa_field_diagnostics import run_sweep
    return run_sweep(request,context=context,artifact_store=artifact_store,run_id=run_id,committed_new_bytes=committed_new_bytes)


def run_oa_ideal_field_matrix(request: OaIdealFieldMatrixRequest,*,context,artifact_store,run_id:str,committed_new_bytes:int):
    """Submit the unchanged declared matrix to the same common execution owner."""
    if type(request) is not OaIdealFieldMatrixRequest:raise TypeError('expected OaIdealFieldMatrixRequest')
    from msplatform.applications.oa_field_diagnostics import run_matrix
    return run_matrix(request,context=context,artifact_store=artifact_store,run_id=run_id,committed_new_bytes=committed_new_bytes)
