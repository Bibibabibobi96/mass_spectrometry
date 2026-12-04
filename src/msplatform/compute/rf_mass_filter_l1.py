"""Compose the two explicit ideal-field RF L1 operations through the current owner."""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING
from msplatform.io.manifest_records import file_record
if TYPE_CHECKING:
    from msplatform.inputs.rf_mass_filter_l1 import IdealRFMassFilterRequest, IdealRFMassFilterAnalysisRequest


def preflight_ideal_rf_mass_filter(request: IdealRFMassFilterRequest) -> dict:
    from msplatform.components.rf_multipole.mass_filter_l1 import validate_l1_contract
    from msplatform.io.strict_json import load_json_object

    return validate_l1_contract(*(load_json_object(path) for path in (
        request.baseline_path, request.mode_path, request.source_path)))


def calculate_ideal_rf_mass_filter(request: IdealRFMassFilterRequest, **execution):
    from msplatform.applications.rf_mass_filter_l1 import execute_l1_scan
    return execute_l1_scan(request, caller_record=file_record(Path(__file__).resolve(), 'required_evidence'), **execution)


def calculate_ideal_rf_mass_filter_analysis(request: IdealRFMassFilterAnalysisRequest, **execution):
    from msplatform.applications.rf_mass_filter_l1 import execute_l1_analysis
    return execute_l1_analysis(request, caller_record=file_record(Path(__file__).resolve(), 'required_evidence'), **execution)
