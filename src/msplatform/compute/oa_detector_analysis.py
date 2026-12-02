"""Direct analysis of one existing immutable COMSOL detector export request.

Shared peak analysis and the existing file/figure writer remain the calculation
implementation. This module adds no solver, stage, Store or research lifecycle.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any

from msplatform.io.file_identity import file_sha256
from msplatform.results.historical_comsol_request import load_request as _load_request


@dataclass(frozen=True)
class DetectorAnalysisRequest:
    """Reference the existing detector-analysis input contract, without copying it."""

    request_path: Path


def analyze_detector_events(request: DetectorAnalysisRequest) -> dict[str, Any]:
    """Calculate canonical metrics and the same run-local immutable-input receipt.

    Native CSV decoding and metric definitions keep their existing reader and
    analysis owners. Artifact publication belongs to the calling Store owner.
    """
    request_path = Path(request.request_path).resolve(strict=True)
    request = _load_request(request_path)
    events = Path(str(request["raw_events_csv"])).resolve(strict=True)
    output = Path(str(request["analysis_output_dir"])).resolve()
    from .oa_peak_analysis import analyze_single
    result = analyze_single(
        events,
        output,
        float(request["nominal_mass_Da"]),
        label=str(request["label"]),
        result_schema_version=4,
    )
    receipt = {
        "schema_version": 2,
        "result_schema_version": 4,
        "role": "oatof_comsol_detector_events_analysis_receipt",
        "status": result["status"],
        "request": {"path": str(request_path), "sha256": file_sha256(request_path)},
        "raw_events": {"path": str(events), "sha256": file_sha256(events)},
        "metrics": {"path": str(output / "metrics.json"), "sha256": file_sha256(output / "metrics.json")},
        "aggregate_metrics_owner": "python_reference_analysis",
    }
    (output / "analysis_receipt.json").write_text(
        json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return receipt
