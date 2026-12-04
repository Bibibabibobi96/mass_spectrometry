"""Independent complete-cohort OA-MR timing diagnostics."""
from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class OaMrTimingDiagnosticsRequest:
    """One sealed successful complete-cohort run; no source filtering or new flight."""
    run_directory: Path


def diagnose_timing(request: OaMrTimingDiagnosticsRequest):
    if type(request) is not OaMrTimingDiagnosticsRequest:
        raise TypeError("expected OaMrTimingDiagnosticsRequest")
    from msplatform.applications.oa_mr_timing import analyze_source_z_energy_timing
    return analyze_source_z_energy_timing(Path(request.run_directory))
